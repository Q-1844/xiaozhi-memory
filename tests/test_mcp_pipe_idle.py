"""Offline tests for the mcp_pipe idle / max-runtime helpers (no network)."""

import os
import unittest

import mcp_pipe


class ToolCallDetectionTest(unittest.TestCase):
    def test_tools_call_request(self):
        msg = '{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"save_memory"}}'
        self.assertTrue(mcp_pipe.is_tool_call(msg))

    def test_other_methods_are_not_tool_use(self):
        for method in ("initialize", "tools/list", "notifications/initialized", "ping"):
            msg = '{"jsonrpc":"2.0","id":1,"method":"%s"}' % method
            self.assertFalse(mcp_pipe.is_tool_call(msg), method)

    def test_response_is_not_tool_use(self):
        self.assertFalse(mcp_pipe.is_tool_call('{"jsonrpc":"2.0","id":1,"result":{}}'))

    def test_batch_containing_tool_call(self):
        msg = ('[{"jsonrpc":"2.0","id":1,"method":"tools/list"},'
               '{"jsonrpc":"2.0","id":2,"method":"tools/call"}]')
        self.assertTrue(mcp_pipe.is_tool_call(msg))

    def test_invalid_payload(self):
        for msg in ("", "not json", "null", "123"):
            self.assertFalse(mcp_pipe.is_tool_call(msg), msg)

    def test_mark_tool_use_updates_timestamp(self):
        before = mcp_pipe.LAST_TOOL_USE
        self.assertFalse(mcp_pipe.mark_tool_use('{"method":"tools/list"}'))
        self.assertEqual(mcp_pipe.LAST_TOOL_USE, before)
        self.assertTrue(mcp_pipe.mark_tool_use('{"method":"tools/call"}'))
        self.assertGreaterEqual(mcp_pipe.LAST_TOOL_USE, before)


class ParseMinutesTest(unittest.TestCase):
    def setUp(self):
        self.saved = {k: os.environ.get(k) for k in
                      ("MCP_IDLE_TIMEOUT_MINUTES", "MCP_MAX_RUNTIME_MINUTES")}

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_valid_value(self):
        os.environ["MCP_IDLE_TIMEOUT_MINUTES"] = "120"
        self.assertEqual(mcp_pipe.parse_minutes("MCP_IDLE_TIMEOUT_MINUTES"), 120.0)

    def test_empty_and_missing_use_default(self):
        os.environ.pop("MCP_IDLE_TIMEOUT_MINUTES", None)
        self.assertEqual(mcp_pipe.parse_minutes("MCP_IDLE_TIMEOUT_MINUTES", 90), 90.0)
        os.environ["MCP_IDLE_TIMEOUT_MINUTES"] = "   "
        self.assertEqual(mcp_pipe.parse_minutes("MCP_IDLE_TIMEOUT_MINUTES", 90), 90.0)

    def test_invalid_and_non_positive_disable_limit(self):
        os.environ["MCP_IDLE_TIMEOUT_MINUTES"] = "abc"
        self.assertEqual(mcp_pipe.parse_minutes("MCP_IDLE_TIMEOUT_MINUTES", 90), 90.0)
        os.environ["MCP_IDLE_TIMEOUT_MINUTES"] = "0"
        self.assertEqual(mcp_pipe.parse_minutes("MCP_IDLE_TIMEOUT_MINUTES", 90), 0.0)
        os.environ["MCP_IDLE_TIMEOUT_MINUTES"] = "-5"
        self.assertEqual(mcp_pipe.parse_minutes("MCP_IDLE_TIMEOUT_MINUTES", 90), 0.0)


if __name__ == "__main__":
    unittest.main()
