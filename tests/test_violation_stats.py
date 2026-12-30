import datetime
import json
import tempfile
import unittest
from pathlib import Path


class TestViolationStats(unittest.TestCase):
    def test_tracker_counts_real_violations_per_account_and_excludes_scheduled_or_test(self):
        from core.violation_stats import ViolationStatsTracker, format_violation_badge

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hist_path = root / "violation_history.json"
            ipc = root / "ipc"
            ipc.mkdir()

            now_dt = datetime.datetime(2026, 12, 8, 17, 30, 0)
            today_ms = int(now_dt.timestamp() * 1000)
            yesterday_ms = int((now_dt - datetime.timedelta(days=1)).timestamp() * 1000)

            events = [
                # Yesterday real violation on @acc_a
                {"ts": yesterday_ms, "type": "RESTRICTION_DETECTED", "message": "room_nr", "extra": {"unique_id": "acc_a", "reason": "room_nr"}},
                # Today real violation on @acc_a
                {"ts": today_ms - 5000, "type": "RESTRICTION_DETECTED", "message": "room_nr", "extra": {"unique_id": "acc_a", "reason": "room_nr"}},
                # Non-violations MUST be excluded!
                {"ts": today_ms - 4000, "type": "SCHEDULED_RESTART", "message": "safe restart", "extra": {"unique_id": "acc_a"}},
                {"ts": today_ms - 3000, "type": "TEST_TRIGGER", "message": "manual test", "extra": {"unique_id": "acc_a"}},
                {"ts": today_ms - 2000, "type": "FOLLOWER_GOAL_REACHED", "message": "goal", "extra": {"unique_id": "acc_a"}},
                # Today circuit breaker on @acc_a
                {"ts": today_ms - 1000, "type": "CIRCUIT_BREAKER", "message": "breaker", "extra": {"unique_id": "acc_a", "reason": "3x"}},
                # Violation on a DIFFERENT account @acc_b
                {"ts": today_ms - 500, "type": "FATAL_STOP", "message": "suspended", "extra": {"unique_id": "acc_b", "reason": "suspended"}},
            ]
            (ipc / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

            tracker = ViolationStatsTracker(hist_path)
            # Ingest twice to verify idempotency (no double-counting!)
            tracker.ingest_events_file(ipc / "events.jsonl", profile_key="p_0", active_uid="acc_a", now_dt=now_dt)
            tracker.ingest_events_file(ipc / "events.jsonl", profile_key="p_0", active_uid="acc_a", now_dt=now_dt)

            sum_a = tracker.get_summary("acc_a", profile_key="p_0", now_dt=now_dt)
            self.assertEqual(sum_a["today_count"], 2)
            self.assertEqual(sum_a["total_count"], 3)

            sum_b = tracker.get_summary("acc_b", profile_key="p_0", now_dt=now_dt)
            self.assertEqual(sum_b["today_count"], 1)
            self.assertEqual(sum_b["total_count"], 1)

            # Brand new account @acc_clean on same profile has 0 violations!
            sum_clean = tracker.get_summary("acc_clean", profile_key="p_0", now_dt=now_dt)
            self.assertEqual(sum_clean["today_count"], 0)
            self.assertEqual(sum_clean["total_count"], 0)

            txt_clean, color_clean = format_violation_badge(sum_clean)
            self.assertIn("0 vi phạm", txt_clean)
            self.assertEqual(color_clean, "#00c853")

            txt_a, color_a = format_violation_badge(sum_a)
            self.assertIn("2 hôm nay", txt_a)
            self.assertIn("Tổng: 3", txt_a)
            self.assertEqual(color_a, "#e53935")

            # Persistence across reload
            tracker2 = ViolationStatsTracker(hist_path)
            sum_a2 = tracker2.get_summary("acc_a", profile_key="p_0", now_dt=now_dt)
            self.assertEqual(sum_a2["total_count"], 3)

    def test_parse_tiktok_30d_suspensions_from_renderer_log(self):
        from core.violation_stats import format_violation_badge, parse_tiktok_30d_suspensions_from_logs

        with tempfile.TemporaryDirectory() as td:
            logs_dir = Path(td)
            log_file = logs_dir / "LS-renderer.2026-12-08.log"
            log_file.write_text(
                "[2026-12-08T17:26:09.942] [INFO] renderer - [checkGoLivePermission] checkAccessRes,"
                "{ data: { requirements: [ { desc: 'LIVE access suspended for less than 1 times in the last 30 days', pass: false, progress: 2, target: 1 } ] } }\n",
                encoding="utf-8",
            )
            cnt = parse_tiktok_30d_suspensions_from_logs(logs_dir)
            self.assertEqual(cnt, 2)

            txt, color = format_violation_badge(
                {"today_count": 0, "total_count": 0, "tiktok_30d_suspensions": 2, "tiktok_record_count": None}
            )
            self.assertIn("Khóa 30d: 2", txt)
            self.assertEqual(color, "#e53935")

    def test_hook_and_profile_card_wire_violation_stats(self):
        repo = Path(__file__).resolve().parent.parent
        hook_src = (
            (repo / "hook" / "hook_core.js").read_text(encoding="utf-8")
            + "\n"
            + (repo / "hook" / "main_world.js").read_text(encoding="utf-8")
        )
        mp_src = (repo / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")

        self.assertIn("violation_summary", hook_src)
        self.assertIn("violation_record", hook_src)
        self.assertIn("ViolationStatsTracker", mp_src)
        self.assertIn("lbl_vio", mp_src)


if __name__ == "__main__":
    unittest.main()
