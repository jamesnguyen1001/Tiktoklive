import json
import tempfile
import unittest
from pathlib import Path

from core.clone_manager import CloneManager


class TestCloneManager(unittest.TestCase):
    def test_crud_and_port_allocation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mgr = CloneManager(
                config_file=root / "profiles_config.json",
                profiles_dir=root / "profiles",
                exe_path="",
                install_dir="",
                auto_discover=False,
            )
            self.assertEqual(len(mgr.profiles), 1)
            p2 = mgr.add_profile("Shop 2", proxy="1.2.3.4:8080", notes="ca toi")
            self.assertEqual(p2.id, 2)
            self.assertNotEqual(p2.port, mgr.profiles[0].port)
            mgr.update_profile(2, name="Shop 2 VIP", proxy="socks5://1.2.3.4:1080")
            self.assertEqual(mgr.get_profile(2).name, "Shop 2 VIP")

            # Reload from disk
            mgr2 = CloneManager(
                config_file=root / "profiles_config.json",
                profiles_dir=root / "profiles",
                auto_discover=False,
            )
            self.assertEqual(len(mgr2.profiles), 2)
            self.assertEqual(mgr2.get_profile(2).name, "Shop 2 VIP")

    def test_refresh_studio_exe_updates_stale_version_path(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            studio = root / "Studio"
            (studio / "1.41.2").mkdir(parents=True)
            exe_new = studio / "1.41.2" / "TikTok LIVE Studio.exe"
            exe_new.write_bytes(b"MZ")
            (studio / "launcher_config.json").write_text(
                json.dumps({"cur_path": "1.41.2"}), encoding="utf-8"
            )
            cfg = root / "profiles_config.json"
            cfg.write_text(
                json.dumps(
                    {
                        "exe_path": str(studio / "1.40.2" / "TikTok LIVE Studio.exe"),
                        "install_dir": str(studio),
                        "profiles": [{"id": 1, "name": "P1", "proxy": "", "port": 9334}],
                    }
                ),
                encoding="utf-8",
            )
            mgr = CloneManager(
                config_file=cfg,
                profiles_dir=root / "profiles",
                auto_discover=False,
            )
            resolved = mgr.refresh_studio_exe()
            self.assertEqual(resolved, exe_new)
            self.assertEqual(Path(mgr.exe_path), exe_new)


if __name__ == "__main__":
    unittest.main()
