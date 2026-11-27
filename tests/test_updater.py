import io
import json
import re
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from core.updater import (
    apply_zip_update,
    build_github_urls,
    build_portable_package,
    bump_patch_version,
    is_git_repo_dir,
    is_newer_version,
    normalize_github_repo,
    publish_update_to_github,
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
        self.assertRegex(info["version"], r"^\d+\.\d+\.\d+$")

    def test_bump_patch_version_and_is_git_repo_dir(self):
        self.assertEqual(bump_patch_version("2.3.0"), "2.3.1")
        self.assertEqual(bump_patch_version("2.3.9"), "2.3.10")
        self.assertEqual(bump_patch_version("v2.3"), "2.3.1")
        self.assertEqual(bump_patch_version(""), "1.0.1")

        project_root = Path(__file__).resolve().parent.parent
        self.assertTrue(is_git_repo_dir(project_root))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(is_git_repo_dir(Path(tmp)))

    def test_publish_update_to_github_commits_pushes_to_remote_and_rebuilds_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            remote_bare = tmp_path / "remote.git"
            work = tmp_path / "work"
            work.mkdir()

            subprocess.run(["git", "init", "--bare", str(remote_bare)], check=True, capture_output=True)
            subprocess.run(["git", "init", "-b", "main"], cwd=work, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "TestBot"], cwd=work, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=work, check=True, capture_output=True)
            subprocess.run(["git", "remote", "add", "origin", str(remote_bare)], cwd=work, check=True, capture_output=True)

            (work / "core").mkdir()
            (work / "hook").mkdir()
            (work / "tiktok_auto_restart.py").write_text("# gui v2.3.0", encoding="utf-8")
            (work / "core" / "manager_core.py").write_text("# core", encoding="utf-8")
            (work / "hook" / "auto_restart_hook.js").write_text("// hook", encoding="utf-8")
            (work / "version.json").write_text(
                json.dumps({"version": "2.3.0", "github_repo": "u/r", "branch": "main", "changelog": "init"}),
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=work, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=work, check=True, capture_output=True)
            subprocess.run(["git", "push", "-u", "origin", "main"], cwd=work, check=True, capture_output=True)

            # Simulate user editing a file and clicking Publish Update -> v2.3.1
            (work / "tiktok_auto_restart.py").write_text("# gui v2.3.1 new feature", encoding="utf-8")
            res = publish_update_to_github(work, "2.3.1", "Them tinh nang moi", rebuild_zip=True)
            self.assertTrue(res["success"], res)
            self.assertEqual(res["new_version"], "2.3.1")
            self.assertTrue(Path(res["zip_path"]).exists())

            # Verify bare remote received the new commit with updated version.json
            show_ver = subprocess.run(
                ["git", "--git-dir", str(remote_bare), "show", "main:version.json"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
            self.assertEqual(json.loads(show_ver)["version"], "2.3.1")
            self.assertEqual(json.loads(show_ver)["changelog"], "Them tinh nang moi")

            # Reject non-newer version
            bad = publish_update_to_github(work, "2.3.1", "dup")
            self.assertFalse(bad["success"])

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
        self.assertIn("self.btn_publish_update", gui_src)
        self.assertIn("def _on_check_update_click", gui_src)
        self.assertIn("def _on_publish_update_click", gui_src)
        self.assertIn("def _restart_self_after_update", gui_src)

    def test_gui_responsive_laptop_window_size_and_scrollable_layout(self):
        import tiktok_auto_restart as gui_mod

        self.assertTrue(hasattr(gui_mod, "compute_adaptive_window_geometry"))
        # 1366x768 laptop screen: must fit comfortably above taskbar!
        w_lap, h_lap, x_lap, y_lap = gui_mod.compute_adaptive_window_geometry(1366, 768)
        self.assertLessEqual(w_lap, 940)
        self.assertLessEqual(h_lap, 680)
        self.assertGreaterEqual(x_lap, 0)
        self.assertGreaterEqual(y_lap, 0)

        # 1920x1080 desktop screen: comfortable large size
        w_desk, h_desk, _, _ = gui_mod.compute_adaptive_window_geometry(1920, 1080)
        self.assertEqual(w_desk, 940)
        self.assertGreaterEqual(h_desk, 800)

        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertNotIn("minsize(860, 760)", gui_src)
        self.assertIn("self.main_canvas", gui_src)
        self.assertIn("self.h_scroll", gui_src)
        self.assertIn("<<NotebookTabChanged>>", gui_src)
        self.assertIn("SetProcessDpiAwareness", gui_src)

    def test_fetch_bytes_falls_back_to_windows_native_on_ssl_cert_error(self):
        import ssl
        import urllib.error
        from unittest import mock
        import core.updater as updater_mod

        self.assertTrue(hasattr(updater_mod, "_fetch_bytes_windows_native"))
        ssl_err = urllib.error.URLError(
            ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate")
        )
        with mock.patch("urllib.request.urlopen", side_effect=ssl_err), mock.patch.object(
            updater_mod, "_fetch_bytes_windows_native", return_value=b'{"version":"2.3.2"}'
        ) as native_mock:
            data = updater_mod._fetch_bytes("https://raw.githubusercontent.com/u/r/main/version.json", timeout=5)
            self.assertEqual(data, b'{"version":"2.3.2"}')
            native_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
