import tempfile
import unittest
from pathlib import Path

from core.image_library import (
    get_image_library_summary,
    list_image_files,
    pick_next_image,
)
from core.manager_core import default_config


class TestImageLibrary(unittest.TestCase):
    def test_default_config_has_hidden_image_keys(self):
        cfg = default_config()
        self.assertIn("hidden_image_enabled", cfg)
        self.assertIn("hidden_image_library_dir", cfg)
        self.assertIn("hidden_image_source_name", cfg)
        self.assertIs(cfg["hidden_image_enabled"], False)
        self.assertEqual(cfg["hidden_image_library_dir"], "")

    def test_list_image_files_filters_extensions_and_hidden_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.png").write_bytes(b"png")
            (root / "B.JPG").write_bytes(b"jpg")
            (root / "c.webp").write_bytes(b"webp")
            (root / ".hidden.png").write_bytes(b"x")
            (root / "~temp.jpg").write_bytes(b"x")
            (root / "video.mp4").write_bytes(b"mp4")
            (root / "notes.txt").write_text("hi", encoding="utf-8")

            files = list_image_files(str(root))
            names = [Path(f).name for f in files]
            self.assertEqual(names, ["a.png", "B.JPG", "c.webp"])

    def test_pick_next_image_shuffle_bag_and_cross_profile_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_dir = Path(tmp) / "imgs"
            img_dir.mkdir()
            for nm in ("img1.png", "img2.jpg", "img3.webp"):
                (img_dir / nm).write_bytes(b"data")

            state_p0 = Path(tmp) / "p0_image_state.json"
            state_p1 = Path(tmp) / "p1_image_state.json"
            shared = Path(tmp) / "shared_image_claims.json"

            # Profile 0 picks 3 unique images in 1 cycle
            seen = []
            for idx in range(3):
                r = pick_next_image(str(img_dir), state_p0, profile_key="p_0", shared_claims_path=shared)
                self.assertTrue(r["success"])
                self.assertEqual(r["total_count"], 3)
                self.assertEqual(r["used_count"], idx + 1)
                self.assertFalse(r["cycle_reset"])
                seen.append(r["image_name"])
            self.assertEqual(len(set(seen)), 3)

            # 4th pick resets cycle and does not repeat the 3rd image immediately
            r4 = pick_next_image(str(img_dir), state_p0, profile_key="p_0", shared_claims_path=shared)
            self.assertTrue(r4["success"])
            self.assertTrue(r4["cycle_reset"])
            self.assertNotEqual(r4["image_name"], seen[-1])

            # Profile 1 avoids Profile 0's currently claimed image
            rp1 = pick_next_image(str(img_dir), state_p1, profile_key="p_1", shared_claims_path=shared)
            self.assertTrue(rp1["success"])
            self.assertNotEqual(rp1["image_name"], r4["image_name"])

            summary = get_image_library_summary(str(img_dir), state_p0)
            self.assertTrue(summary["valid_dir"])
            self.assertEqual(summary["total_count"], 3)
            self.assertEqual(summary["current_image_name"], r4["image_name"])

    def test_gui_exposes_hidden_image_controls_and_command(self):
        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("hidden_image_enabled", gui_src)
        self.assertIn("hidden_image_library_dir", gui_src)
        self.assertIn("APPLY_HIDDEN_IMAGE", gui_src)
        self.assertIn("_choose_hidden_image_dir", gui_src)
        self.assertIn("_on_apply_hidden_image_now_click", gui_src)
        self.assertIn("image_flash_on_viewers_enabled", gui_src)
        self.assertIn("image_flash_viewer_threshold", gui_src)
        self.assertIn("image_flash_duration_sec", gui_src)
        self.assertIn("image_flash_cooldown_min", gui_src)
        self.assertIn("TEST_IMAGE_FLASH", gui_src)

    def test_default_config_has_image_flash_on_viewers_keys(self):
        cfg = default_config()
        self.assertIn("image_flash_on_viewers_enabled", cfg)
        self.assertIs(cfg["image_flash_on_viewers_enabled"], False)
        self.assertEqual(cfg["image_flash_viewer_threshold"], 50)
        self.assertEqual(cfg["image_flash_duration_sec"], 5)
        self.assertEqual(cfg["image_flash_cooldown_min"], 10)


if __name__ == "__main__":
    unittest.main()
