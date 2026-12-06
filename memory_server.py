"""Xiaozhi memory and media MCP server (stdio).

Exposes three tools that read and write Markdown notes in the `memories/`
directory of the current GitHub repository through the GitHub Contents API.

Constraints enforced by this module:
- only files under `memories/` can be read or written
- no delete, no workflow changes, no arbitrary paths, no shell execution
- a note is reported as saved only after GitHub confirms the commit
- obvious credentials / tokens / endpoints are refused before writing
"""

from __future__ import annotations

import base64
import binascii
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

from tools.aihot_news import find_ai_news, read_ai_news
from tools.media_catalog import find_media

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("MEMORY_SERVER")

BEIJING = timezone(timedelta(hours=8))
MEMORY_DIR = "memories"
FILENAME_RE = re.compile(r"^memory_(\d{1,6})\.md$")
MAX_TITLE_LEN = 100
MAX_CONTENT_LEN = 5000
MAX_LIST_ITEMS = 50
DEFAULT_LIST_ITEMS = 20
MAX_READ_CHARS = 4000

SENSITIVE_PATTERNS = [
    (r"github_pat_[A-Za-z0-9_]{20,}", "GitHub fine-grained PAT"),
    (r"\bgh[pousr]_[A-Za-z0-9]{20,}", "GitHub token"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "private key"),
    (r"\bwss://[^\s]*token=", "MCP endpoint credential"),
    (r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}", "JWT"),
    (r"(?i)\b(password|passwd|api[ _-]?key|secret|access[ _-]?token)\b", "credential keyword"),
]

mcp = FastMCP("XiaozhiMemory")
mcp.tool()(find_media)
mcp.tool()(find_ai_news)
mcp.tool()(read_ai_news)


class MemoryError_(Exception):
    """Raised for expected, user-facing failures."""


