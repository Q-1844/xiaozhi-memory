"""Offline tests for memory_server (no network, no real credentials)."""

import base64
import json
import unittest

import httpx

import memory_server as ms


class FakeGitHub:
    """In-memory stand-in for the GitHub Contents API."""

    def __init__(self):
        self.files: dict[str, str] = {}
        self.put_calls = 0

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            prefix = "/repos/Q-1844/xiaozhi-memory/contents/"
            assert path.startswith(prefix), path
            rel = path[len(prefix):]

            if request.method == "GET" and rel == ms.MEMORY_DIR:
                if not self.files:
                    return httpx.Response(404, json={"message": "Not Found"})
                return httpx.Response(
                    200,
                    json=[
                        {"name": name.split("/")[-1], "type": "file", "path": name}
                        for name in sorted(self.files)
                    ],
                )

            if request.method == "GET":
                if rel not in self.files:
                    return httpx.Response(404, json={"message": "Not Found"})
                encoded = base64.b64encode(self.files[rel].encode("utf-8")).decode()
                return httpx.Response(
                    200, json={"type": "file", "path": rel, "content": encoded}
                )

            if request.method == "PUT":
                body = json.loads(request.content.decode("utf-8"))
                if rel in self.files:
                    return httpx.Response(422, json={"message": "sha wasn't supplied"})
                self.files[rel] = base64.b64decode(body["content"]).decode("utf-8")
                self.put_calls += 1
                return httpx.Response(
                    201, json={"commit": {"sha": "abcdef1234567890"}}
                )

            return httpx.Response(405, json={"message": "Method Not Allowed"})

        return httpx.MockTransport(handler)


class HelperTests(unittest.TestCase):
    def test_normalize_id(self):
        self.assertEqual(ms._normalize_id("1"), 1)
        self.assertEqual(ms._normalize_id("001"), 1)
        self.assertEqual(ms._normalize_id("memory_012"), 12)
        with self.assertRaises(ms.MemoryError_):
            ms._normalize_id("abc")

    def test_filename_and_path(self):
        self.assertEqual(ms._filename(1), "memory_001.md")
        self.assertEqual(ms._path(12), "memories/memory_012.md")

    def test_render_parse_roundtrip(self):
        text = ms._render(3, "标题", "正文内容", "2026-12-05 21:00:00")
        meta = ms._parse(text)
        self.assertEqual(meta["title"], "标题")
        self.assertEqual(meta["created"], "2026-12-05 21:00:00")
        self.assertIn("正文内容", text)

    def test_sensitive_detection(self):
        self.assertIsNotNone(ms._sensitive_reason("token is github_pat_ABCDEFGHIJKLMNOPQRST"))
        self.assertIsNotNone(ms._sensitive_reason("wss://api.xiaozhi.me/mcp/?token=abc"))
        self.assertIsNotNone(ms._sensitive_reason("my password is 123"))
        self.assertIsNone(ms._sensitive_reason("今天成功连接了 GitHub 记忆库"))


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGitHub()
        self._original_client = ms._client
        ms._client = lambda: ms.GitHubClient(
            token="test-token",
            repository="Q-1844/xiaozhi-memory",
            transport=self.fake.transport(),
        )

    def tearDown(self):
        ms._client = self._original_client

    def test_save_then_list_then_read(self):
        saved = ms.save_memory("测试记录", "今天成功连接了 GitHub 记忆库")
        self.assertEqual(saved["status"], "saved")
        self.assertEqual(saved["memory_id"], "001")
        self.assertEqual(saved["path"], "memories/memory_001.md")
        self.assertEqual(self.fake.put_calls, 1)

        listed = ms.list_memories()
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["items"][0]["memory_id"], "001")
        self.assertEqual(listed["items"][0]["title"], "测试记录")

        read = ms.read_memory("1")
        self.assertEqual(read["memory_id"], "001")
        self.assertIn("今天成功连接了 GitHub 记忆库", read["content"])

    def test_ids_increment(self):
        ms.save_memory("第一条", "内容一")
        second = ms.save_memory("第二条", "内容二")
        self.assertEqual(second["memory_id"], "002")

    def test_read_missing(self):
        result = ms.read_memory("9")
        self.assertIn("error", result)

    def test_empty_list(self):
        self.assertEqual(ms.list_memories(), {"count": 0, "items": []})

    def test_reject_sensitive(self):
        result = ms.save_memory("凭据", "github_pat_ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        self.assertIn("error", result)
        self.assertEqual(self.fake.put_calls, 0)

    def test_reject_empty(self):
        self.assertIn("error", ms.save_memory("", "内容"))
        self.assertIn("error", ms.save_memory("标题", "   "))

    def test_only_memories_dir_writable(self):
        ms.save_memory("路径检查", "内容")
        self.assertEqual(list(self.fake.files), ["memories/memory_001.md"])


if __name__ == "__main__":
    unittest.main()
