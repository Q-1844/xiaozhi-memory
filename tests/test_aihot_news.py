"""Tests for the news list, original numbering and AIHOT error handling."""

from unittest import TestCase
from unittest.mock import patch

import httpx

from tools import aihot_news as news


def example_item(index: int) -> dict:
    return {
        "id": f"item-{index}",
        "title": f"示例新闻 {index}",
        "source": {"name": "示例媒体"},
        "publishedAt": "2026-12-06T00:30:00Z",
        "summary": f"这是一条编号为 {index} 的摘要。",
        "reason": "官方发布。",
        "links": {"original": f"https://example.org/news/{index}"},
    }


class NewsTests(TestCase):
    def setUp(self):
        with news._result_lock:
            news._result_sets.clear()

    @patch.object(news, "_get_json")
    def test_detail_uses_saved_list_even_after_another_search(self, request):
        request.side_effect = [
            {"items": [example_item(1), example_item(2), example_item(3)]},
            {"items": [example_item(4)]},
        ]
        first = news.find_ai_news()
        second = news.find_ai_news(query="Claude")
        self.assertEqual(first["window"], "24h")
        self.assertEqual(second["window"], "7d")
        self.assertEqual(first["items"][2]["position"], 3)
        self.assertEqual(first["items"][2]["time_beijing"], "2026-12-06 08:30")
        self.assertNotIn("summary", first["items"][2])

        result = news.read_ai_news(first["result_set_id"], 3)
        self.assertEqual(result["detail"]["title"], "示例新闻 3")
        self.assertEqual(result["detail"]["summary"], "这是一条编号为 3 的摘要。")
        self.assertEqual(result["detail"]["original_url"], "https://example.org/news/3")
        self.assertEqual(result["detail"]["recommendation_reason"], "官方发布。")
        self.assertEqual(news.read_ai_news(first["result_set_id"], 5)["status"], "invalid_position")
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.args[1], {
            "window": "7d", "mode": "all", "lang": "zh", "q": "Claude", "limit": 5,
        })

    @patch.object(news, "_get_json", return_value={"items": [example_item(1)]})
    def test_expired_snapshot_does_not_guess(self, request):
        with patch.object(news, "monotonic", return_value=100):
            result = news.find_ai_news()
        with patch.object(news, "monotonic", return_value=100 + news.LIST_TTL):
            self.assertEqual(news.read_ai_news(result["result_set_id"], 1)["status"], "expired")
        self.assertEqual(request.call_count, 1)

    @patch.object(news, "_get_json")
    def test_hot_rank_and_story(self, request):
        story_id = "b62bb456-3f23-4f13-9a41-5a2e193b165c"
        request.side_effect = [
            {"items": [dict(example_item(1), rank=1, storyPublicId=story_id)]},
            {"story": {"publicId": story_id, "digest": "事件进展", "sourceCount": 3}},
        ]
        rows = news.find_ai_news(kind="hot")
        self.assertEqual(rows["items"][0]["hot_rank"], 1)
        self.assertEqual(rows["items"][0]["aihot_url"], f"{news.ORIGIN}/story/{story_id}")
        result = news.read_ai_news(rows["result_set_id"], 1)
        self.assertEqual(result["detail"]["story_digest"], "事件进展")
        self.assertEqual(request.call_args.args[0], f"/api/v1/stories/{story_id}")

    @patch.object(news, "_get_json")
    def test_empty_and_invalid_feeds_differ(self, request):
        request.side_effect = [{"items": []}, {"items": "bad"}]
        self.assertEqual(news.find_ai_news(query="Claude")["status"], "no_results")
        self.assertEqual(news.find_ai_news()["status"], "unavailable")

    @patch.object(news.httpx, "stream")
    def test_compression_and_rate_limit(self, stream):
        stream.return_value.__enter__.return_value = httpx.Response(429)
        response = news.find_ai_news()
        self.assertEqual(response["status"], "unavailable")
        self.assertIn("请求过多", response["message"])
        self.assertEqual(stream.call_args.args, ("GET", f"{news.ORIGIN}/api/v1/items"))
        self.assertEqual(stream.call_args.kwargs["headers"]["Accept-Encoding"], "gzip")
        self.assertFalse(stream.call_args.kwargs["follow_redirects"])
