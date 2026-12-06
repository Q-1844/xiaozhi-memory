#!/usr/bin/env bash
set -euo pipefail

release=b031a829c0890bd05c37474375921ccd7a243a5c
overlay="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(dirname "$overlay")"
overlay_commit="$(git -c "safe.directory=$repo" -C "$repo" rev-parse --verify HEAD)"
output="$(mkdir -p "${1:-out/firmware}" && cd "${1:-out/firmware}" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

if [[ "$(idf.py --version | tail -n 1)" != "ESP-IDF v5.4.2" ]]; then
    echo "ESP-IDF v5.4.2 is required" >&2
    exit 1
fi

git clone --quiet --depth 1 --branch v1.8.2 https://github.com/78/xiaozhi-esp32.git "$work/source"
cd "$work/source"
test "$(git rev-parse HEAD)" = "$release"
git apply --check "$overlay/v1.8.2-media.patch"
git apply "$overlay/v1.8.2-media.patch"
mkdir -p main/media
cp "$overlay"/overlay/* main/media/
if [[ -f "$overlay/dependencies.lock" ]]; then
    cp "$overlay/dependencies.lock" dependencies.lock
fi

idf.py -D IDF_TARGET=esp32s3 \
    -D "SDKCONFIG_DEFAULTS=sdkconfig.defaults;$overlay/sdkconfig.media" build 2>&1 | tee "$output/build.log"

cp build/xiaozhi.bin "$output/xiaozhi-v03-app.bin"
cp sdkconfig dependencies.lock partitions/v1/16m.csv "$output/"
(
    cd "$output"
    python -c 'from pathlib import Path; assert 0 < Path("xiaozhi-v03-app.bin").stat().st_size <= 0x600000'
    python -m esptool --chip esp32s3 image_info xiaozhi-v03-app.bin > image-info.txt
    sha256sum xiaozhi-v03-app.bin > SHA256SUMS
    printf 'upstream=%s\nsdk=ESP-IDF-v5.4.2\nboard=zhengchen-1.54tft-wifi\n' "$release"
    printf 'overlay=%s\n' "$overlay_commit"
) > "$output/build-info.txt"
