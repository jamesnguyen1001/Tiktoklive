import random
import tempfile
import unittest
from pathlib import Path

from core.manager_core import default_config
from core.title_rotation import get_title_summary, parse_title_lines, pick_next_title


class TestTitleRotation(unittest.TestCase):
    def test_default_config_has_title_rotation_keys(self):
        cfg = default_config()
        self.assertIn("title_rotation_enabled", cfg)
        self.assertIn("live_title_pool", cfg)
        self.assertIsInstance(cfg["live_title_pool"], list)

    def test_parse_title_lines_dedup_trim_and_limit(self):
        raw = "  Lets Go Unblock <3 \n\nChill Vibes Live\nlets go unblock <3\n  " + ("A" * 80) + "\n"
        parsed = parse_title_lines(raw, max_len=60)
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[0], "Lets Go Unblock <3")
        self.assertEqual(parsed[1], "Chill Vibes Live")
        self.assertLessEqual(len(parsed[2]), 60)

    def test_pick_next_title_shuffle_bag_no_repeat_and_cycle_reset(self):
        titles = ["Title A", "Title B", "Title C"]
        rng = random.Random(42)
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "title_state.json"

            # Cycle 1: 3 unique titles in 3 picks
            cycle1 = []
            for i in range(3):
                res = pick_next_title(titles, state_path, rng=rng)
                self.assertTrue(res["success"], res)
                self.assertEqual(res["played_count"], i + 1)
                self.assertEqual(res["total_count"], 3)
                cycle1.append(res["title"])
            self.assertEqual(set(cycle1), set(titles))

            # Cycle 2 first pick: cycle_reset=True and MUST NOT repeat last title of Cycle 1
            res4 = pick_next_title(titles, state_path, rng=rng)
            self.assertTrue(res4["success"])
            self.assertTrue(res4["cycle_reset"])
            self.assertEqual(res4["played_count"], 1)
            self.assertNotEqual(res4["title"], cycle1[-1])

            summary = get_title_summary(titles, state_path)
            self.assertEqual(summary["total_count"], 3)
            self.assertEqual(summary["played_count"], 1)
            self.assertEqual(summary["current_title"], res4["title"])

            # Empty list returns failure cleanly
            empty_res = pick_next_title([], state_path, rng=rng)
            self.assertFalse(empty_res["success"])

    def test_gui_exposes_title_rotation_tab_and_controls(self):
        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("Tiêu Đề LIVE", gui_src)
        self.assertIn("SWITCH_TITLE", gui_src)
        self.assertIn("var_title_rotation_enabled", gui_src)
        self.assertIn("txt_live_titles", gui_src)


if __name__ == "__main__":
    unittest.main()
