"""Convert the original lighthouse image and synthesize the Sea Dawn melody."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[1]
RATE = 16000
DURATION = 9.6

# Four gently descending arpeggios and a held C-major resolution.
MELODY = ((0, 72), (.39, 76), (.78, 79), (1.17, 84),
          (1.95, 81), (2.34, 79), (2.73, 76), (3.12, 72),
          (3.90, 74), (4.29, 77), (4.68, 81), (5.07, 79),
          (5.85, 76), (6.24, 74), (6.63, 72), (7.41, 72))
CHORDS = ((0, (48, 55, 64)), (1.95, (45, 52, 60)),
          (3.90, (41, 48, 57)), (5.85, (43, 50, 62)),
          (7.41, (48, 55, 64)))


def write_melody(path: Path) -> None:
    samples = [0.0] * round(RATE * DURATION)

    def add(time: float, note: int, duration: float, gain: float) -> None:
        start = round(time * RATE)
        frequency = 440 * 2 ** ((note - 69) / 12)
        for i in range(min(round(duration * RATE), len(samples) - start)):
            t = i / RATE
            phase = 2 * math.pi * frequency * t
            envelope = min(t / .018, 1) * min((duration - t) / .13, 1)
            tone = math.sin(phase) + .22 * math.sin(phase * 2) + .055 * math.sin(phase * 3)
            samples[start + i] += gain * envelope * math.exp(-2.1 * t) * tone

    for index, (time, note) in enumerate(MELODY):
        add(time, note, 1.6 if index == len(MELODY) - 1 else .66, .27)
        add(time + .135, note, .53, .045)
    for start, chord in CHORDS:
        for index, note in enumerate(chord):
            add(start + index * .11, note, 1.85, .075)

    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        audio.writeframes(struct.pack(f"<{len(samples)}h", *(round(x * 32767) for x in samples)))


def opus_packets(ogg: bytes):
    """Extract complete logical packets across Ogg page boundaries."""
    packet = bytearray()
    offset = 0
    while offset < len(ogg):
        if ogg[offset:offset + 4] != b"OggS" or offset + 27 > len(ogg):
            raise ValueError("Invalid Ogg page")
        n = ogg[offset + 26]
        segments = ogg[offset + 27:offset + 27 + n]
        data = offset + 27 + n
        if len(segments) != n or data + sum(segments) > len(ogg):
            raise ValueError("Truncated Ogg stream")
        for size in segments:
            packet.extend(ogg[data:data + size])
            data += size
            if size < 255:
                yield bytes(packet)
                packet.clear()
        offset = data
    if packet:
        raise ValueError("Incomplete Ogg packet")


def pack_p3(ogg: bytes) -> bytes:
    packets = iter(opus_packets(ogg))
    head, tags = next(packets), next(packets)
    if not head.startswith(b"OpusHead\x01\x01") or not tags.startswith(b"OpusTags"):
        raise ValueError("Expected mono Ogg Opus")
    return b"".join(struct.pack(">BBH", 0, 0, len(packet)) + packet for packet in packets)


def main() -> None:
    from PIL import Image, ImageOps

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="Original image or shipped 240px JPEG")
    args = parser.parse_args()
    with Image.open(args.image) as original:
        image = ImageOps.fit(ImageOps.exif_transpose(original).convert("RGB"), (240, 240),
                             method=Image.Resampling.LANCZOS)
    preview = ROOT / "media/images/sea-dawn.jpg"
    if args.image.resolve() != preview:
        image.save(preview, quality=91, optimize=True, subsampling=0)
    # Derive device pixels from the shipped preview for exact reconstruction.
    with Image.open(preview) as stored:
        pixels = bytearray()
        for red, green, blue in stored.convert("RGB").get_flattened_data():
            pixels.extend(struct.pack("<H", (red >> 3) << 11 | (green >> 2) << 5 | blue >> 3))
    image_path = ROOT / "media/images/sea-dawn.rgb565"
    image_path.write_bytes(pixels)

    ogg = ROOT / "media/audio/sea-dawn.ogg"
    with tempfile.TemporaryDirectory() as directory:
        wav = Path(directory) / "sea-dawn.wav"
        write_melody(wav)
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav),
                        "-c:a", "libopus", "-b:a", "28k", "-vbr", "off",
                        "-application", "audio", "-frame_duration", "60",
                        "-fflags", "+bitexact", str(ogg)], check=True)
    audio_path = ROOT / "media/audio/sea-dawn.p3"
    device_audio = pack_p3(ogg.read_bytes())
    audio_path.write_bytes(device_audio)

    def asset(path: Path) -> dict:
        return {"path": path.relative_to(ROOT).as_posix(), "bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

    catalog_path = ROOT / "media/catalog.json"
    catalog = (json.loads(catalog_path.read_text(encoding="utf-8")) if catalog_path.exists()
               else {"version": 1, "items": []})
    demo_items = [
        {"id": "sea-dawn-image", "kind": "image", "title": "海边灯塔",
         "aliases": ["灯塔", "灯塔日出", "测试图片", "测试图", "演示图片"],
         "format": "rgb565le", "width": 240, "height": 240,
         "preview": {"mime_type": "image/jpeg", **asset(preview)}, **asset(image_path)},
        {"id": "sea-dawn-audio", "kind": "audio", "title": "海边晨光",
         "aliases": ["晨光", "测试音乐", "测试音频", "演示旋律", "灯塔音乐"],
         "format": "opus-p3", "sample_rate": RATE, "channels": 1, "frame_ms": 60,
         "duration_ms": 60 * (len(list(opus_packets(ogg.read_bytes()))) - 2),
         "preview": {"mime_type": "audio/ogg", "duration_ms": round(DURATION * 1000),
                     **asset(ogg)}, **asset(audio_path)},
    ]
    replacements = {item["id"]: item for item in demo_items}
    catalog["items"] = [replacements.pop(item["id"], item) for item in catalog["items"]]
    catalog["items"].extend(replacements.values())
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