class GitHubClient:
    """Minimal Contents API client. Never logs or returns the token."""

    def __init__(
        self,
        token: str,
        repository: str,
        branch: str = "main",
        api_base: str = "https://api.github.com",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not token:
            raise MemoryError_("缺少 GITHUB_TOKEN")
        if not repository or "/" not in repository:
            raise MemoryError_("GITHUB_REPOSITORY 必须是 owner/repo 形式")
        self._repository = repository
        self._branch = branch
        self._client = httpx.Client(
            base_url=api_base,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "xiaozhi-memory-mcp",
            },
            timeout=20.0,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise MemoryError_(f"GitHub 请求失败: {exc.__class__.__name__}") from None

    def list_dir(self, path: str) -> list[dict[str, Any]]:
        response = self._request(
            "GET",
            f"/repos/{self._repository}/contents/{path}",
            params={"ref": self._branch},
        )
        if response.status_code == 404:
            return []
        if response.status_code != 200:
            raise MemoryError_(f"读取目录失败: HTTP {response.status_code}")
        data = response.json()
        return data if isinstance(data, list) else []

    def get_file(self, path: str) -> str | None:
        response = self._request(
            "GET",
            f"/repos/{self._repository}/contents/{path}",
            params={"ref": self._branch},
        )
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise MemoryError_(f"读取文件失败: HTTP {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("type") != "file":
            raise MemoryError_("目标不是普通文件")
        try:
            return base64.b64decode(payload.get("content", "")).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            raise MemoryError_("文件内容无法解码为 UTF-8") from None

    def put_file(self, path: str, text: str, message: str) -> dict[str, Any]:
        body = {
            "message": message,
            "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
            "branch": self._branch,
        }
        response = self._request(
            "PUT", f"/repos/{self._repository}/contents/{path}", json=body
        )
        if response.status_code in (200, 201):
            return response.json()
        if response.status_code in (409, 422):
            raise MemoryError_("CONFLICT")
        raise MemoryError_(f"写入失败: HTTP {response.status_code}")


def _client() -> GitHubClient:
    return GitHubClient(
        token=os.environ.get("GITHUB_TOKEN", ""),
        repository=os.environ.get("GITHUB_REPOSITORY", ""),
        branch=os.environ.get("GITHUB_BRANCH", "main"),
        api_base=os.environ.get("GITHUB_API_BASE", "https://api.github.com"),
    )


def _normalize_id(raw: Any) -> int:
    text = str(raw).strip().lower()
    match = re.search(r"(\d{1,6})", text)
    if not match:
        raise MemoryError_("记录编号必须是数字，例如 1 或 001")
    number = int(match.group(1))
    if number <= 0:
        raise MemoryError_("记录编号必须大于 0")
    return number


def _filename(number: int) -> str:
    return f"memory_{number:03d}.md"


def _path(number: int) -> str:
    return f"{MEMORY_DIR}/{_filename(number)}"


def _render(number: int, title: str, content: str, created: str) -> str:
    return (
        "---\n"
        f"id: {number:03d}\n"
        f"title: {title}\n"
        f"created: {created}\n"
        "---\n\n"
        f"# {title}\n\n"
        f"{content.strip()}\n"
    )


def _parse(text: str) -> dict[str, str]:
    title = ""
    created = ""
    for line in text.splitlines()[:12]:
        if line.startswith("title:"):
            title = line.split(":", 1)[1].strip()
        elif line.startswith("created:"):
            created = line.split(":", 1)[1].strip()
    if not title:
        for line in text.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
    return {"title": title, "created": created}


def _sensitive_reason(text: str) -> str | None:
    for pattern, label in SENSITIVE_PATTERNS:
        if re.search(pattern, text):
            return label
    return None


def _existing_numbers(client: GitHubClient) -> list[int]:
    numbers = []
    for entry in client.list_dir(MEMORY_DIR):
        name = entry.get("name", "")
        match = FILENAME_RE.match(name)
        if match:
            numbers.append(int(match.group(1)))
    return sorted(numbers)


@mcp.tool()
def save_memory(title: str, content: str) -> dict[str, Any]:
    """把用户要求记录的信息保存到 GitHub 仓库 memories/ 目录下的新 Markdown 文件。

    参数:
        title: 记录标题，不超过 100 字符
        content: 记录正文，不超过 5000 字符
    返回:
        成功时返回记录编号、文件路径、提交信息；写入未确认成功时返回 error
    """
    title = (title or "").strip()
    content = (content or "").strip()
    if not title:
        return {"error": "标题不能为空"}
    if not content:
        return {"error": "正文不能为空"}
    if len(title) > MAX_TITLE_LEN:
        return {"error": f"标题过长，最多 {MAX_TITLE_LEN} 字符"}
    if len(content) > MAX_CONTENT_LEN:
        return {"error": f"正文过长，最多 {MAX_CONTENT_LEN} 字符"}

    reason = _sensitive_reason(f"{title}\n{content}")
    if reason:
        return {"error": f"拒绝写入：内容疑似包含敏感信息（{reason}），公开仓库不保存凭据"}

    created = datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M:%S")
    client = _client()
    try:
        numbers = _existing_numbers(client)
        number = (max(numbers) + 1) if numbers else 1
        for _ in range(3):
            path = _path(number)
            text = _render(number, title, content, created)
            try:
                result = client.put_file(
                    path, text, f"memory: add {_filename(number)} {title}"
                )
            except MemoryError_ as exc:
                if str(exc) != "CONFLICT":
                    return {"error": str(exc)}
                number += 1
                continue
            commit = (result.get("commit") or {}).get("sha", "")
            return {
                "status": "saved",
                "memory_id": f"{number:03d}",
                "path": path,
                "title": title,
                "created": created,
                "commit": commit[:12],
            }
        return {"error": "写入冲突次数过多，请重试"}
    except MemoryError_ as exc:
        return {"error": str(exc)}
    finally:
        client.close()


@mcp.tool()
def list_memories() -> dict[str, Any]:
    """列出已保存的记忆记录，返回编号、标题和创建时间。

    返回:
        记录数量与列表（按编号倒序，最多 50 条，默认 20 条）
    """
    client = _client()
    try:
        numbers = _existing_numbers(client)
        if not numbers:
            return {"count": 0, "items": []}
        selected = sorted(numbers, reverse=True)[:DEFAULT_LIST_ITEMS]
        items = []
        for number in selected:
            text = client.get_file(_path(number))
            if text is None:
                continue
            meta = _parse(text)
            items.append(
                {
                    "memory_id": f"{number:03d}",
                    "title": meta["title"][:60],
                    "created": meta["created"],
                    "path": _path(number),
                }
            )
        return {"count": len(items), "total": len(numbers), "items": items}
    except MemoryError_ as exc:
        return {"error": str(exc)}
    finally:
        client.close()


@mcp.tool()
def read_memory(memory_id: str) -> dict[str, Any]:
    """按记录编号读取指定记忆文件的实际内容。

    参数:
        memory_id: 记录编号，例如 "001" 或 1
    返回:
        记录编号、标题、创建时间与正文内容
    """
    try:
        number = _normalize_id(memory_id)
    except MemoryError_ as exc:
        return {"error": str(exc)}

    client = _client()
    try:
        text = client.get_file(_path(number))
        if text is None:
            return {"error": f"没有找到编号 {number:03d} 的记录"}
        meta = _parse(text)
        return {
            "memory_id": f"{number:03d}",
            "title": meta["title"],
            "created": meta["created"],
            "path": _path(number),
            "content": text[:MAX_READ_CHARS],
            "truncated": len(text) > MAX_READ_CHARS,
        }
    except MemoryError_ as exc:
        return {"error": str(exc)}
    finally:
        client.close()


if __name__ == "__main__":
    mcp.run(transport="stdio")
