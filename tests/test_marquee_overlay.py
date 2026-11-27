import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from core.manager_core import default_config
from core.marquee_overlay import (
    MarqueeOverlayServer,
    build_marquee_items,
    filter_comments_for_marquee,
    is_positive_comment,
    is_toxic_comment,
)


class TestMarqueeOverlay(unittest.TestCase):
    def test_default_config_has_marquee_keys(self):
        cfg = default_config()
        self.assertIn("marquee_enabled", cfg)
        self.assertIn("marquee_port", cfg)
        self.assertIn("marquee_filter_mode", cfg)
        self.assertIn("marquee_template", cfg)
        self.assertIn("marquee_interleave_positive", cfg)
        self.assertIn("Welcome {user}", cfg["marquee_template"])

    def test_toxic_and_positive_comment_classifiers(self):
        # Toxic / profanity / spam / fake-live accusations must be blocked
        self.assertTrue(is_toxic_comment("this is fake live recorded loop"))
        self.assertTrue(is_toxic_comment("bot scam report this channel"))
        self.assertTrue(is_toxic_comment("wtf shut up stupid trash"))
        self.assertTrue(is_toxic_comment("visit http://spam.example.com now"))
        self.assertTrue(is_toxic_comment("ngu vcl dm"))
        self.assertFalse(is_toxic_comment("Awesome video! Love it ❤️"))
        self.assertFalse(is_toxic_comment("Hello from USA"))

        # Explicit positive comments
        self.assertTrue(is_positive_comment("Awesome video! Love it"))
        self.assertTrue(is_positive_comment("Nice stream 🔥🔥"))
        self.assertTrue(is_positive_comment("Haha so cool, great job!"))
        self.assertTrue(is_positive_comment("❤️❤️❤️"))
        self.assertFalse(is_positive_comment("what is this"))
        # Toxic message even with a positive word must NOT be considered positive
        self.assertFalse(is_positive_comment("love this fake bot scam"))

    def test_filter_modes_exclude_anchor_and_interleave_positive_quotes(self):
        raw_comments = [
            {"id": "1", "user_id": "anchor_1", "nickname": "HostChannel", "content": "Hello everyone!"},
            {"id": "2", "user_id": "u2", "nickname": "Troll99", "content": "fake recorded loop report!"},
            {"id": "3", "user_id": "u3", "nickname": "Alex", "content": "where are you from"},
            {"id": "4", "user_id": "u4", "nickname": "Maya", "content": "Awesome stream! Love it 🔥"},
            {"id": "5", "user_id": "u5", "nickname": "Liam", "content": "So cool and funny haha ❤️"},
        ]

        # Mode 1: block_toxic keeps Alex, Maya, Liam (excludes HostChannel & Troll99)
        res_block = filter_comments_for_marquee(
            raw_comments,
            filter_mode="block_toxic",
            anchor_user_ids={"anchor_1"},
        )
        names_block = [c["nickname"] for c in res_block["safe_comments"]]
        self.assertEqual(names_block, ["Alex", "Maya", "Liam"])
        pos_names = [c["nickname"] for c in res_block["positive_comments"]]
        self.assertEqual(pos_names, ["Maya", "Liam"])

        # Mode 2: strict_positive keeps ONLY Maya & Liam
        res_strict = filter_comments_for_marquee(
            raw_comments,
            filter_mode="strict_positive",
            anchor_user_ids={"anchor_1"},
        )
        self.assertEqual([c["nickname"] for c in res_strict["safe_comments"]], ["Maya", "Liam"])

        # Interleaving builds BOTH Welcome items and highlighted positive quote items
        items = build_marquee_items(
            raw_comments,
            config={
                "marquee_filter_mode": "block_toxic",
                "marquee_template": "✨ Welcome {user} for commenting!",
                "marquee_interleave_positive": True,
            },
            anchor_user_ids={"anchor_1"},
        )
        kinds = [it["kind"] for it in items]
        self.assertIn("welcome", kinds)
        self.assertIn("positive_quote", kinds)
        texts = " | ".join(it["text"] for it in items)
        self.assertIn("Welcome @Alex for commenting!", texts)
        self.assertIn("@Maya", texts)
        self.assertIn("Awesome stream! Love it", texts)
        self.assertNotIn("Troll99", texts)
        self.assertNotIn("HostChannel", texts)

    def test_marquee_http_server_serves_transparent_html_and_live_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            ipc_dir = Path(tmp)
            (ipc_dir / "live_comments.json").write_text(
                json.dumps(
                    {
                        "anchor_user_id": "host_0",
                        "comments": [
                            {"id": "10", "user_id": "u10", "nickname": "Emma", "content": "Love this video! ❤️"},
                            {"id": "11", "user_id": "u11", "nickname": "BadGuy", "content": "fake bot report"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            cfg = default_config()
            cfg["marquee_enabled"] = True

            srv = MarqueeOverlayServer(ipc_dir=ipc_dir, config_getter=lambda: cfg, port=0)
            srv.start()
            try:
                html = urllib.request.urlopen(srv.marquee_url, timeout=5).read().decode("utf-8")
                self.assertIn("background: transparent", html)
                self.assertIn("/api/marquee", html)

                api_raw = urllib.request.urlopen(srv.api_url, timeout=5).read().decode("utf-8")
                payload = json.loads(api_raw)
                self.assertTrue(payload["enabled"])
                joined = " ".join(it["text"] for it in payload["items"])
                self.assertIn("@Emma", joined)
                self.assertNotIn("BadGuy", joined)
            finally:
                srv.stop()

    def test_gui_exposes_marquee_tab_and_controls(self):
        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("MarqueeOverlayServer", gui_src)
        self.assertIn("Chữ Chạy LIVE", gui_src)
        self.assertIn("ADD_MARQUEE_SOURCE", gui_src)

    def test_marquee_html_uses_non_destructive_conveyor_queue_never_wipes_mid_scroll(self):
        from core.marquee_overlay import MARQUEE_HTML

        # Must NEVER rebuild/wipe trackEl.innerHTML when new comments arrive mid-scroll!
        self.assertNotIn("trackEl.innerHTML = ''", MARQUEE_HTML)
        self.assertIn("pendingNewQueue", MARQUEE_HTML)
        self.assertIn("removeChild", MARQUEE_HTML)
        self.assertIn("ensureTrackFilled", MARQUEE_HTML)

        # Default reading speed must be comfortable (<= 75 px/s)
        cfg = default_config()
        self.assertLessEqual(cfg["marquee_speed_px"], 75)


if __name__ == "__main__":
    unittest.main()
