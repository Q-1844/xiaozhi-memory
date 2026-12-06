#pragma once

#include <cstddef>
#include <cstdint>
#include <string_view>

namespace LocalMedia {

inline constexpr size_t kImageBytes = 240 * 240 * 2;
inline constexpr size_t kAudioBytes = 96 * 1024;
inline constexpr size_t kFrameMs = 60;
inline constexpr size_t kMaxFrames = 12000 / kFrameMs;
inline constexpr std::string_view kOrigin =
    "https://raw.githubusercontent.com/Q-1844/xiaozhi-memory/";

enum class Kind { Invalid, Image, Audio };

constexpr bool IsHex(std::string_view text, size_t length) {
    if (text.size() != length) return false;
    for (char c : text) {
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    }
    return true;
}

inline Kind AllowedMediaUrl(std::string_view url) {
    if (!url.starts_with(kOrigin)) return Kind::Invalid;
    url.remove_prefix(kOrigin.size());
    if (url.size() < 41 || url[40] != '/' || !IsHex(url.substr(0, 40), 40)) {
        return Kind::Invalid;
    }
    url.remove_prefix(41);
    Kind kind;
    if (url.starts_with("media/images/") && url.ends_with(".rgb565")) {
        url.remove_prefix(13);
        url.remove_suffix(7);
        kind = Kind::Image;
    } else if (url.starts_with("media/audio/") && url.ends_with(".p3")) {
        url.remove_prefix(12);
        url.remove_suffix(3);
        kind = Kind::Audio;
    } else {
        return Kind::Invalid;
    }
    if (url.empty() || url.size() > 64 || url.front() == '-') return Kind::Invalid;
    for (char c : url) {
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-')) {
            return Kind::Invalid;
        }
    }
    return kind;
}

inline size_t OpusDurationUs(const uint8_t* packet, size_t size) {
    if (!size || (packet[0] & 4)) return 0; // mono only
    size_t count;
    switch (packet[0] & 3) {
        case 0: count = 1; break;
        case 1:
        case 2: count = 2; break;
        default: count = size > 1 ? packet[1] & 63 : 0; break;
    }
    const auto config = packet[0] >> 3;
    if (config < 12) {
        constexpr size_t silk[] = {10000, 20000, 40000, 60000};
        return count * silk[config & 3];
    }
    if (config < 16) return count * (10000 << (config & 1));
    return count * (2500 << (config & 3));
}

inline size_t PacketSize(const uint8_t* record, size_t remaining) {
    if (remaining < 4 || record[0] != 0 || record[1] != 0) return 0;
    const size_t size = (record[2] << 8) | record[3];
    if (!size || size > 1275 || size > remaining - 4 ||
        OpusDurationUs(record + 4, size) != kFrameMs * 1000) return 0;
    return size;
}

inline bool ValidAudio(const uint8_t* data, size_t size) {
    if (!size || size > kAudioBytes) return false;
    size_t frames = 0;
    while (size) {
        const auto payload = PacketSize(data, size);
        if (!payload || ++frames > kMaxFrames) return false;
        data += payload + 4;
        size -= payload + 4;
    }
    return true;
}

} // namespace LocalMedia
