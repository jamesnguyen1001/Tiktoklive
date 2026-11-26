import unittest
from pathlib import Path

from core.chat_config import (
    parse_comment_lines,
    parse_greeting_list,
    sanitize_chat_intervals,
)
from core.manager_core import default_config


class TestChatConfig(unittest.TestCase):
    def test_default_config_has_auto_chat_keys(self):
        cfg = default_config()
        self.assertFalse(cfg["auto_chat_enabled"])
        self.assertTrue(cfg["auto_chat_greeting_enabled"])
        self.assertEqual(cfg["auto_chat_greetings"], ["Hi", "Hello"])
        self.assertEqual(cfg["auto_chat_interval_min_sec"], 120)
        self.assertEqual(cfg["auto_chat_interval_max_sec"], 360)
        self.assertEqual(cfg["auto_chat_messages"], [])
        self.assertTrue(cfg["auto_chat_human_typing"])

    def test_parse_greeting_list_and_fallback(self):
        self.assertEqual(parse_greeting_list("Hi, Hello ,  Chào cả nhà! , Hi"), ["Hi", "Hello", "Chào cả nhà!"])
        self.assertEqual(parse_greeting_list("   ,  \n "), ["Hi", "Hello"])

    def test_parse_comment_lines_dedup_and_trim(self):
        raw = "\n  Thả tim giúp mình nha  \n\nFollow kênh nhé!\nThả tim giúp mình nha\n  Chúc mọi người xem vui vẻ  \n"
        self.assertEqual(
            parse_comment_lines(raw),
            ["Thả tim giúp mình nha", "Follow kênh nhé!", "Chúc mọi người xem vui vẻ"],
        )

    def test_sanitize_chat_intervals_enforces_safety_floor_and_order(self):
        # Standard 2 to 6 minutes -> 120s to 360s
        self.assertEqual(sanitize_chat_intervals("2", "6"), (120, 360))
        # Too small (0.1 min = 6s) clamped to 30s safety floor
        self.assertEqual(sanitize_chat_intervals("0.1", "0.2"), (30, 30))
        # Swapped min > max -> max bumped to min
        self.assertEqual(sanitize_chat_intervals("5", "2"), (300, 300))
        # Invalid strings fallback to 120..360
        self.assertEqual(sanitize_chat_intervals("abc", "xyz"), (120, 360))

    def test_gui_exposes_2tab_notebook_and_auto_chat_controls(self):
        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("ttk.Notebook", gui_src)
        self.assertIn("auto_chat_enabled", gui_src)
        self.assertIn("auto_chat_messages", gui_src)
        self.assertIn("SEND_TEST_CHAT", gui_src)
        self.assertIn("Gửi Test Chat Ngay", gui_src)


if __name__ == "__main__":
    unittest.main()
