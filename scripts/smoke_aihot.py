"""Verify AIHOT through the same MCP server used by the bridge."""

import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


async def check():
    network_settings = {
        key: value for key, value in os.environ.items()
        if key.upper() in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
                           "SSL_CERT_FILE", "SSL_CERT_DIR"}
    }
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "memory_server.py")],
                                   env=network_settings)
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            feeds = (("recent", {}), ("Claude", {"query": "Claude"}), ("hot", {"kind": "hot"}))
            for label, arguments in feeds:
                response = await session.call_tool("find_ai_news", {"limit": 5, **arguments})
                if response.isError:
                    raise RuntimeError(f"AIHOT {label}: lookup tool call failed")
                result = json.loads(response.content[0].text)
                if result["status"] not in {"ok", "no_results"}:
                    raise RuntimeError(f"AIHOT {label}: {result['message']}")
                print(f"AIHOT {label}: {result['status']}, {result['count']} items")
                if result["status"] == "ok":
                    position = min(3, result["count"])
                    response = await session.call_tool("read_ai_news", {
                        "result_set_id": result["result_set_id"], "position": position,
                    })
                    if response.isError:
                        raise RuntimeError(f"AIHOT {label}: detail tool call failed")
                    detail = json.loads(response.content[0].text)
                    if detail["status"] != "ok" or detail["detail"]["title"] != result["items"][position - 1]["title"]:
                        raise RuntimeError(f"AIHOT {label}: ordinal detail failed")
                    if "detail_notice" in detail["detail"]:
                        raise RuntimeError(f"AIHOT {label}: {detail['detail']['detail_notice']}")
                    print(f"AIHOT {label}: detail {position} verified")


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(check(), timeout=70))
