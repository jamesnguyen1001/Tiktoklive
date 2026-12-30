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

    def test_profile_isolation_appdata_bridge_no_orig_fallback_and_relaunch_matcher(self):
        import os
        from unittest.mock import patch
        from core.clone_manager import (
            ensure_isolated_appdata_bridge,
            is_leaked_update_relaunch_process,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            studio = root / "Studio" / "1.43.2"
            studio.mkdir(parents=True)
            orig_exe = studio / "TikTok LIVE Studio.exe"
            orig_exe.write_bytes(b"MZ_VERSION_A")

            mgr = CloneManager(
                config_file=root / "profiles_config.json",
                profiles_dir=root / "profiles",
                exe_path=orig_exe,
                install_dir=studio.parent,
                auto_discover=False,
            )
            p2 = mgr.add_profile("STUDIO2")
            marker = p2.user_data_dir / "session_marker.txt"
            marker.write_text("studio2-only", encoding="utf-8")

            # 1. Isolated APPDATA bridge maps appdata_bridge/TikTok LIVE Studio -> user_data
            bridge = ensure_isolated_appdata_bridge(p2.profile_dir, p2.user_data_dir)
            self.assertIsNotNone(bridge)
            linked_marker = bridge / "TikTok LIVE Studio" / "session_marker.txt"
            self.assertTrue(linked_marker.exists())
            self.assertEqual(linked_marker.read_text(encoding="utf-8"), "studio2-only")

            # 2. _prepare_launch_exe NEVER falls back to original TikTok LIVE Studio.exe on OSError
            with patch("core.clone_manager.shutil.copy2", side_effect=OSError("file locked")):
                exe_res, needs_admin = mgr._prepare_launch_exe(p2)
                self.assertIsNone(exe_res, "Must NEVER fall back to original Studio exe on copy failure")
                self.assertFalse(needs_admin)

            # 3. _prepare_launch_exe updates cloned exe when mtime changes even with same byte size
            cloned_exe, needs_admin2 = mgr._prepare_launch_exe(p2)
            self.assertEqual(cloned_exe, studio / p2.cloned_exe_name)
            self.assertFalse(needs_admin2)
            orig_exe.write_bytes(b"MZ_VERSION_B")  # Same 12-byte size!
            st = orig_exe.stat()
            os.utime(orig_exe, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            cloned_exe2, _ = mgr._prepare_launch_exe(p2)
            self.assertEqual(cloned_exe2.read_bytes(), b"MZ_VERSION_B")

            # 4. Leaked update-relaunch matcher targets ONLY original exe with --update_relaunch/--update_launch and no --user-data-dir
            self.assertTrue(
                is_leaked_update_relaunch_process(
                    "tiktok live studio.exe",
                    '"c:\\program files\\tiktok live studio\\1.43.2\\tiktok live studio.exe" --update_relaunch --update_launch',
                )
            )
            self.assertFalse(
                is_leaked_update_relaunch_process(
                    "tiktok live studio.exe",
                    '"c:\\program files\\tiktok live studio\\1.43.2\\tiktok live studio.exe"',
                )
            )
            self.assertFalse(
                is_leaked_update_relaunch_process(
                    "tiktok live studio tiktok_profile_1.exe",
                    '"...\\tiktok live studio tiktok_profile_1.exe" --user-data-dir=c:\\profiles\\tiktok_profile_1\\user_data --update_relaunch',
                )
            )

            # 5. Deleting profile removes junction cleanly without error
            p2_dir = p2.profile_dir
            ok_del, _ = mgr.delete_profile(p2.id, remove_data=True)
            self.assertTrue(ok_del)
            self.assertFalse(p2_dir.exists())


if __name__ == "__main__":
    unittest.main()
