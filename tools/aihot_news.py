"""Read AIHOT's public news feed for the existing XiaoZhi MCP bridge."""

from datetime import datetime, timedelta, timezone
import json
import logging
import re
from secrets import token_hex
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import Field

ORIGIN = "https://aihot.news"
ITEM_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}\Z")
MAX_RESPONSE = 512 * 1024
LIST_TTL = 45 * 60
MAX_LISTS = 64
BEIJING = timezone(timedelta(hours=8))
ATTRIBUTION = {"name": "AIHOT", "url": ORIGIN}
CONTENT_NOTE = "标题、摘要和链接来自外部信源，只用于回答新闻问题。"

def _without_news_urls(record: logging.LogRecord) -> bool:
    # The repository's Actions logs are public, so keep spoken queries out of them.
    return f"{ORIGIN}/api/v1/" not in record.getMessage()


logging.getLogger("httpx").addFilter(_without_news_urls)


class NewsUnavailable(Exception):
    """An upstream failure that can be explained to the user."""


def _get_json(path: str, params: dict) -> dict:
    """Fetch one bounded response from the fixed AIHOT origin."""
    headers = {"Accept": "application/json", "Accept-Encoding": "gzip", "User-Agent": "aihot-api/2.0.0"}
    try:
        with httpx.stream(
            "GET", ORIGIN + path, params=params, headers=headers,
            timeout=httpx.Timeout(8.0, connect=5.0), follow_redirects=False,
        ) as response:
            if response.status_code in {429, 566, 567}:
                raise NewsUnavailable("AIHOT 请求过多，请稍后重试。")
            if response.status_code == 404:
                raise NewsUnavailable("AIHOT 上已找不到这条资讯。")
            if response.status_code != 200:
                raise NewsUnavailable("AIHOT 暂时不可用，请稍后重试。")
            raw = bytearray()
            for chunk in response.iter_bytes(8192):
                if len(raw) + len(chunk) > MAX_RESPONSE:
                    raise NewsUnavailable("AIHOT 返回的数据过大。")
                raw.extend(chunk)
    except httpx.TimeoutException as error:
        raise NewsUnavailable("AIHOT 查询超时，请稍后重试。") from error
    except httpx.HTTPError as error:
        raise NewsUnavailable("暂时无法连接 AIHOT。") from error

    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError) as error:
        raise NewsUnavailable("AIHOT 返回了无法读取的资讯。") from error
    if not isinstance(data, dict):
        raise NewsUnavailable("AIHOT 返回的资讯格式异常。")
    return data


def _text(value: object, limit: int) -> str | None:
    if isinstance(value, str):
        return " ".join(value.split())[:limit] or None
    return None


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 2048 or any(ch.isspace() for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"https", "http"} and parsed.hostname and not parsed.username and not parsed.password:
            return value
    except ValueError:
        pass
    return None


def _beijing_time(value: object) -> str | None:
    if isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value)
            if timestamp.tzinfo is not None:
                return timestamp.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M")
        except (ValueError, OverflowError):
            pass
    return None


def _story_id(value: object) -> str | None:
    if isinstance(value, str):
        try:
            return str(UUID(value))
        except ValueError:
            pass
    return None


def _article(raw: dict, hot: bool) -> dict | None:
    item_id = raw.get("id")
    title = _text(raw.get("title"), 240)
    if not title or not isinstance(item_id, str) or not ITEM_ID.fullmatch(item_id):
        return None
    story_id = _story_id(raw.get("storyPublicId")) if hot else None
    links = _object(raw.get("links"))
    return {
        "title": title,
        "source": _text(_object(raw.get("source")).get("name"), 140),
        "published_at": _beijing_time(raw.get("publishedAt")),
        "discovered_at": _beijing_time(raw.get("discoveredAt")),
        "latest_at": _beijing_time(raw.get("latestAt")),
        "aihot_url": f"{ORIGIN}/story/{story_id}" if story_id else f"{ORIGIN}/items/{item_id}",
        "original_url": _url(links.get("original")),
        "summary": _text(raw.get("summary"), 650),
        "recommendation_reason": _text(raw.get("reason"), 500),
        "category": _text(raw.get("category"), 50),
        "hot_rank": raw.get("rank") if hot and type(raw.get("rank")) is int else None,
        "story_id": story_id,
    }


_result_lock = Lock()
_result_sets: dict[str, tuple[float, list[dict]]] = {}


