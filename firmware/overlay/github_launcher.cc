#include "github_launcher.h"
#include "launcher_config.h"
#include "sdkconfig.h"
#include "esp_http_client.h"
#include "esp_crt_bundle.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs.h"
#include "cJSON.h"
#include <cstring>
#include <mutex>
#include <string>

namespace GitHubLauncher {
namespace {
constexpr size_t kBodyCap = 32768;
constexpr int64_t kRetryGuardUs = 60000000LL;
constexpr int64_t kRefreshUs = 10000000LL;
constexpr int kTimeoutMs = 6000;
enum class Job { None, Start, Status };
std::mutex mu;
TaskHandle_t worker = nullptr;
Job pending = Job::None;
std::string state = "尚未查询 GitHub 工作流。";
int64_t last_finished = 0;
int64_t guard_until = 0;

struct Reply {
    char* data = nullptr;
    size_t len = 0;
    bool overflow = false;
    bool timed_out = false;
    int64_t deadline = 0;
    int status = 0;
    esp_err_t error = ESP_FAIL;
    Reply() {
        data = static_cast<char*>(heap_caps_malloc(kBodyCap + 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (!data) data = static_cast<char*>(heap_caps_malloc(kBodyCap + 1, MALLOC_CAP_8BIT));
        if (data) data[0] = '\0';
    }
    ~Reply() { if (data) heap_caps_free(data); }
    Reply(const Reply&) = delete;
    Reply& operator=(const Reply&) = delete;
};

esp_err_t OnHttp(esp_http_client_event_t* e) {
    auto* r = static_cast<Reply*>(e->user_data);
    if (!r) return ESP_FAIL;
    if (esp_timer_get_time() > r->deadline) {
        r->timed_out = true;
        return ESP_FAIL;
    }
    if (e->event_id == HTTP_EVENT_ON_DATA && e->data_len > 0) {
        const size_t n = static_cast<size_t>(e->data_len);
        if (n > kBodyCap - r->len) {
            r->overflow = true;
            return ESP_FAIL;
        }
        std::memcpy(r->data + r->len, e->data, n);
        r->len += n;
        r->data[r->len] = '\0';
    }
    return ESP_OK;
}

std::string ReadPat() {
    // Preferred: separately provision gh_launcher/pat through an approved local-only path.
    // Never erase the existing NVS partition to provision a single value.
    nvs_handle_t handle;
    char value[256] = {};
    if (nvs_open("gh_launcher", NVS_READONLY, &handle) == ESP_OK) {
        size_t len = sizeof(value);
        const auto rc = nvs_get_str(handle, "pat", value, &len);
        nvs_close(handle);
        if (rc == ESP_OK && len > 1 && len <= sizeof(value)) {
            std::string s(value);
            std::memset(value, 0, sizeof(value));
            return s;
        }
    }
    return {};
}

bool ValidPat(const std::string& token) {
    if (token.rfind("github_pat_", 0) != 0 || token.size() < 30 || token.size() >= 240) return false;
    for (unsigned char c : token) {
        if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
              (c >= '0' && c <= '9') || c == '_')) return false;
    }
    return true;
}
std::string BaseUrl() {
    return std::string("https://api.github.com/repos/") + GH_LAUNCHER_OWNER +
        "/" + GH_LAUNCHER_REPO + "/actions/workflows/" + GH_LAUNCHER_WORKFLOW;
}

bool Http(const std::string& url, const std::string& token,
          const char* body, Reply& reply) {
    if (!reply.data) return false;
#if !defined(CONFIG_MBEDTLS_CERTIFICATE_BUNDLE) || !CONFIG_MBEDTLS_CERTIFICATE_BUNDLE
    // Fail closed: enable the SDK's verified certificate bundle, never skip TLS validation.
    return false;
#else
    reply.deadline = esp_timer_get_time() + 12000000LL;
    esp_http_client_config_t cfg = {};
    cfg.url = url.c_str();
    cfg.method = body ? HTTP_METHOD_POST : HTTP_METHOD_GET;
    cfg.timeout_ms = kTimeoutMs;
    cfg.disable_auto_redirect = true;
    cfg.crt_bundle_attach = esp_crt_bundle_attach;
    cfg.event_handler = OnHttp;
    cfg.user_data = &reply;
    cfg.buffer_size = 2048;
    cfg.buffer_size_tx = 2048;
    auto client = esp_http_client_init(&cfg);
    if (!client) return false;
    const std::string auth = "Bearer " + token;
    bool setup_ok =
        esp_http_client_set_header(client, "Authorization", auth.c_str()) == ESP_OK &&
        esp_http_client_set_header(client, "Accept", "application/vnd.github+json") == ESP_OK &&
        esp_http_client_set_header(client, "User-Agent", "xiaozhi-github-launcher/0.2") == ESP_OK &&
        esp_http_client_set_header(client, "X-GitHub-Api-Version", "2026-03-10") == ESP_OK;
    if (body) {
        setup_ok = setup_ok &&
            esp_http_client_set_header(client, "Content-Type", "application/json") == ESP_OK &&
            esp_http_client_set_post_field(client, body, static_cast<int>(std::strlen(body))) == ESP_OK;
    }
    if (setup_ok) {
        reply.error = esp_http_client_perform(client);
        reply.status = esp_http_client_get_status_code(client);
    }
    esp_http_client_cleanup(client);
    return setup_ok && reply.error == ESP_OK && !reply.overflow && !reply.timed_out;
#endif
}

std::string Explain(const Reply& r) {
    if (r.overflow) return "响应超过安全长度限制。";
    if (r.timed_out || r.error != ESP_OK) return "网络、TLS或超时错误；未确认请求结果。";
    switch (r.status) {
        case 401: return "GitHub 凭据无效或过期（401）。";
        case 403: return "GitHub 权限不足或请求受限（403）。";
        case 404: return "未找到指定仓库或工作流，或无访问权限（404）。";
        case 409: return "工作流请求冲突（409）。";
        case 422: return "工作流参数或 ref 无效（422）。";
        case 429: return "GitHub 限流（429）。";
        default: return "GitHub HTTP " + std::to_string(r.status) + "。";
    }
}

struct ActiveResult {
    bool known;
    bool active;
    std::string message;
};
ActiveResult CheckActive(const std::string& token) {
    // Query this exact workflow, all branches, to avoid concurrent bridges on one endpoint.
    // Each response is bounded by per_page=1 and a hard body cap.
    const char* active[] = {"in_progress", "queued", "pending", "waiting", "requested"};
    for (const char* status : active) {
        Reply reply;
        if (!Http(BaseUrl() + "/runs?per_page=1&status=" + status, token, nullptr, reply)
            || reply.status != 200) {
            return {false, false, "无法可靠确认工作流状态：" + Explain(reply)};
        }
        cJSON* doc = cJSON_ParseWithLength(reply.data, reply.len);
        if (!doc) return {false, false, "GitHub 状态响应不是有效 JSON。"};
        const cJSON* count = cJSON_GetObjectItemCaseSensitive(doc, "total_count");
        bool valid = cJSON_IsNumber(count) && count->valuedouble >= 0;
        bool found = valid && count->valuedouble > 0;
        cJSON_Delete(doc);
        if (!valid) return {false, false, "GitHub 状态响应缺少有效计数。"};
        if (found) return {true, true, std::string("工作流状态：") + status +
                            "。这不代表小智外部 MCP 已完成注册。"};
    }
    return {true, false, "未发现该工作流的活动任务。"};
}

void Finish(const std::string& message, bool hold) {
    std::lock_guard<std::mutex> lock(mu);
    state = message;
    last_finished = esp_timer_get_time();
    if (hold) guard_until = last_finished + kRetryGuardUs;
    pending = Job::None;
}

void Work(void*) {
    while (true) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        Job job;
        {
            std::lock_guard<std::mutex> lock(mu);
            job = pending;
        }
        if (job == Job::None) continue;
        const auto token = ReadPat();
        if (!ValidPat(token)) {
            Finish("尚未安全配置 GitHub fine-grained PAT，或格式不正确。", false);
            continue;
        }
        const auto active = CheckActive(token);
        if (!active.known || active.active || job == Job::Status) {
            Finish(active.message, false);
            continue;
        }
        // Configuration is generated locally; only an exact fixed workflow/ref is callable.
        const std::string body = std::string("{\"ref\":\"") + GH_LAUNCHER_REF + "\"}";
        Reply reply;
        const bool ok = Http(BaseUrl() + "/dispatches", token, body.c_str(), reply);
        if (ok && (reply.status == 200 || reply.status == 204)) {
            Finish("GitHub 已接受启动请求。请稍后查询状态；MCP 是否可用需另外验证。", true);
        } else if (!ok || reply.status >= 500) {
            // POST may have reached GitHub before a timeout; do not automatically retry it.
            Finish("启动结果未确认：" + Explain(reply) + " 请稍后查询，暂不重复启动。", true);
        } else {
            Finish("启动请求失败：" + Explain(reply), true);
        }
    }
}
} // namespace

