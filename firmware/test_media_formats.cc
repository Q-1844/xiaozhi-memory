#include "media_formats.h"

#include <cassert>
#include <fstream>
#include <iterator>
#include <string>
#include <vector>

int main(int argc, char** argv) {
    using namespace LocalMedia;
    assert(argc == 2);
    const auto base = std::string(kOrigin) + std::string(40, 'a');
    assert(AllowedMediaUrl(base + "/media/images/sea-dawn.rgb565") == Kind::Image);
    assert(AllowedMediaUrl(base + "/media/audio/sea-dawn.p3") == Kind::Audio);
    assert(AllowedMediaUrl(base + "/media/audio/%2e.p3") == Kind::Invalid);
    assert(AllowedMediaUrl(base + "/media/audio/../sea-dawn.p3") == Kind::Invalid);
    assert(AllowedMediaUrl(base + "/media/audio/.p3") == Kind::Invalid);
    assert(AllowedMediaUrl(base + "/media/audio/sea-dawn.p3?foo") == Kind::Invalid);
    assert(AllowedMediaUrl("https://localhost/media/audio/sea-dawn.p3") == Kind::Invalid);
    assert(AllowedMediaUrl(std::string(kOrigin) + "main/media/audio/sea-dawn.p3") == Kind::Invalid);
    assert(IsHex(std::string(64, 'a'), 64));
    assert(!IsHex(std::string(64, 'g'), 64));

    std::ifstream file(argv[1], std::ios::binary);
    std::vector<uint8_t> data((std::istreambuf_iterator<char>(file)), {});
    assert(ValidAudio(data.data(), data.size()));
    assert(!ValidAudio(data.data(), data.size() - 1));
    assert(!ValidAudio(data.data(), kAudioBytes + 1));
    data[4] |= 4;
    assert(!ValidAudio(data.data(), data.size()));
    assert(!ValidAudio(nullptr, 0));
}
