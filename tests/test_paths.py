import json
import tempfile
import unittest
from pathlib import Path

from core.paths import (
    app_data_dir,
    default_studio_data_dir,
    force_remove,
    long_path,
    profiles_root_dir,
    resolve_current_studio_exe,
)


class TestPaths(unittest.TestCase):
    def test_app_and_profile_dirs_created(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ad = app_data_dir(base)
            pr = profiles_root_dir(base)
            ds = default_studio_data_dir(base)
            self.assertEqual(ad, base / "TikTokLiveMultiManager")
            self.assertTrue(ad.is_dir())
            self.assertEqual(pr, ad / "profiles")
            self.assertTrue(pr.is_dir())
            self.assertEqual(ds, base / "TikTok LIVE Studio")

    def test_force_remove_deletes_readonly_nested_tree(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "nested" / "sub"
            target.mkdir(parents=True)
            f = target / "locked.txt"
            f.write_text("hello", encoding="utf-8")
            f.chmod(0o444)
            ok = force_remove(Path(td) / "nested")
            self.assertTrue(ok)
            self.assertFalse((Path(td) / "nested").exists())

    def test_resolve_current_studio_exe_follows_launcher_config_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "TikTok LIVE Studio"
            v_old = root / "1.40.2"
            v_new = root / "1.41.2"
            v_old.mkdir(parents=True)
            v_new.mkdir(parents=True)
            exe_new = v_new / "TikTok LIVE Studio.exe"
            exe_new.write_bytes(b"MZ")
            (root / "launcher_config.json").write_text(
                json.dumps({"cur_path": "1.41.2"}), encoding="utf-8"
            )
            exe, ver = resolve_current_studio_exe(root, v_old / "TikTok LIVE Studio.exe")
            self.assertEqual(exe, exe_new)
            self.assertEqual(ver, "1.41.2")
            self.assertTrue(long_path(exe_new).endswith("TikTok LIVE Studio.exe"))


if __name__ == "__main__":
    unittest.main()
