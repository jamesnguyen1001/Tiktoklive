import json
import tempfile
import unittest
from pathlib import Path
from core.manager_core import (
    atomic_write_json,
    safe_read_json,
    append_event_log,
    default_config,
    discover_tiktok_studio_paths,
    check_hook_status,
    install_hook_to_preload,
    uninstall_hook_from_preload,
    restart_tiktok_studio,
)


class TestManagerCore(unittest.TestCase):
    def test_atomic_json_and_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"
            cfg = default_config()
            atomic_write_json(p, cfg)
            loaded = safe_read_json(p)
            self.assertEqual(loaded["cooldown_min_sec"], 30)
            self.assertEqual(loaded["max_restarts_per_hour"], 5)

            ev = append_event_log(Path(tmp), "RESTART", "Test restart", {"count": 1})
            self.assertEqual(ev["type"], "RESTART")
            lines = (Path(tmp) / "events.jsonl").read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)

    def test_discover_and_hook_install_uninstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "TikTok LIVE Studio"
            ver_dir = root / "1.40.2" / "resources" / "app" / "electron" / "preload"
            ver_dir.mkdir(parents=True)
            (root / "launcher_config.json").write_text('{"cur_path":"1.40.2"}', encoding="utf-8")
            preload = ver_dir / "servicePreload.js"
            original_code = '"use strict";console.log("original preload");'
            preload.write_text(original_code, encoding="utf-8")
            hook_js = Path(tmp) / "auto_restart_hook.js"
            hook_js.write_text("// hook payload", encoding="utf-8")

            info = discover_tiktok_studio_paths(extra_search_roots=[root])
            self.assertIn(preload, info["preload_files"])
            self.assertFalse(check_hook_status(preload))

            res = install_hook_to_preload(preload, hook_js)
            self.assertTrue(res["success"])
            self.assertTrue(check_hook_status(preload))
            self.assertTrue((ver_dir / "servicePreload.js.bak").exists())

            # Idempotent re-install should not overwrite .bak with hooked code
            res2 = install_hook_to_preload(preload, hook_js)
            self.assertTrue(res2["success"])
            self.assertEqual((ver_dir / "servicePreload.js.bak").read_text(encoding="utf-8"), original_code)

            unres = uninstall_hook_from_preload(preload)
            self.assertTrue(unres["success"])
            self.assertFalse(check_hook_status(preload))
            self.assertEqual(preload.read_text(encoding="utf-8"), original_code)

    def test_install_hook_skips_unused_ipc_copy_and_syncs_sibling_js_files(self):
        """Fix #9 & #10: install_hook_to_preload must NOT write unused copy into ipc_dir,
        and MUST copy/check/clean sibling hook_core.js and main_world.js next to servicePreload.js."""
        from core.manager_core import is_hook_up_to_date

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ver_dir = root / "1.43.2" / "resources" / "app" / "electron" / "preload"
            ver_dir.mkdir(parents=True)
            preload = ver_dir / "servicePreload.js"
            preload.write_text('"use strict";', encoding="utf-8")

            hook_dir = root / "hook"
            hook_dir.mkdir()
            hook_js = hook_dir / "auto_restart_hook.js"
            core_js = hook_dir / "hook_core.js"
            mw_js = hook_dir / "main_world.js"
            hook_js.write_text("// preload v1", encoding="utf-8")
            core_js.write_text("// core v1", encoding="utf-8")
            mw_js.write_text("// main world v1", encoding="utf-8")

            ipc_dir = root / "ipc"
            ipc_dir.mkdir()

            res = install_hook_to_preload(preload, hook_js, ipc_dir=ipc_dir)
            self.assertTrue(res["success"])
            # #9: Must NOT leave an unused duplicate copy in ipc_dir
            self.assertFalse((ipc_dir / "auto_restart_hook.js").exists())
            # #10: Sibling JS files copied next to servicePreload.js
            self.assertTrue((ver_dir / "auto_restart_hook.js").exists())
            self.assertTrue((ver_dir / "hook_core.js").exists())
            self.assertTrue((ver_dir / "main_world.js").exists())
            self.assertTrue(is_hook_up_to_date(preload, hook_js))

            # Updating main_world.js marks hook as out of date until re-installed
            mw_js.write_text("// main world v2", encoding="utf-8")
            self.assertFalse(is_hook_up_to_date(preload, hook_js))
            res2 = install_hook_to_preload(preload, hook_js, ipc_dir=ipc_dir)
            self.assertTrue(res2["success"])
            self.assertTrue(is_hook_up_to_date(preload, hook_js))

            # Uninstall cleans up all installed hook JS files
            unres = uninstall_hook_from_preload(preload)
            self.assertTrue(unres["success"])
            self.assertFalse((ver_dir / "auto_restart_hook.js").exists())
            self.assertFalse((ver_dir / "hook_core.js").exists())
            self.assertFalse((ver_dir / "main_world.js").exists())

    def test_restart_tiktok_studio_returns_dict_with_needs_admin_support(self):
        # Verify restart_tiktok_studio handles non-existent path gracefully and returns structured dict
        res = restart_tiktok_studio(Path("C:/non_existent_path/TikTok LIVE Studio.exe"), dry_run=True)
        self.assertIsInstance(res, dict)
        self.assertIn("success", res)
        self.assertIn("needs_admin", res)

    def test_p1_events_signature_changes_beyond_limit(self):
        from core.manager_core import compute_events_signature, read_recent_events

        with tempfile.TemporaryDirectory() as tmp:
            ipc_dir = Path(tmp)
            for i in range(122):
                append_event_log(ipc_dir, "INFO", f"Event #{i}")
            batch1 = read_recent_events(ipc_dir, limit=120)
            sig1 = compute_events_signature(batch1)

            append_event_log(ipc_dir, "INFO", "Event #122")
            batch2 = read_recent_events(ipc_dir, limit=120)
            sig2 = compute_events_signature(batch2)

            self.assertEqual(len(batch1), 120)
            self.assertEqual(len(batch2), 120)
            self.assertNotEqual(sig1, sig2)

    def test_default_config_and_gui_have_disable_allow_gifts_option(self):
        cfg = default_config()
        self.assertIn("disable_allow_gifts_before_live", cfg)
        self.assertTrue(cfg["disable_allow_gifts_before_live"])
        self.assertIn("enable_auto_post_before_live", cfg)
        self.assertTrue(cfg["enable_auto_post_before_live"])
        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("disable_allow_gifts_before_live", gui_src)
        self.assertIn("Allow Gifts", gui_src)
        self.assertIn("enable_auto_post_before_live", gui_src)
        self.assertIn("Auto-post", gui_src)

    def test_default_config_and_gui_have_scheduled_safe_restart_option(self):
        cfg = default_config()
        self.assertIn("scheduled_restart_enabled", cfg)
        self.assertEqual(cfg["scheduled_restart_min_min"], 30)
        self.assertEqual(cfg["scheduled_restart_max_min"], 40)
        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("scheduled_restart_enabled", gui_src)
        self.assertIn("var_sched_restart_min", gui_src)
        self.assertIn("var_sched_restart_max", gui_src)
        self.assertIn("lbl_scheduled_restart", gui_src)


if __name__ == "__main__":
    unittest.main()
