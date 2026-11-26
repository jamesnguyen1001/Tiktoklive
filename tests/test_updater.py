import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from core.updater import (
    apply_zip_update,
    build_github_urls,
    build_portable_package,
    is_newer_version,
    normalize_github_repo,
    read_local_version,
)


class TestUpdaterAndPackager(unittest.TestCase):
    def test_version_comparison_and_repo_normalization(self):
        self.assertTrue(is_newer_version("2.3.1", "2.3.0"))
        self.assertTrue(is_newer_version("2.10.0", "2.3.9"))
        self.assertTrue(is_newer_version("v3.0.0", "2.9.9"))
        self.assertFalse(is_newer_version("2.3.0", "2.3.0"))
        self.assertFalse(is_newer_version("2.2.9", "2.3.0"))

        self.assertEqual(normalize_github_repo("https://github.com/myuser/tiktok_live.git"), "myuser/tiktok_live")
        self.assertEqual(normalize_github_repo("myuser/tiktok_live/"), "myuser/tiktok_live")
        self.assertEqual(normalize_github_repo(""), "")

        urls = build_github_urls("myuser/tiktok_live", "main")
        self.assertEqual(
            urls["manifest_url"],
            "https://raw.githubusercontent.com/myuser/tiktok_live/main/version.json",
        )
        self.assertEqual(
            urls["zip_url"],
            "https://github.com/myuser/tiktok_live/archive/refs/heads/main.zip",
        )

    def test_apply_zip_update_replaces_files_backs_up_and_blocks_zip_slip(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "app"
            (app_dir / "core").mkdir(parents=True)
            (app_dir / "hook").mkdir(parents=True)
            (app_dir / "tiktok_auto_restart.py").write_text("# old gui", encoding="utf-8")
            (app_dir / "core" / "manager_core.py").write_text("# old core", encoding="utf-8")
            (app_dir / "hook" / "auto_restart_hook.js").write_text("// old hook", encoding="utf-8")
            (app_dir / "version.json").write_text('{"version":"2.3.0","github_repo":"u/r","branch":"main"}', encoding="utf-8")

            # Build GitHub-style archive with top-level folder "r-main/" + an evil zip-slip entry
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("r-main/tiktok_auto_restart.py", "# new gui v2.4.0")
                zf.writestr("r-main/core/manager_core.py", "# new core v2.4.0")
                zf.writestr("r-main/hook/auto_restart_hook.js", "// new hook v2.4.0")
                zf.writestr("r-main/version.json", '{"version":"2.4.0","github_repo":"u/r","branch":"main","changelog":"Update test"}')
                zf.writestr("r-main/../../evil.txt", "should never be extracted")

            res = apply_zip_update(buf.getvalue(), app_dir)
            self.assertTrue(res["success"], res)
            self.assertEqual(res["new_version"], "2.4.0")
            self.assertTrue(res["hook_changed"])
            self.assertEqual((app_dir / "tiktok_auto_restart.py").read_text(encoding="utf-8"), "# new gui v2.4.0")
            self.assertEqual((app_dir / ".backup_prev" / "tiktok_auto_restart.py").read_text(encoding="utf-8"), "# old gui")
            self.assertFalse((Path(tmp) / "evil.txt").exists())

    def test_build_portable_package_includes_runtime_and_excludes_junk(self):
        project_root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "dist"
            res = build_portable_package(project_root, out_dir)
            self.assertTrue(res["success"], res)
            zip_path = Path(res["zip_path"])
            self.assertTrue(zip_path.exists())

            with zipfile.ZipFile(zip_path, "r") as zf:
                names = zf.namelist()
            self.assertTrue(any(n.endswith("Chay_Tool_Auto_Restart.bat") for n in names))
            self.assertTrue(any(n.endswith("tiktok_auto_restart.py") for n in names))
            self.assertTrue(any(n.endswith("hook/auto_restart_hook.js") for n in names))
            self.assertTrue(any(n.endswith("version.json") for n in names))
            self.assertTrue(any(n.endswith("core/updater.py") for n in names))
            # Must exclude tests, docs, __pycache__, .git
            self.assertFalse(any("__pycache__" in n or "/tests/" in n or "/docs/" in n for n in names))

    def test_read_local_version_on_project_root(self):
        project_root = Path(__file__).resolve().parent.parent
        info = read_local_version(project_root)
        self.assertEqual(info["version"], "2.3.0")

    def test_smart_launcher_auto_installs_python_and_checks_tkinter(self):
        project_root = Path(__file__).resolve().parent.parent
        bat = (project_root / "Chay_Tool_Auto_Restart.bat").read_text(encoding="utf-8")
        self.assertIn("import tkinter", bat)
        self.assertIn("python.org/ftp/python/3.12", bat)
        self.assertIn("Include_tcltk=1", bat)
        self.assertIn("winget", bat.lower())
        self.assertIn("tiktok_auto_restart.py", bat)

    def test_packager_bat_invokes_updater_package_cli(self):
        project_root = Path(__file__).resolve().parent.parent
        pkg_bat = project_root / "Dong_Goi_Gui_Ban.bat"
        self.assertTrue(pkg_bat.exists(), "Missing Dong_Goi_Gui_Ban.bat")
        content = pkg_bat.read_text(encoding="utf-8")
        self.assertIn("core.updater", content)
        self.assertIn("--package", content)

    def test_gui_integrates_auto_updater_button_and_handlers(self):
        project_root = Path(__file__).resolve().parent.parent
        gui_src = (project_root / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("from core.updater import", gui_src)
        self.assertIn("self.btn_update", gui_src)
        self.assertIn("def _on_check_update_click", gui_src)
        self.assertIn("def _restart_self_after_update", gui_src)


if __name__ == "__main__":
    unittest.main()
