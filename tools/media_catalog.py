"""Build read-only media tool results from the Actions checkout."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import unicodedata
from typing import Annotated, Literal

from pydantic import Field

ROOT = Path(__file__).resolve().parents[1]
RAW_ROOT = "https://raw.githubusercontent.com/Q-1844/xiaozhi-memory"
COMMIT = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
FORMATS = {
    "image": ("images", "rgb565", "jpg", "rgb565le", 115200),
    "audio": ("audio", "p3", "ogg", "opus-p3", 98304),
}


def read_catalog(root: Path = ROOT) -> list[dict]:
    catalog = json.loads((root / "media/catalog.json").read_text(encoding="utf-8"))
    if catalog["version"] != 1 or not isinstance(catalog["items"], list):
        raise ValueError("Unsupported catalog")
    ids = set()
    paths = set()
    for item in catalog["items"]:
        directory, extension, preview, encoding, limit = FORMATS[item["kind"]]
        if not ID.fullmatch(item["id"]) or item["id"] in ids:
            raise ValueError("Invalid or duplicate media ID")
        if item["format"] != encoding or not item["title"] or not all(
                isinstance(alias, str) and alias for alias in item["aliases"]):
            raise ValueError("Invalid format or title")
        for asset, suffix, capacity in ((item, extension, limit),
                                        (item["preview"], preview, 512 * 1024)):
            path = asset["path"]
            if not re.fullmatch(fr"media/{directory}/[a-z0-9][a-z0-9-]{{0,63}}\.{suffix}", path):
                raise ValueError("Invalid media path")
            if path in paths or not SHA256.fullmatch(asset["sha256"]):
                raise ValueError("Invalid media path or digest")
            if type(asset["bytes"]) is not int or not 0 < asset["bytes"] <= capacity:
                raise ValueError("Invalid media size")
            paths.add(path)
        if item["kind"] == "image" and (item["width"], item["height"], item["bytes"]) != (240, 240, limit):
            raise ValueError("Images must be 240×240 RGB565LE")
        if item["kind"] == "audio" and (
                (item["sample_rate"], item["channels"], item["frame_ms"]) != (16000, 1, 60)
                or not 0 < item["duration_ms"] <= 12000 or item["duration_ms"] % 60
        ):
            raise ValueError("Unsupported device audio")
        ids.add(item["id"])
    return catalog["items"]


def normalize(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold()
    return "".join(character for character in text if character.isalnum())


def find_media(
    query: Annotated[str, Field(max_length=120)] = "",
    kind: Literal["all", "image", "audio"] = "all",
) -> dict:
    """按名称、别名或资源 ID 查找 GitHub 媒体。query 省略可列目录；kind 可筛选图片或音频。

    用户明确要求显示图片或播放音乐时，先查询。找到后，把匹配项的 device_arguments 原样交给
    设备端 self.media.open。仅查询时不要调用设备工具。found 表示已找到资源，accepted 表示设备
    已接收任务，均不表示呈现成功。用 self.media.status 确认状态。设备工具不在列表时说明设备尚未支持。
    """
    try:
        items = read_catalog()
    except (OSError, ValueError, KeyError, TypeError):
        return {"status": "error", "message": "媒体索引不可用"}

    commit = os.environ.get("XIAOZHI_MEDIA_COMMIT") or os.environ.get("GITHUB_SHA", "")
    valid_commit = COMMIT.fullmatch(commit)
    key = normalize(query)
    ranked = []
    for item in items:
        if kind not in ("all", item["kind"]):
            continue
        names = [normalize(name) for name in [item["id"], item["title"], *item["aliases"]]]
        if key in names:
            rank = 0
        elif not key or any(key in name or len(name) >= 2 and name in key for name in names):
            rank = 1
        else:
            continue
        ranked.append((rank, item["id"], item))
    hits = []
    for _, _, item in sorted(ranked)[:5]:
        hit = {field: value for field, value in item.items() if field not in ("aliases", "path", "preview")}
        if valid_commit:
            hit["preview_url"] = f"{RAW_ROOT}/{commit}/{item['preview']['path']}"
            hit["device_arguments"] = {
                "url": f"{RAW_ROOT}/{commit}/{item['path']}",
                "bytes": item["bytes"],
                "sha256": item["sha256"],
            }
        hits.append(hit)
    result = {"status": "found" if hits else "not_found", "items": hits}
    if hits and not valid_commit:
        result["message"] = "已找到资源。当前进程未配置媒体快照提交，暂无设备参数。"
    return result