bool Init() {
    std::lock_guard<std::mutex> lock(mu);
    if (worker) return true;
    // ESP-IDF xTaskCreate stack size is expressed in bytes.
    if (xTaskCreate(Work, "gh_launcher", 12288, nullptr, tskIDLE_PRIORITY + 2, &worker) != pdPASS) {
        worker = nullptr;
        state = "无法建立 GitHub 后台任务。";
        return false;
    }
    return true;
}

std::string RequestStart() {
    std::lock_guard<std::mutex> lock(mu);
    if (!worker) return "GitHub 启动工具未初始化。";
    if (pending != Job::None) return "正在处理前一个 GitHub 请求，请稍后查询。";
    if (esp_timer_get_time() < guard_until) return state + " 启动请求暂处于防重复窗口。";
    pending = Job::Start;
    state = "已接收本地启动任务，正在后台检查 GitHub 是否有活动工作流。尚未确认启动。";
    xTaskNotifyGive(worker);
    return state;
}

std::string RequestStatus() {
    std::lock_guard<std::mutex> lock(mu);
    if (!worker) return "GitHub 状态工具未初始化。";
    if (pending != Job::None) return state + " 后台请求正在处理。";
    // Preserve the accepted/uncertain dispatch status during GitHub's propagation window.
    if (esp_timer_get_time() < guard_until) return state;
    if (last_finished && esp_timer_get_time() - last_finished < kRefreshUs) return state;
    pending = Job::Status;
    xTaskNotifyGive(worker);
    return "最近结果：" + state + " 正在刷新 GitHub 状态，请稍后再次查询。";
}
} // namespace GitHubLauncher
