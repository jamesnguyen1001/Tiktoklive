import tempfile
import unittest
from pathlib import Path
from core.manager_core import atomic_write_json, safe_read_json
from core.monitor_service import LogWatcher, parse_renderer_log_line


class TestMonitorService(unittest.TestCase):
    def test_parse_renderer_log_line(self):
        line1 = '[2026-11-25T12:42:31.048] [INFO] renderer - [info](renderer.serviceWindow) [im],{"WebcastRoomUserSeqMessage":26,"WebcastPerceptionMessage":1}'
        ev1 = parse_renderer_log_line(line1)
        self.assertIsNotNone(ev1)
        self.assertEqual(ev1["event"], "PERCEPTION_MESSAGE")

        line2 = '[2026-11-25T14:44:43.615] [INFO] renderer - [info](renderer.serviceWindow) [im],{"WebcastAccessRecallMessage":1,"WebcastPerceptionMessage":1}'
        ev2 = parse_renderer_log_line(line2)
        self.assertIsNotNone(ev2)
        self.assertEqual(ev2["event"], "ACCESS_RECALL")

        line3 = '[2026-11-25T18:32:21.720] [INFO] renderer - [info](renderer.serviceWindow) [im],{"WebcastRoomUserSeqMessage":1}'
        self.assertIsNone(parse_renderer_log_line(line3))

    def test_log_watcher_commands_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            ipc_dir = Path(tmp) / "ipc"
            logs_dir = Path(tmp) / "logs"
            ipc_dir.mkdir()
            logs_dir.mkdir()
            atomic_write_json(
                ipc_dir / "state.json",
                {"status": "LIVE", "is_live": True, "last_updated_ts": 9999999999999},
            )
            watcher = LogWatcher(ipc_dir=ipc_dir, logs_dir=logs_dir)
            watcher.issue_command("TEST_RESTART", {"reason": "Manual test"})
            self.assertEqual(safe_read_json(ipc_dir / "commands.json")["cmd"], "TEST_RESTART")

    def test_p0_layer3_respects_ignored_perception_and_handles_access_recall(self):
        import time
        with tempfile.TemporaryDirectory() as tmp:
            ipc_dir = Path(tmp) / "ipc"
            logs_dir = Path(tmp) / "logs"
            ipc_dir.mkdir()
            logs_dir.mkdir()
            log_file = logs_dir / "LS-renderer.2026-11-25.log"
            log_file.write_text("", encoding="utf-8")

            now_ms = int(time.time() * 1000)
            atomic_write_json(
                ipc_dir / "state.json",
                {
                    "status": "LIVE",
                    "is_live": True,
                    "last_updated_ts": now_ms,
                    "last_ignored_perception_ts": now_ms,
                },
            )
            watcher = LogWatcher(ipc_dir=ipc_dir, logs_dir=logs_dir)
            cfg = {"enabled": True, "auto_rehook": False}
            # Prime log offset
            watcher.poll_once(cfg)

            # Append a WebcastPerceptionMessage that Layer 1/2 already ignored (e.g. scene 21 restored)
            with open(log_file, "a", encoding="utf-8") as f:
                f.write('[2026-11-25T12:42:31.048] [INFO] renderer - [info](renderer.serviceWindow) [im],{"WebcastPerceptionMessage":1}\n')
            watcher.poll_once(cfg)
            # If still pending (should already be cleared by Layer 1/2 ignore), simulate 4s elapsed
            if watcher._pending_log_perception_ts > 0:
                watcher._pending_log_perception_ts = time.time() - 4.0
            watcher.poll_once(cfg)
            self.assertFalse(
                (ipc_dir / "commands.json").exists(),
                "Layer 3 must NOT issue TRIGGER_RESTART when Layer 1/2 recorded an ignored perception",
            )

            # A SECOND distinct WebcastPerceptionMessage arrives without a NEW ignored_ts -> Layer 3 MUST trigger fallback!
            with open(log_file, "a", encoding="utf-8") as f:
                f.write('[2026-11-25T12:42:32.048] [INFO] renderer - [info](renderer.serviceWindow) [im],{"WebcastPerceptionMessage":1}\n')
            watcher.poll_once(cfg)
            self.assertGreater(watcher._pending_log_perception_ts, 0)
            watcher._pending_log_perception_ts = time.time() - 4.0
            watcher.poll_once(cfg)
            cmd_fb = safe_read_json(ipc_dir / "commands.json", default={})
            self.assertEqual(cmd_fb.get("cmd"), "TRIGGER_RESTART")
            (ipc_dir / "commands.json").unlink()

            # Now append WebcastAccessRecallMessage -> Layer 3 MUST immediately issue TRIGGER_FATAL
            with open(log_file, "a", encoding="utf-8") as f:
                f.write('[2026-11-25T14:44:43.615] [INFO] renderer - [info](renderer.serviceWindow) [im],{"WebcastAccessRecallMessage":1}\n')
            watcher.poll_once(cfg)
            cmd = safe_read_json(ipc_dir / "commands.json", default={})
            self.assertEqual(cmd.get("cmd"), "TRIGGER_FATAL")

    def test_p2_auto_rehook_rescans_new_version_and_dispatches_async_telegram(self):
        import threading
        import time
        from unittest.mock import patch
        from core.manager_core import check_hook_status, discover_tiktok_studio_paths

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "TikTok LIVE Studio"
            ipc_dir = Path(tmp) / "ipc"
            logs_dir = Path(tmp) / "logs"
            ipc_dir.mkdir()
            logs_dir.mkdir()
            hook_js = Path(tmp) / "auto_restart_hook.js"
            hook_js.write_text("// hook v2", encoding="utf-8")

            # Initial version 1.40.2
            v1_dir = root / "1.40.2" / "resources" / "app" / "electron" / "preload"
            v1_dir.mkdir(parents=True)
            p1 = v1_dir / "servicePreload.js"
            p1.write_text('"use strict";', encoding="utf-8")

            watcher = LogWatcher(
                ipc_dir=ipc_dir,
                logs_dir=logs_dir,
                hook_js_path=hook_js,
                discover_fn=lambda: discover_tiktok_studio_paths(extra_search_roots=[root]).get("preload_files") or [],
                rescan_interval_sec=0.0,
                async_alerts=True,
            )
            cfg = {"enabled": True, "auto_rehook": True}
            watcher.poll_once(cfg, preload_files=[p1])
            self.assertTrue(check_hook_status(p1))

            # Simulate TikTok updating to 1.41.0 (not in the old preload_files list!)
            v2_dir = root / "1.41.0" / "resources" / "app" / "electron" / "preload"
            v2_dir.mkdir(parents=True)
            p2 = v2_dir / "servicePreload.js"
            p2.write_text('"use strict";', encoding="utf-8")

            # Pass the stale [p1] list; watcher's discover_fn must find and hook p2!
            watcher.poll_once(cfg, preload_files=[p1])
            self.assertTrue(check_hook_status(p2), "Auto-Rehook must discover and hook newly created version folder")

            # Verify Telegram alert runs asynchronously (does not block caller thread)
            started_evt = threading.Event()
            release_evt = threading.Event()

            def slow_send(*args, **kwargs):
                started_evt.set()
                release_evt.wait(timeout=2.0)
                return {"success": True}

            atomic_write_json(
                ipc_dir / "state.json",
                {"status": "PAUSED_FATAL", "last_violation_reason": "captcha_required", "last_updated_ts": int(time.time() * 1000)},
            )
            with patch("core.monitor_service.send_telegram_alert", side_effect=slow_send):
                t0 = time.time()
                watcher.poll_once(
                    {"enabled": True, "auto_rehook": False, "telegram_bot_token": "tok", "telegram_chat_id": "123", "machine_name": "VM-1"}
                )
                elapsed = time.time() - t0
                self.assertLess(elapsed, 0.5, "poll_once must not block on Telegram network I/O")
                self.assertTrue(started_evt.wait(timeout=1.0), "Async Telegram thread should have started")
                release_evt.set()

    def test_layer3_respects_ignored_perception_across_im_log_batch_delay(self):
        """Regression: TikTok batches [im] WebcastPerceptionMessage log lines 5-15s after Layer 1 ignored it."""
        import time

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ipc_dir = root / "ipc"
            logs_dir = root / "logs"
            ipc_dir.mkdir(parents=True, exist_ok=True)
            logs_dir.mkdir(parents=True, exist_ok=True)
            log_file = logs_dir / "LS-renderer.2026-12-10.log"
            log_file.write_text("boot\n", encoding="utf-8")

            watcher = LogWatcher(ipc_dir=ipc_dir, logs_dir=logs_dir, async_alerts=False)
            cfg = {"enabled": True, "auto_rehook": False}
            # Initial poll sets file offset
            watcher.poll_once(cfg)

            # Layer 1 ignored the silent perception packet 8 seconds ago
            ignored_ts_ms = int((time.time() - 8.0) * 1000)
            atomic_write_json(
                ipc_dir / "state.json",
                {"status": "LIVE", "is_live": True, "last_ignored_perception_ts": ignored_ts_ms},
            )
            # Now TikTok's batched [im] summary flushes into LS-renderer.log
            with open(log_file, "a", encoding="utf-8") as f:
                f.write('[2026-12-10T16:12:14.035] [INFO] renderer - [im],{"WebcastPerceptionMessage":1}\n')

            watcher.poll_once(cfg)
            self.assertEqual(
                watcher._pending_log_perception_ts,
                0.0,
                "Layer 3 must consume Layer 1's ignored perception even when [im] log flushes 8s later!",
            )
            self.assertFalse((ipc_dir / "commands.json").exists(), "Layer 3 must NOT issue TRIGGER_RESTART")

    def test_issue_command_queues_rapid_commands_and_no_dual_main_thread_watcher(self):
        """Fix #4 (commands.json FIFO queue) & Fix #3 (no duplicate self.watcher.poll_once on UI thread)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ipc_dir = root / "ipc"
            logs_dir = root / "logs"
            ipc_dir.mkdir(parents=True, exist_ok=True)
            logs_dir.mkdir(parents=True, exist_ok=True)

            watcher = LogWatcher(ipc_dir=ipc_dir, logs_dir=logs_dir, async_alerts=False)
            watcher.issue_command("SWITCH_VIDEO", {"video_path": "a.mp4"})
            watcher.issue_command("START_LIVE")
            watcher.issue_command("SET_HIDDEN_IMAGE_VISIBLE", {"visible": True})

            doc = safe_read_json(ipc_dir / "commands.json", default={})
            # Top-level cmd stays backward-compatible with latest command
            self.assertEqual(doc.get("cmd"), "SET_HIDDEN_IMAGE_VISIBLE")
            # Queue preserves all 3 commands in exact FIFO order without overwriting!
            q = doc.get("queue")
            self.assertIsInstance(q, list)
            self.assertEqual([item.get("cmd") for item in q], ["SWITCH_VIDEO", "START_LIVE", "SET_HIDDEN_IMAGE_VISIBLE"])
            self.assertEqual(q[0].get("video_path"), "a.mp4")

        # Fix #3: tiktok_auto_restart.py _poll_loop must NOT call self.watcher.poll_once on UI thread
        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        poll_idx = gui_src.find("def _poll_loop(self):")
        self.assertGreater(poll_idx, 0)
        poll_body = gui_src[poll_idx : poll_idx + 600]
        self.assertNotIn("self.watcher.poll_once(", poll_body)


if __name__ == "__main__":
    unittest.main()
