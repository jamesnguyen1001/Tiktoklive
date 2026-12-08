import unittest

from core.channel_info import (
    ChannelStatsCache,
    channel_url,
    clean_unique_id,
    parse_channel_stats_from_html,
)
from core.window_manager import WinInfo


class TestWindowAndChannel(unittest.TestCase):
    def test_clean_unique_id_and_url(self):
        self.assertEqual(clean_unique_id("  @shop_live_1 "), "shop_live_1")
        self.assertEqual(channel_url("@shop_live_1"), "https://www.tiktok.com/@shop_live_1")
        self.assertEqual(channel_url(""), "")

    def test_parse_channel_stats_from_html(self):
        html = (
            '<html><script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">'
            '{"__DEFAULT_SCOPE__":{"webapp.user-detail":{"userInfo":{'
            '"user":{"uniqueId":"demo_live","nickname":"Demo Shop"},'
            '"stats":{"followerCount":12345,"heartCount":98765}}}}}'
            "</script></html>"
        )
        stats = parse_channel_stats_from_html(html)
        self.assertEqual(stats["unique_id"], "demo_live")
        self.assertEqual(stats["nickname"], "Demo Shop")
        self.assertEqual(stats["follower_count"], 12345)
        self.assertEqual(stats["heart_count"], 98765)

    def test_win_info_dimensions_and_cache_empty(self):
        w = WinInfo(
            hwnd=1,
            pid=2,
            exe="tiktok live studio.exe",
            title="T",
            left=10,
            top=20,
            right=810,
            bottom=620,
        )
        self.assertEqual((w.width, w.height), (800, 600))
        cache = ChannelStatsCache(ttl_seconds=90.0)
        self.assertIsNone(cache.get_cached("unknown_user"))


if __name__ == "__main__":
    unittest.main()
