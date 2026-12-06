"""Catalog integrity and actual MCP stdio contract, using no credentials."""
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from scripts.generate_demo_media import pack_p3
from tools.media_catalog import RAW_ROOT, ROOT, find_media, read_catalog

COMMIT = "a" * 40


class CatalogTests(unittest.TestCase):
    def test_files_match_catalog(self):
        for item in read_catalog():
            for asset in (item, item["preview"]):
                data = (ROOT / asset["path"]).read_bytes()
                self.assertEqual(len(data), asset["bytes"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), asset["sha256"])

    @unittest.skipUnless(shutil.which("ffprobe") and shutil.which("ffmpeg"), "FFmpeg tools are not installed")
    def test_decode_previews_and_match_p3_packets(self):
        for item in read_catalog():
            preview = ROOT / item["preview"]["path"]
            metadata = json.loads(subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(preview)]
            ))["streams"][0]
            subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(preview),
                            "-f", "null", "-"], check=True)
            if item["kind"] == "image":
                self.assertEqual((metadata["codec_name"], metadata["width"], metadata["height"]),
                                 ("mjpeg", 240, 240))
            else:
                self.assertEqual((metadata["codec_name"], metadata["channels"]), ("opus", 1))
                self.assertEqual(pack_p3(preview.read_bytes()), (ROOT / item["path"]).read_bytes())

    def test_spoken_query_and_kind_filter(self):
        with patch.dict(os.environ, {"GITHUB_SHA": COMMIT}, clear=True):
            result = find_media("请找 GitHub 里的测试图片和测试音乐")
            self.assertEqual({item["kind"] for item in result["items"]}, {"image", "audio"})
            audio = find_media("测试音乐", "audio")["items"][0]
            self.assertEqual(audio["device_arguments"]["url"], f"{RAW_ROOT}/{COMMIT}/media/audio/sea-dawn.p3")
            self.assertEqual(audio["device_arguments"]["sha256"], audio["sha256"])
            self.assertEqual(find_media("测试音乐", "image")["status"], "not_found")
            self.assertEqual(find_media("火星新闻")["status"], "not_found")

    def test_unconfigured_snapshot_omits_device_arguments(self):
        with patch.dict(os.environ, {"GITHUB_SHA": "bad/ref"}, clear=True):
            self.assertNotIn("device_arguments", find_media("灯塔")["items"][0])

    def test_catalog_rejects_path_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "media").mkdir()
            item = read_catalog()[0]
            item["path"] = "media/images/../sea-dawn.rgb565"
            (root / "media/catalog.json").write_text(json.dumps({"version": 1, "items": [item]}))
            with self.assertRaisesRegex(ValueError, "media path"):
                read_catalog(root)


class McpIntegrationTests(unittest.TestCase):
    def test_stdio_discovers_legacy_tools_and_calls_media(self):
        async def check():
            params = StdioServerParameters(command=sys.executable,
                                           args=[str(ROOT / "memory_server.py")],
                                           env={"XIAOZHI_MEDIA_COMMIT": COMMIT})
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = {tool.name: tool.inputSchema for tool in (await session.list_tools()).tools}
                    self.assertEqual(set(tools), {"find_media", "find_ai_news", "read_ai_news", "save_memory", "read_memory", "list_memories"})
                    self.assertEqual(set(tools["save_memory"]["required"]), {"title", "content"})
                    self.assertEqual(tools["read_memory"]["required"], ["memory_id"])
                    self.assertEqual(tools["find_media"]["properties"]["kind"]["enum"],
                                     ["all", "image", "audio"])
                    self.assertEqual(tools["read_ai_news"]["required"], ["result_set_id", "position"])
                    found = await session.call_tool("find_media", {"query": "测试图", "kind": "image"})
                    self.assertFalse(found.isError)
                    payload = json.loads(found.content[0].text)
                    self.assertEqual(payload["items"][0]["id"], "sea-dawn-image")
                    missing = await session.call_tool("find_media", {"query": "火星新闻"})
                    self.assertEqual(json.loads(missing.content[0].text)["status"], "not_found")
                    invalid = await session.call_tool("find_media", {"kind": "video"})
                    self.assertTrue(invalid.isError)

        asyncio.run(asyncio.wait_for(check(), timeout=15))
