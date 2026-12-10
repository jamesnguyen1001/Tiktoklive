"""TDD tests for Group 1 Multi-Profile Fleet Operations:
1. Per-profile process RAM & PID aggregation
2. RamWatchdogTracker (safe vs critical threshold + cooldown)
3. AutoMinimizeTracker (once per LIVE session after delay + reset on stop)
4. Staggered batch LIVE runner (stagger delay, skip ineligible, instant cancel)
5. Selective config preset sync (preserves per-profile media dirs unless opted in)
6. Default config keys, CloneManager details, WindowManager minimize, & GUI wiring
"""

from __future__ import annotations

import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class TestFleetOps(unittest.TestCase):
    def test_default_config_has_fleet_ops_keys(self):
        from core.manager_core import default_config

        cfg = default_config()
        self.assertEqual(cfg.get("batch_start_stagger_sec"), 15)
        self.assertIs(cfg.get("auto_minimize_on_live"), False)
        self.assertIs(cfg.get("ram_watchdog_enabled"), False)
        self.assertEqual(cfg.get("ram_watchdog_limit_mb"), 2500)

    def test_aggregate_studio_processes_sums_ram_and_pids_per_profile(self):
        from core.fleet_ops import aggregate_studio_processes

        profiles = [
            SimpleNamespace(
                id=1,
                cloned_exe_name="TikTok LIVE Studio TikTok_Profile_1.exe",
                user_data_dir=Path(r"C:\Profiles\TikTok_Profile_1\user_data"),
            ),
            SimpleNamespace(
                id=2,
                cloned_exe_name="TikTok LIVE Studio TikTok_Profile_2.exe",
                user_data_dir=Path(r"C:\Profiles\TikTok_Profile_2\user_data"),
            ),
        ]
        procs = [
            # Studio Gốc (main + gpu + renderer)
            {
                "pid": 100,
                "name": "TikTok LIVE Studio.exe",
                "cmdline": '"C:\\Program Files\\TikTok LIVE Studio\\TikTok LIVE Studio.exe"',
                "working_set_bytes": 512 * 1024 * 1024,
            },
            {
                "pid": 101,
                "name": "TikTok LIVE Studio.exe",
                "cmdline": '"C:\\Program Files\\TikTok LIVE Studio\\TikTok LIVE Studio.exe" --type=renderer',
                "working_set_bytes": 256 * 1024 * 1024,
            },
            # Profile #1 (main + child)
            {
                "pid": 200,
                "name": "TikTok LIVE Studio TikTok_Profile_1.exe",
                "cmdline": '"...\\TikTok LIVE Studio TikTok_Profile_1.exe" --user-data-dir=C:\\Profiles\\TikTok_Profile_1\\user_data',
                "working_set_bytes": 600 * 1024 * 1024,
            },
            {
                "pid": 201,
                "name": "TikTok LIVE Studio TikTok_Profile_1.exe",
                "cmdline": '"...\\TikTok LIVE Studio TikTok_Profile_1.exe" --type=gpu-process',
                "working_set_bytes": 400 * 1024 * 1024,
            },
            # Non-studio process should be ignored
            {
                "pid": 999,
                "name": "chrome.exe",
                "cmdline": "chrome.exe",
                "working_set_bytes": 999 * 1024 * 1024,
            },
        ]

        orig_running, running_ids, ram_map, pid_map = aggregate_studio_processes(procs, profiles)
        self.assertTrue(orig_running)
        self.assertEqual(running_ids, {1})
        self.assertAlmostEqual(ram_map[0], 768.0, places=1)
        self.assertAlmostEqual(ram_map[1], 1000.0, places=1)
        self.assertEqual(ram_map.get(2, 0.0), 0.0)
        self.assertEqual(pid_map[0], {100, 101})
        self.assertEqual(pid_map[1], {200, 201})
        self.assertEqual(pid_map.get(2, set()), set())

    def test_ram_watchdog_safe_vs_critical_and_cooldown(self):
        from core.fleet_ops import RamWatchdogTracker

        wd = RamWatchdogTracker(cooldown_sec=1800.0)

        # Disabled -> never triggers
        self.assertIsNone(wd.evaluate(1, 3000.0, "IDLE", enabled=False, limit_mb=2500, now=1000.0))

        # Below limit -> never triggers
        self.assertIsNone(wd.evaluate(1, 2200.0, "IDLE", enabled=True, limit_mb=2500, now=1000.0))

        # Above limit (2700 >= 2500) while LIVE -> must NOT interrupt healthy LIVE!
        self.assertIsNone(wd.evaluate(1, 2700.0, "LIVE", enabled=True, limit_mb=2500, now=1000.0))

        # Critical ceiling (2500 * 1.35 = 3375) while LIVE -> MUST trigger critical recycle!
        hit_crit = wd.evaluate(1, 3500.0, "LIVE", enabled=True, limit_mb=2500, now=1000.0)
        self.assertIsNotNone(hit_crit)
        self.assertTrue(hit_crit["critical"])
        self.assertEqual(hit_crit["action"], "recycle")

        # Inside 30-min cooldown -> must NOT re-trigger
        self.assertIsNone(wd.evaluate(1, 3600.0, "IDLE", enabled=True, limit_mb=2500, now=1500.0))

        # After cooldown expires -> safe trigger during WAITING_COOLDOWN at 2600 MB
        hit_safe = wd.evaluate(1, 2600.0, "WAITING_COOLDOWN", enabled=True, limit_mb=2500, now=2900.0)
        self.assertIsNotNone(hit_safe)
        self.assertFalse(hit_safe["critical"])
        self.assertEqual(hit_safe["action"], "recycle")

        # Never trigger while PAUSED_GOAL or PAUSED_FATAL
        self.assertIsNone(wd.evaluate(2, 4000.0, "PAUSED_GOAL", enabled=True, limit_mb=2500, now=3000.0))
        self.assertIsNone(wd.evaluate(2, 4000.0, "PAUSED_FATAL", enabled=True, limit_mb=2500, now=3000.0))

    def test_auto_minimize_tracker_fires_once_per_live_session(self):
        from core.fleet_ops import AutoMinimizeTracker

        tr = AutoMinimizeTracker(delay_sec=5.0)

        # Disabled -> never fires
        self.assertFalse(tr.evaluate(1, is_live=True, enabled=False, now=100.0))
        self.assertFalse(tr.evaluate(1, is_live=True, enabled=False, now=110.0))

        # Enabled, just started LIVE at t=200
        self.assertFalse(tr.evaluate(1, is_live=True, enabled=True, now=200.0))
        self.assertFalse(tr.evaluate(1, is_live=True, enabled=True, now=204.5))
        # At t=205.1 (>= 5s continuous LIVE) -> fires ONCE!
        self.assertTrue(tr.evaluate(1, is_live=True, enabled=True, now=205.1))
        # Still LIVE at t=220 -> must NOT fire again (respects manual user restore!)
        self.assertFalse(tr.evaluate(1, is_live=True, enabled=True, now=220.0))

        # Stops LIVE -> resets session
        self.assertFalse(tr.evaluate(1, is_live=False, enabled=True, now=230.0))
        # New LIVE session starts at t=300 -> fires again after 5s
        self.assertFalse(tr.evaluate(1, is_live=True, enabled=True, now=300.0))
        self.assertTrue(tr.evaluate(1, is_live=True, enabled=True, now=305.5))

    def test_staggered_batch_live_runner_delays_and_cancels_cleanly(self):
        from core.fleet_ops import run_staggered_batch_live

        started: list[int] = []
        sleeps: list[float] = []
        cancel_ev = threading.Event()

        def fake_sleep(sec: float) -> None:
            sleeps.append(sec)

        res = run_staggered_batch_live(
            profile_ids=[0, 1, 2],
            start_one_fn=lambda pid: (started.append(pid) or (True, f"started {pid}")),
            stagger_sec=15.0,
            cancel_event=cancel_ev,
            sleep_fn=fake_sleep,
        )
        self.assertEqual(started, [0, 1, 2])
        self.assertEqual(len(res), 3)
        # Total slept across 2 gaps (between 0->1 and 1->2) == 30.0s
        self.assertAlmostEqual(sum(sleeps), 30.0, places=2)

        # Cancellation mid-flight stops remaining profiles immediately
        started2: list[int] = []
        cancel_ev2 = threading.Event()

        def start_then_cancel(pid: int):
            started2.append(pid)
            if pid == 1:
                cancel_ev2.set()
            return True, f"started {pid}"

        run_staggered_batch_live(
            profile_ids=[0, 1, 2, 3],
            start_one_fn=start_then_cancel,
            stagger_sec=10.0,
            cancel_event=cancel_ev2,
            sleep_fn=lambda _s: None,
        )
        self.assertEqual(started2, [0, 1])

    def test_merge_profile_config_preset_preserves_media_dirs_by_default(self):
        from core.fleet_ops import merge_profile_config_preset
        from core.manager_core import default_config

        src = default_config()
        src.update(
            {
                "cooldown_min_sec": 45,
                "auto_disable_preview_on_live": True,
                "optimize_media_hw_decode": True,
                "auto_minimize_on_live": True,
                "ram_watchdog_enabled": True,
                "ram_watchdog_limit_mb": 2200,
                "image_flash_on_viewers_enabled": True,
                "image_flash_viewer_threshold": 80,
                "auto_chat_enabled": True,
                "auto_chat_messages": ["Hi all!", "Welcome!"],
                "live_title_pool": ["Title 1", "Title 2"],
                "follower_goal_enabled": True,
                "follower_goal_target": 5000,
                "video_library_dir": r"D:\Acc1_Videos",
                "hidden_image_library_dir": r"D:\Acc1_Images",
            }
        )

        dst = default_config()
        dst.update(
            {
                "cooldown_min_sec": 30,
                "video_library_dir": r"D:\Acc2_Videos",
                "hidden_image_library_dir": r"D:\Acc2_Images",
                "follower_goal_enabled": False,
                "follower_goal_target": 1000,
            }
        )

        merged = merge_profile_config_preset(
            src,
            dst,
            include_core=True,
            include_chat_titles=True,
            include_follower_goal=False,
            include_media_dirs=False,
        )
        # Core & perf synced
        self.assertEqual(merged["cooldown_min_sec"], 45)
        self.assertTrue(merged["auto_minimize_on_live"])
        self.assertTrue(merged["ram_watchdog_enabled"])
        self.assertEqual(merged["ram_watchdog_limit_mb"], 2200)
        self.assertTrue(merged["image_flash_on_viewers_enabled"])
        self.assertEqual(merged["image_flash_viewer_threshold"], 80)
        # Chat & titles synced (deep copy, no shared mutable list ref)
        self.assertEqual(merged["auto_chat_messages"], ["Hi all!", "Welcome!"])
        self.assertIsNot(merged["auto_chat_messages"], src["auto_chat_messages"])
        self.assertEqual(merged["live_title_pool"], ["Title 1", "Title 2"])
        # Follower goal & per-profile media dirs PRESERVED!
        self.assertFalse(merged["follower_goal_enabled"])
        self.assertEqual(merged["follower_goal_target"], 1000)
        self.assertEqual(merged["video_library_dir"], r"D:\Acc2_Videos")
        self.assertEqual(merged["hidden_image_library_dir"], r"D:\Acc2_Images")

        # When include_media_dirs=True and include_follower_goal=True -> copied
        merged_all = merge_profile_config_preset(
            src,
            dst,
            include_core=True,
            include_chat_titles=False,
            include_follower_goal=True,
            include_media_dirs=True,
        )
        self.assertEqual(merged_all["video_library_dir"], r"D:\Acc1_Videos")
        self.assertEqual(merged_all["hidden_image_library_dir"], r"D:\Acc1_Images")
        self.assertTrue(merged_all["follower_goal_enabled"])
        self.assertEqual(merged_all["follower_goal_target"], 5000)
        self.assertEqual(merged_all["auto_chat_messages"], dst["auto_chat_messages"])

    def test_clone_manager_and_window_manager_and_gui_wiring(self):
        from core.clone_manager import CloneManager
        from core.window_manager import minimize_studio_windows

        self.assertTrue(callable(minimize_studio_windows))
        self.assertTrue(hasattr(CloneManager, "get_running_status_details"))

        mp_src = (Path(__file__).resolve().parent.parent / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")
        self.assertIn("🔴 LIVE hết", mp_src)
        self.assertIn("⏹ Dừng LIVE hết", mp_src)
        self.assertIn("📋 Đồng bộ", mp_src)
        self.assertIn("⬇ Thu gọn", mp_src)
        self.assertIn("SyncConfigDialog", mp_src)
        self.assertIn("RamWatchdogTracker", mp_src)
        self.assertIn("AutoMinimizeTracker", mp_src)

        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("var_auto_minimize_on_live", gui_src)
        self.assertIn("var_ram_watchdog_enabled", gui_src)
        self.assertIn("var_ram_watchdog_limit_mb", gui_src)
        self.assertIn("var_batch_start_stagger_sec", gui_src)

    def test_manual_hidden_image_toggle_hook_and_card_ui(self):
        import subprocess

        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const core = require(process.argv[1]);

        (async () => {
          let visibleState = false;
          const events = [];
          const ctrl = new core.ViewerImageFlashController({
            config: {
              image_flash_on_viewers_enabled: true,
              image_flash_viewer_threshold: 50,
              image_flash_duration_sec: 0.08,
              image_flash_cooldown_min: 0
            },
            showImageFn: () => { visibleState = true; return true; },
            hideImageFn: () => { visibleState = false; return true; },
            onLogEvent: (t) => events.push(t)
          });

          assert.strictEqual(typeof ctrl.setManualVisible, 'function', 'Expected setManualVisible method');

          // 1. Auto-flash starts -> user clicks manual show -> must cancel auto-hide timer and STAY visible!
          assert.strictEqual(ctrl.evaluateViewers(true, 60), true);
          assert.strictEqual(visibleState, true);
          ctrl.setManualVisible(true);
          assert.strictEqual(ctrl.manualShowing, true);
          await new Promise((r) => setTimeout(r, 140));
          assert.strictEqual(visibleState, true, 'Manual show must NOT be auto-hidden by prior flash timer');
          // While manually showing, evaluateViewers must yield (return false)
          assert.strictEqual(ctrl.evaluateViewers(true, 100), false);

          // 2. Manual hide turns image OFF immediately
          ctrl.setManualVisible(false);
          assert.strictEqual(ctrl.manualShowing, false);
          assert.strictEqual(visibleState, false);

          // 3. Manual show auto-hides safely when LIVE ends
          ctrl.setManualVisible(true);
          assert.strictEqual(visibleState, true);
          ctrl.onLiveStateChange(false);
          assert.strictEqual(ctrl.manualShowing, false);
          assert.strictEqual(visibleState, false, 'Ending LIVE must auto-hide manually shown image');

          // 4. State write gate immediately flushes when hidden_image_visible flips
          let now = 10000;
          const gate = core.createStateWriteGate(4000, () => now);
          const snapA = { status: 'LIVE', is_live: true, hidden_image_visible: false };
          assert.strictEqual(gate.shouldWrite(snapA, false), true);
          now += 500;
          assert.strictEqual(gate.shouldWrite(snapA, false), false);
          now += 200;
          assert.strictEqual(
            gate.shouldWrite({ status: 'LIVE', is_live: true, hidden_image_visible: true }, false),
            true,
            'Flipping hidden_image_visible must flush state.json immediately'
          );

          // 5. Hook source wires SET_HIDDEN_IMAGE_VISIBLE and hidden_image_visible
          const src = fs.readFileSync(process.argv[1], 'utf8');
          assert(src.includes('SET_HIDDEN_IMAGE_VISIBLE'), 'Missing SET_HIDDEN_IMAGE_VISIBLE command handler');
          assert(src.includes('hidden_image_visible'), 'Missing hidden_image_visible in state snapshot');

          console.log('MANUAL_HIDDEN_IMAGE_TOGGLE_HOOK_OK');
          process.exit(0);
        })().catch((err) => {
          console.error(err);
          process.exit(1);
        });
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("MANUAL_HIDDEN_IMAGE_TOGGLE_HOOK_OK", res.stdout)

        mp_src = (Path(__file__).resolve().parent.parent / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")
        self.assertIn("SET_HIDDEN_IMAGE_VISIBLE", mp_src)
        self.assertIn("btn_image", mp_src)
        self.assertIn("🖼️ Hiện ảnh", mp_src)
        self.assertIn("🙈 Đang hiện", mp_src)


if __name__ == "__main__":
    unittest.main()