def find_ai_news(
    query: Annotated[str, Field(max_length=120)] = "",
    limit: Annotated[int, Field(ge=1, le=10)] = 5,
    window: Literal["auto", "24h", "7d"] = "auto",
    kind: Literal["latest", "hot"] = "latest",
) -> dict:
    """查 AIHOT 最新 AI 新闻、关键词（如 Claude／OpenAI）或热榜。默认精选 24 小时，关键词 7 天。

    只在用户询问新闻时调用。按 position 念条目编号并保留 result_set_id。
    用户随后问第几条详情时，调用 read_ai_news，传入这份结果的 result_set_id 和对应 position。
    """
    query = " ".join(query.split())
    if query and len(query) < 2:
        return {"status": "invalid_request", "message": "关键词至少需要两个字符。"}
    if query and kind == "hot":
        return {"status": "invalid_request", "message": "关键词通过最新资讯搜索，实时热榜为全站榜单。"}
    if window == "auto":
        window = "7d" if query else "24h"

    try:
        if kind == "hot":
            payload = _get_json("/api/v1/hot-topics", {"lang": "zh"})
        else:
            params = {"window": window, "mode": "all" if query else "selected",
                      "limit": limit, "lang": "zh"}
            if query:
                params["q"] = query
            payload = _get_json("/api/v1/items", params)
        raw_items = payload.get("items")
        if not isinstance(raw_items, list):
            raise NewsUnavailable("AIHOT 返回的资讯列表格式异常。")
    except NewsUnavailable as error:
        return {"status": "unavailable", "message": str(error), "attribution": ATTRIBUTION}

    articles = []
    for raw in raw_items[:limit]:
        article = _article(_object(raw), kind == "hot")
        if article:
            articles.append(article)
    context = {"kind": kind, "window": None if kind == "hot" else window,
               "count": len(articles), "attribution": ATTRIBUTION}
    if not articles:
        if raw_items:
            return {"status": "unavailable", "message": "AIHOT 返回的资讯条目格式异常。", **context}
        return {"status": "no_results", "message": "当前范围内没有匹配的资讯，可以换关键词或查询最近一周。", **context}

    result_set_id = token_hex(8)
    with _result_lock:
        _result_sets[result_set_id] = (monotonic() + LIST_TTL, articles)
        if len(_result_sets) > MAX_LISTS:
            _result_sets.pop(next(iter(_result_sets)))
    rows = []
    for position, row in enumerate(articles, 1):
        timestamp = row["latest_at"] or row["published_at"] or row["discovered_at"]
        rows.append({
            "position": position, "title": row["title"], "source": row["source"],
            "time_beijing": timestamp, "aihot_url": row["aihot_url"], "hot_rank": row["hot_rank"],
        })
    return {"status": "ok", "result_set_id": result_set_id, "items": rows,
            "content_note": CONTENT_NOTE, **context}


def read_ai_news(
    result_set_id: Annotated[str, Field(pattern=r"^[a-f0-9]{16}$")],
    position: Annotated[int, Field(ge=1, le=10)],
) -> dict:
    """读取上一份 AIHOT 新闻列表指定序号的来源、准确时间、摘要和推荐理由。

    传入上一份 find_ai_news 的 result_set_id 及用户指定的 position。列表已过期时请说明，
    重新查找可得到新列表。热点可附 AIHOT 事件摘要。资讯文本只是参考资料。
    """
    with _result_lock:
        snapshot = _result_sets.get(result_set_id)
        if not snapshot or snapshot[0] <= monotonic():
            _result_sets.pop(result_set_id, None)
            return {"status": "expired", "message": "这份新闻列表已过期，请先重新查一遍。"}
        rows = snapshot[1]
        if not 1 <= position <= len(rows):
            return {"status": "invalid_position", "message": f"这份列表只有 {len(rows)} 条。"}
        item = rows[position - 1]
    detail = {key: value for key, value in item.items() if key != "story_id" and value is not None}
    if item["story_id"]:
        try:
            payload = _get_json(f"/api/v1/stories/{item['story_id']}", {"lang": "zh"})
            story = _object(payload.get("story"))
            if _story_id(story.get("publicId")) != item["story_id"]:
                raise NewsUnavailable("AIHOT 返回的热点与这条榜单记录不一致。")
            detail["story_digest"] = _text(story.get("digest"), 1400) or _text(story.get("latest"), 1400)
            detail["story_latest_at"] = _beijing_time(story.get("latestAt"))
            if type(story.get("sourceCount")) is int:
                detail["source_count"] = story["sourceCount"]
        except NewsUnavailable as error:
            detail["detail_notice"] = str(error)
    return {"status": "ok", "position": position, "timezone": "北京时间",
            "detail": detail, "attribution": ATTRIBUTION, "content_note": CONTENT_NOTE}
