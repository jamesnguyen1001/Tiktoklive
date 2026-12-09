import random
import tempfile
import unittest
from pathlib import Path

from core.manager_core import default_config
from core.video_library import (
    get_library_summary,
    list_video_files,
    pick_next_video,
)


class TestVideoLibrary(unittest.TestCase):
    def test_default_config_has_video_rotation_keys(self):
        cfg = default_config()
        self.assertIn("video_rotation_enabled", cfg)
        self.assertFalse(cfg["video_rotation_enabled"])
        self.assertIn("video_library_dir", cfg)
        self.assertIn("video_source_name", cfg)
        self.assertIn("video_periodic_switch_enabled", cfg)
        self.assertFalse(cfg["video_periodic_switch_enabled"])
        self.assertEqual(cfg.get("video_periodic_interval_min"), 40)

    def test_list_video_files_filters_extensions_and_hidden_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp)
            (lib / "clip1.mp4").write_bytes(b"a")
            (lib / "clip2.MKV").write_bytes(b"b")
            (lib / "clip3.mov").write_bytes(b"c")
            (lib / "readme.txt").write_text("ignore", encoding="utf-8")
            (lib / ".hidden.mp4").write_bytes(b"x")
            (lib / "~temp.mp4").write_bytes(b"y")
            (lib / "subdir").mkdir()
            (lib / "subdir" / "nested.mp4").write_bytes(b"z")

            files = list_video_files(lib)
            names = [p.name for p in files]
            self.assertEqual(names, ["clip1.mp4", "clip2.MKV", "clip3.mov"])

    def test_pick_next_video_shuffle_bag_no_repeat_and_cycle_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "videos"
            lib.mkdir()
            for i in range(1, 4):
                (lib / f"v{i}.mp4").write_bytes(b"data")
            state_path = Path(tmp) / "video_state.json"
            rng = random.Random(42)

            # First full cycle: 3 distinct videos without repeating
            cycle1 = []
            for idx in range(3):
                res = pick_next_video(lib, state_path, rng=rng)
                self.assertTrue(res["success"])
                self.assertEqual(res["total_count"], 3)
                self.assertEqual(res["played_count"], idx + 1)
                cycle1.append(res["video_name"])
            self.assertEqual(len(set(cycle1)), 3)

            # 4th pick starts cycle 2 and MUST NOT immediately repeat the last video of cycle 1
            res4 = pick_next_video(lib, state_path, rng=rng)
            self.assertTrue(res4["success"])
            self.assertTrue(res4["cycle_reset"])
            self.assertEqual(res4["played_count"], 1)
            self.assertNotEqual(res4["video_name"], cycle1[-1])

    def test_pick_next_video_handles_empty_single_and_dir_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty_dir = Path(tmp) / "empty"
            empty_dir.mkdir()
            state_path = Path(tmp) / "video_state.json"

            empty_res = pick_next_video(empty_dir, state_path)
            self.assertFalse(empty_res["success"])

            single_dir = Path(tmp) / "single"
            single_dir.mkdir()
            (single_dir / "only.mp4").write_bytes(b"1")
            r1 = pick_next_video(single_dir, state_path)
            r2 = pick_next_video(single_dir, state_path)
            self.assertTrue(r1["success"] and r2["success"])
            self.assertEqual(r1["video_name"], "only.mp4")
            self.assertEqual(r2["video_name"], "only.mp4")

            # Summary reflects current folder
            summary = get_library_summary(single_dir, state_path)
            self.assertEqual(summary["total_count"], 1)
            self.assertEqual(summary["played_count"], 1)
            self.assertEqual(summary["current_video_name"], "only.mp4")

            # Changing to a new folder resets played_count cleanly
            other_dir = Path(tmp) / "other"
            other_dir.mkdir()
            (other_dir / "a.mp4").write_bytes(b"a")
            (other_dir / "b.mp4").write_bytes(b"b")
            summary_other = get_library_summary(other_dir, state_path)
            self.assertEqual(summary_other["total_count"], 2)
            self.assertEqual(summary_other["played_count"], 0)

    def test_gui_exposes_video_library_controls_and_switch_command(self):
        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("video_rotation_enabled", gui_src)
        self.assertIn("video_library_dir", gui_src)
        self.assertIn("SWITCH_VIDEO", gui_src)
        self.assertIn("Đổi Video Ngay", gui_src)
        self.assertIn("video_periodic_switch_enabled", gui_src)
        self.assertIn("video_periodic_interval_min", gui_src)
        self.assertIn("video_switch_on_end_enabled", gui_src)

    def test_default_config_has_video_switch_on_end_enabled(self):
        cfg = default_config()
        self.assertIn("video_switch_on_end_enabled", cfg)
        self.assertIs(cfg["video_switch_on_end_enabled"], True)


if __name__ == "__main__":
    unittest.main()
