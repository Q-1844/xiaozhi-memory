#include "media_player.h"
#include "media_formats.h"

#include "application.h"
#include "board.h"
#include "display.h"
#include "mcp_server.h"

#include "esp_crt_bundle.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_lvgl_port.h"
#include "esp_timer.h"
#include "mbedtls/sha256.h"

#include <algorithm>
#include <atomic>
#include <memory>
#include <mutex>
#include <new>
#include <string>

namespace LocalMedia {
namespace {

constexpr int64_t kWaitForIdleUs = 50000000;
constexpr int64_t kPlaybackLimitUs = 18000000;
constexpr int64_t kImageHoldUs = 15000000;
constexpr int64_t kHttpBudgetUs = 12000000;

struct FreeBuffer {
    void operator()(uint8_t* data) const { heap_caps_free(data); }
};
using Buffer = std::unique_ptr<uint8_t, FreeBuffer>;

struct Job {
    Kind kind = Kind::Invalid;
    std::string url;
    std::string sha256;
    size_t bytes = 0;
    std::atomic<bool> cancelled{false};
    Buffer data;
    int64_t deadline = 0;
    const char* error = nullptr;
};

std::mutex media_mutex;
std::shared_ptr<Job> download;
std::shared_ptr<Job> audio;
size_t audio_position = 0;
uint32_t audio_id = 0;
int64_t playback_deadline = 0;
Buffer pixels;
lv_obj_t* image = nullptr;
lv_image_dsc_t descriptor{};
int64_t hide_at = 0;
std::string state = "idle";
esp_timer_handle_t timer = nullptr;
std::atomic<bool> tick_queued{false};

AudioService& Audio() { return Application::GetInstance().GetAudioService(); }

void SetError(const char* reason) { state = std::string("error: ") + reason; }

bool HashMatches(const Job& job) {
    unsigned char digest[32];
    if (mbedtls_sha256(job.data.get(), job.bytes, digest, 0) != 0) return false;
    constexpr char hex[] = "0123456789abcdef";
    for (size_t i = 0; i < sizeof(digest); ++i) {
        if (job.sha256[2 * i] != hex[digest[i] >> 4] ||
            job.sha256[2 * i + 1] != hex[digest[i] & 15]) return false;
    }
    return true;
}

const char* Fetch(Job& job) {
    job.data.reset(static_cast<uint8_t*>(heap_caps_malloc(
        job.bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)));
    if (!job.data) return "PSRAM 不足";

    esp_http_client_config_t config{};
    config.url = job.url.c_str();
    config.timeout_ms = 3500;
    config.disable_auto_redirect = true;
    config.crt_bundle_attach = esp_crt_bundle_attach;
    config.buffer_size = 2048;
    auto client = esp_http_client_init(&config);
    if (!client) return "HTTPS 初始化失败";
    struct Cleanup {
        esp_http_client_handle_t client;
        ~Cleanup() { esp_http_client_cleanup(client); }
    } cleanup{client};

    const int64_t deadline = esp_timer_get_time() + kHttpBudgetUs;
    esp_http_client_set_header(client, "Accept-Encoding", "identity");
    if (esp_http_client_open(client, 0) != ESP_OK) return "HTTPS 连接失败或超时";
    const auto size = esp_http_client_fetch_headers(client);
    if (esp_http_client_get_status_code(client) != 200) return "媒体服务器未返回 HTTP 200";
    if (!esp_http_client_is_chunked_response(client) && size != static_cast<int64_t>(job.bytes)) {
        return "文件长度与目录不符";
    }
    size_t offset = 0;
    while (!esp_http_client_is_complete_data_received(client)) {
        if (job.cancelled.load()) return "下载已取消";
        if (esp_timer_get_time() > deadline) return "下载超时";
        char extra;
        char* destination = offset < job.bytes
            ? reinterpret_cast<char*>(job.data.get() + offset) : &extra;
        const int wanted = offset < job.bytes ? std::min<size_t>(2048, job.bytes - offset) : 1;
        const int count = esp_http_client_read(client, destination, wanted);
        if (count < 0) return "下载中断或超时";
        if (!count && !esp_http_client_is_complete_data_received(client)) return "下载截断";
        offset += count;
        if (offset > job.bytes) return "响应超出允许大小";
    }
    if (offset != job.bytes || esp_timer_get_time() > deadline) return "文件长度错误或下载超时";
    if (!HashMatches(job)) return "SHA-256 校验失败";
    if (job.kind == Kind::Audio && !ValidAudio(job.data.get(), job.bytes)) return "音频帧格式不兼容";
    return nullptr;
}

bool HideImage() {
    if (!image) return true;
    if (!lvgl_port_lock(75)) return false;
    lv_obj_delete(image);
    image = nullptr;
    lv_image_cache_drop(&descriptor);
    pixels.reset();
    lvgl_port_unlock();
    hide_at = 0;
    return true;
}

bool ShowImage(Job& job) {
    auto* display = Board::GetInstance().GetDisplay();
    if (display->width() != 240 || display->height() != 240 || !lvgl_port_lock(75)) return false;
    if (image) {
        lv_obj_delete(image);
        lv_image_cache_drop(&descriptor);
    }
    pixels = std::move(job.data);
    descriptor.header.magic = LV_IMAGE_HEADER_MAGIC;
    descriptor.header.cf = LV_COLOR_FORMAT_RGB565;
    descriptor.header.w = 240;
    descriptor.header.h = 240;
    descriptor.header.stride = 480;
    descriptor.data_size = kImageBytes;
    descriptor.data = pixels.get();
    image = lv_image_create(lv_layer_top());
    lv_image_set_src(image, &descriptor);
    lv_obj_center(image);
    lvgl_port_unlock();
    hide_at = esp_timer_get_time() + kImageHoldUs;
    return true;
}

void FileReady(const std::shared_ptr<Job>& job) {
    std::lock_guard lock(media_mutex);
    download.reset();
    if (job->cancelled.load()) return;
    if (job->error) {
        SetError(job->error);
    } else if (job->kind == Kind::Image) {
        if (ShowImage(*job)) state = "displayed";
        else SetError("无法在当前屏幕显示");
    } else {
        audio = job;
        audio_position = 0;
        state = "waiting_for_idle";
    }
}

void Worker(void* argument) {
    {
        std::unique_ptr<std::shared_ptr<Job>> owner(static_cast<std::shared_ptr<Job>*>(argument));
        auto job = *owner;
        if (!job->cancelled.load()) job->error = Fetch(*job);
        Application::GetInstance().Schedule([job] { FileReady(job); });
    }
    vTaskDelete(nullptr);
}

bool StartTimer() {
    if (!timer) {
        esp_timer_create_args_t config{};
        config.name = "local_media";
        config.skip_unhandled_events = true;
        config.callback = [](void*) {
            if (!tick_queued.exchange(true)) {
                Application::GetInstance().Schedule([] {
                    tick_queued.store(false);
                    Tick();
                });
            }
        };
        if (esp_timer_create(&config, &timer) != ESP_OK) return false;
    }
    return esp_timer_is_active(timer) || esp_timer_start_periodic(timer, 40000) == ESP_OK;
}

std::string Open(const PropertyList& properties) {
    std::lock_guard lock(media_mutex);
    if (download || audio) return "busy: 当前媒体任务正在处理";
    auto url = properties["url"].value<std::string>();
    auto sha = properties["sha256"].value<std::string>();
    const int bytes = properties["bytes"].value<int>();
    const auto kind = AllowedMediaUrl(url);
    if (kind == Kind::Invalid || !IsHex(sha, 64) || bytes <= 0 ||
        (kind == Kind::Image && bytes != static_cast<int>(kImageBytes)) ||
        (kind == Kind::Audio && bytes > static_cast<int>(kAudioBytes))) {
        return "error: 资源地址、长度或校验不受支持";
    }
    if (!StartTimer()) return "error: 无法启动媒体计时器";
    auto job = std::make_shared<Job>();
    job->kind = kind;
    job->url = std::move(url);
    job->sha256 = std::move(sha);
    job->bytes = bytes;
    job->deadline = esp_timer_get_time() + kWaitForIdleUs;
    auto* argument = new (std::nothrow) std::shared_ptr<Job>(job);
    if (!argument) return "error: 下载任务分配失败";
    download = job;
    state = "downloading";
    if (xTaskCreate(Worker, "media_fetch", 7168, argument, tskIDLE_PRIORITY + 1, nullptr) != pdPASS) {
        delete argument;
        download.reset();
        SetError("无法启动媒体下载任务");
        return state;
    }
    return "accepted: 正在下载，使用 self.media.status 查询呈现状态";
}

void FinishAudio(const char* result) {
    if (audio_id) Audio().EndLocalMedia(audio_id);
    audio_id = 0;
    audio.reset();
    state = result;
}

} // namespace

void RegisterTools() {
    auto& mcp = McpServer::GetInstance();
    mcp.AddTool("self.media.open",
        "显示或播放 find_media 返回的资源。原样传入 device_arguments。"
        "accepted 只表示接收。播放将在当前语音回复结束后开始。",
        PropertyList({Property("url", kPropertyTypeString), Property("bytes", kPropertyTypeInteger),
                      Property("sha256", kPropertyTypeString)}), Open);
    mcp.AddTool("self.media.status", "查询本机最近媒体任务的真实执行状态。",
        PropertyList(), [](const PropertyList&) -> ReturnValue {
            std::lock_guard lock(media_mutex);
            return state;
        });
    mcp.AddTool("self.media.stop", "停止媒体下载或播放，并关闭图片预览。",
        PropertyList(), [](const PropertyList&) -> ReturnValue {
            Interrupt();
            std::lock_guard lock(media_mutex);
            return state;
        });
}

bool Busy() {
    std::lock_guard lock(media_mutex);
    return download || audio || image;
}

bool AudioRequested() {
    std::lock_guard lock(media_mutex);
    return audio || (download && !download->cancelled.load() && download->kind == Kind::Audio);
}

void Interrupt() {
    std::lock_guard lock(media_mutex);
    const bool active = audio || image || (download && !download->cancelled.load());
    if (!active) return;
    if (download) download->cancelled.store(true);
    if (audio) FinishAudio("cancelled");
    if (!HideImage()) hide_at = esp_timer_get_time();
    state = "cancelled";
}

void LeavingIdle() {
    std::lock_guard lock(media_mutex);
    if (audio_id) FinishAudio("cancelled");
}

void Tick() {
    std::lock_guard lock(media_mutex);
    const auto now = esp_timer_get_time();
    if (image && now >= hide_at && HideImage() && state == "displayed") state = "closed";
    if (audio) {
        if (!audio_id) {
            if (now >= audio->deadline) {
                FinishAudio("error: 等待语音回复结束超时");
            } else if (Application::GetInstance().GetDeviceState() == kDeviceStateIdle) {
                audio_id = Audio().BeginLocalMedia();
                if (audio_id) playback_deadline = now + kPlaybackLimitUs;
            }
        }
        if (audio_id) {
            if (Audio().LocalMediaStarted(audio_id)) state = "playing";
            if (now >= playback_deadline || Audio().LocalMediaFailed(audio_id)) {
                FinishAudio("error: 解码失败或音频输出超时");
            } else if (audio_position == audio->bytes) {
                if (Audio().IsPlaybackDrained()) FinishAudio("completed");
            } else {
                const auto* record = audio->data.get() + audio_position;
                const auto size = PacketSize(record, audio->bytes - audio_position);
                if (Audio().TryQueueLocalMedia(audio_id, record + 4, size)) {
                    audio_position += 4 + size;
                }
            }
        }
    }
    if (!download && !audio && !image && timer) esp_timer_stop(timer);
}

} // namespace LocalMedia
