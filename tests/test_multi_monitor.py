import json
import tempfile
import unittest
from pathlib import Path

from core.manager_core import (
    clear_event_log,
    default_config,
    get_hook_version,
    is_hook_up_to_date,
    set_studio_disable_hotkeys,
)
from core.monitor_service import MultiProfileMonitor


class TestMultiMonitor(unittest.TestCase):
    def test_hook_version_and_disable_hotkeys(self):
        with tempfile.TemporaryDirectory() as td:
            js = Path(td) / "hook.js"
            js.write_text('const HOOK_VERSION = "3.0.0";\n', encoding="utf-8")
            self.assertEqual(get_hook_version(js), "3.0.0")
            self.assertIn("hide_floating_overlay", default_config())

            ud = Path(td) / "user_data"
            (ud / "TTStore").mkdir(parents=True)
            (ud / "TTStore" / "services.json").write_text("{}", encoding="utf-8")
            self.assertTrue(set_studio_disable_hotkeys(ud, True))
            saved = json.loads((ud / "TTStore" / "services.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["StreamSetting"]["state"]["disableHotkeys"])

            ipc = ud / "auto_restart"
            ipc.mkdir(parents=True)
            (ipc / "events.jsonl").write_text('{"a":1}\n', encoding="utf-8")
            self.assertTrue(clear_event_log(ipc))
            self.assertEqual((ipc / "events.jsonl").read_text(encoding="utf-8"), "")
            self.assertFalse(is_hook_up_to_date(Path(td) / "missing.js", js))

    def test_multi_profile_monitor_detects_captcha_window_alert(self):
        with tempfile.TemporaryDirectory() as td:
            ipc = Path(td) / "ipc"
            logs = Path(td) / "logs"
            ipc.mkdir()
            logs.mkdir()
            (ipc / "captcha_window_alert.json").write_text(
                json.dumps(
                    {
                        "active": True,
                        "severity": "CAPTCHA",
                        "reason": "captcha_window:verify",
                        "detected_at": 12345,
                    }
                ),
                encoding="utf-8",
            )
            mon = MultiProfileMonitor()
            w = mon.get_watcher("p_1", "#1 Shop 1", ipc, logs)
            w.poll_once({"enabled": True, "telegram_bot_token": "", "telegram_chat_id": ""})
            cmd = json.loads((ipc / "commands.json").read_text(encoding="utf-8"))
            self.assertEqual(cmd["cmd"], "PAUSE_CAPTCHA")

    def test_auto_rehook_updates_stale_hook_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            preload = root / "servicePreload.js"
            preload.write_text(
                "/* === TIKTOK_AUTO_RESTART_HOOK_START === */\n"
                "require('./auto_restart_hook.js');\n"
                "/* === TIKTOK_AUTO_RESTART_HOOK_END === */\n",
                encoding="utf-8",
            )
            (root / "auto_restart_hook.js").write_text("// old broken hook\n", encoding="utf-8")
            new_hook = root / "new_hook.js"
            new_hook.write_text('const HOOK_VERSION = "3.0.0"; // fixed\n', encoding="utf-8")

            mon = MultiProfileMonitor(hook_js_path=new_hook)
            rehooked = mon.check_auto_rehook(True, [preload])
            self.assertEqual(rehooked, [str(preload)])
            self.assertTrue(is_hook_up_to_date(preload, new_hook))

    def test_gui_multi_profile_marquee_and_profile_switch_completeness(self):
        repo = Path(__file__).resolve().parent.parent
        gui_src = (repo / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        mp_src = (repo / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")

        # 1. Marquee copy/add/preview/poll must route by active_profile_id
        self.assertIn('marquee_url_for(f"p_{self.active_profile_id}")', gui_src)
        self.assertIn('get_current_payload(f"p_{self.active_profile_id}")', gui_src)

        # 2. _switch_active_profile must reload ALL per-profile UI fields (no cross-profile overwrite!)
        sw_start = gui_src.index("def _switch_active_profile(")
        sw_end = gui_src.index("def _apply_config_to_all_profiles(", sw_start)
        sw_body = gui_src[sw_start:sw_end]
        for var_name in (
            "var_disable_allow_gifts",
            "var_enable_auto_post",
            "var_sched_restart_enabled",
            "var_sched_restart_min",
            "var_sched_restart_max",
            "var_machine",
            "var_tg_token",
            "var_tg_chat",
            "var_marquee_filter_label",
        ):
            self.assertIn(var_name, sw_body, f"_switch_active_profile missing {var_name}")

        # 3. _refresh_hook_status_ui must verify is_hook_up_to_date (not just preload marker)
        self.assertIn("is_hook_up_to_date", gui_src)

        # 4. _on_toggle_hide_overlay must persist hide_floating_overlay to config.json
        ov_start = mp_src.index("def _on_toggle_hide_overlay(")
        ov_end = mp_src.index("def _relaunch_as_admin(", ov_start)
        self.assertIn("hide_floating_overlay", mp_src[ov_start:ov_end])

        # 5. Manual video/title switch must pass profile_key & shared_claims_path for cross-profile dedup
        self.assertIn("shared_video_claims.json", gui_src)
        self.assertIn("shared_title_claims.json", gui_src)

    def test_restart_studio_and_heartbeat_are_profile_aware(self):
        repo = Path(__file__).resolve().parent.parent
        gui_src = (repo / "tiktok_auto_restart.py").read_text(encoding="utf-8")

        # 1. Must have profile-aware running check helper used by _poll_loop and _on_install_hook_click
        self.assertIn("def _is_active_profile_running(", gui_src)

        # 2. _perform_restart_studio must restart ONLY the selected cloned profile when active_profile_id > 0
        rs_start = gui_src.index("def _perform_restart_studio(")
        rs_end = gui_src.index("def _on_restart_studio_click(", rs_start)
        rs_body = gui_src[rs_start:rs_end]
        self.assertIn("self.active_profile_id > 0", rs_body)
        self.assertIn("stop_profile(", rs_body)
        self.assertIn("launch_profile(", rs_body)

        # 3. _on_install_hook_click must check _is_active_profile_running() instead of global is_tiktok_studio_running()
        ih_start = gui_src.index("def _on_install_hook_click(")
        ih_end = gui_src.index("def _on_uninstall_hook_click(", ih_start)
        ih_body = gui_src[ih_start:ih_end]
        self.assertIn("self._is_active_profile_running()", ih_body)
        self.assertNotIn("is_tiktok_studio_running()", ih_body)

        # 4. _poll_loop must check _is_active_profile_running() so selecting stopped Profile #1
        #    does NOT show fake "Studio đang mở nhưng chưa nạp Hook" when Studio Gốc is running!
        pl_start = gui_src.index("def _poll_loop(")
        pl_body = gui_src[pl_start:]
        self.assertIn("self._is_active_profile_running()", pl_body)

    def test_existing_profiles_expose_unclipped_edit_proxy_controls(self):
        repo = Path(__file__).resolve().parent.parent
        mp_src = (repo / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")
        gui_src = (repo / "tiktok_auto_restart.py").read_text(encoding="utf-8")

        # Profile cards split buttons into 2 rows with an explicit Edit Proxy button so nothing clips in 415px pane
        self.assertIn("btns_row2", mp_src)
        self.assertIn("Sửa Proxy", mp_src)
        # Right banner also provides a quick Edit Proxy button for the active cloned profile
        self.assertIn("btn_edit_profile_proxy", gui_src)
        self.assertIn("def _on_edit_active_profile_click(", gui_src)

    def test_start_stop_live_toggle_buttons_on_cards_and_main_panel(self):
        repo = Path(__file__).resolve().parent.parent
        mp_src = (repo / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")
        gui_src = (repo / "tiktok_auto_restart.py").read_text(encoding="utf-8")

        # Profile cards have dynamic Start/Stop LIVE button + clear Open/Close App labels
        self.assertIn("btn_live", mp_src)
        self.assertIn("def _toggle_live(", mp_src)
        self.assertIn("START_LIVE", mp_src)
        self.assertIn("STOP_LIVE", mp_src)
        self.assertIn("Phát LIVE", mp_src)
        self.assertIn("Dừng LIVE", mp_src)

        # Right panel also has quick Start/Stop LIVE toggle button
        self.assertIn("btn_toggle_live_main", gui_src)
        self.assertIn("def _on_toggle_live_main_click(", gui_src)
        self.assertIn("START_LIVE", gui_src)
        self.assertIn("STOP_LIVE", gui_src)

    def test_start_live_when_closed_auto_launches_and_waits_for_hook(self):
        import threading
        import time as _time
        from core.multi_profile_ui import wait_for_hook_and_start_live

        with tempfile.TemporaryDirectory() as td:
            ipc = Path(td) / "ipc"
            ipc.mkdir()
            launch_ts_ms = int(_time.time() * 1000)

            # Write stale state.json from BEFORE launch
            (ipc / "state.json").write_text(
                json.dumps({"status": "IDLE", "last_updated_ts": launch_ts_ms - 60_000}),
                encoding="utf-8",
            )

            issued: list[str] = []
            polls = {"n": 0}

            def fake_sleep(_sec: float) -> None:
                polls["n"] += 1
                if polls["n"] == 2:
                    # Simulate Hook booting and writing fresh heartbeat!
                    (ipc / "state.json").write_text(
                        json.dumps({"status": "IDLE", "is_live": False, "last_updated_ts": launch_ts_ms + 500}),
                        encoding="utf-8",
                    )

            ok, _msg = wait_for_hook_and_start_live(
                ipc_dir=ipc,
                launch_ts_ms=launch_ts_ms,
                issue_start_fn=lambda: issued.append("START_LIVE"),
                timeout_sec=10.0,
                poll_interval_sec=0.5,
                settle_sec=0.1,
                sleep_fn=fake_sleep,
            )
            self.assertTrue(ok)
            self.assertEqual(issued, ["START_LIVE"])

            # Cancelled mid-wait must NOT issue START_LIVE
            issued.clear()
            cancel_ev = threading.Event()
            cancel_ev.set()
            ok_cancel, _ = wait_for_hook_and_start_live(
                ipc_dir=ipc,
                launch_ts_ms=launch_ts_ms + 999999,
                issue_start_fn=lambda: issued.append("START_LIVE"),
                timeout_sec=5.0,
                poll_interval_sec=0.5,
                settle_sec=0.0,
                sleep_fn=lambda _s: None,
                cancel_event=cancel_ev,
            )
            self.assertFalse(ok_cancel)
            self.assertEqual(issued, [])

        # Verify UI wiring in multi_profile_ui.py and tiktok_auto_restart.py
        repo = Path(__file__).resolve().parent.parent
        mp_src = (repo / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")
        gui_src = (repo / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("def start_live_or_launch(", mp_src)
        self.assertIn("start_live_or_launch(", gui_src)

    def test_selecting_new_video_folder_auto_loads_video_when_running(self):
        from core.video_library import pick_next_video

        with tempfile.TemporaryDirectory() as td:
            vdir = Path(td) / "new_videos"
            vdir.mkdir()
            (vdir / "clip_a.mp4").write_bytes(b"fake_mp4")
            vstate = Path(td) / "video_state.json"

            res = pick_next_video(str(vdir), vstate)
            self.assertTrue(res["success"])
            self.assertEqual(res["video_name"], "clip_a.mp4")

        repo = Path(__file__).resolve().parent.parent
        mp_src = (repo / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")
        gui_src = (repo / "tiktok_auto_restart.py").read_text(encoding="utf-8")

        # _choose_video_library_dir must auto-dispatch SWITCH_VIDEO when active profile is running
        cv_start = gui_src.index("def _choose_video_library_dir(")
        cv_end = gui_src.index("def _on_switch_video_now_click(", cv_start)
        cv_body = gui_src[cv_start:cv_end]
        self.assertIn("_auto_load_video_for_current_library", cv_body)

        # _apply_video_dir_to_profile in multi_profile_ui.py must also auto-dispatch SWITCH_VIDEO if running
        ap_start = mp_src.index("def _apply_video_dir_to_profile(")
        ap_end = mp_src.index("def _add_profile(", ap_start)
        ap_body = mp_src[ap_start:ap_end]
        self.assertIn("SWITCH_VIDEO", ap_body)

    def test_realtime_viewer_formatting_and_ui_wiring(self):
        from core.multi_profile_ui import format_profile_metrics_lines

        # LIVE with realtime viewers, peak, follower goal, and likes
        r1_left, r1_right, r2_text, r2_color = format_profile_metrics_lines(
            uid="health.wth.panache",
            ar_status="LIVE",
            restart_count=2,
            live_stats={"duration": "00:15:52", "viewers": 128, "peak_viewers": 240},
            follower_count=2600,
            heart_count=135,
            follower_goal_enabled=True,
            follower_goal_target=11000,
        )
        self.assertEqual(r1_left, "📺 @health.wth.panache")
        self.assertIn("LIVE", r1_right)
        self.assertIn("Lần 2", r1_right)
        self.assertIn("00:15:52", r1_right)
        self.assertIn("👁 128", r2_text)
        self.assertIn("Đỉnh: 240", r2_text)
        self.assertIn("2.6K", r2_text)
        self.assertIn("11K", r2_text)
        self.assertIn("135", r2_text)
        self.assertEqual(r2_color, "#00f2ea")

        # IDLE omits viewer count
        r1_left_i, r1_right_i, r2_text_i, _ = format_profile_metrics_lines(
            uid="demo",
            ar_status="IDLE",
            restart_count=0,
            live_stats={"duration": "--:--:--", "viewers": None, "peak_viewers": None},
            follower_count=500,
            heart_count=20,
            follower_goal_enabled=False,
            follower_goal_target=1000,
        )
        self.assertEqual(r1_left_i, "📺 @demo")
        self.assertEqual(r1_right_i, "IDLE • Lần 0")
        self.assertNotIn("👁", r2_text_i)
        self.assertIn("500", r2_text_i)

        # Verify UI wiring in both multi_profile_ui.py and tiktok_auto_restart.py
        repo = Path(__file__).resolve().parent.parent
        mp_src = (repo / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")
        gui_src = (repo / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("lbl_metrics", mp_src)
        self.assertIn("lbl_list_title", mp_src)
        self.assertIn("lbl_live_viewers", gui_src)


if __name__ == "__main__":
    unittest.main()
