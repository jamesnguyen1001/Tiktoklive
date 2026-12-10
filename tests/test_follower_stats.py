"""Unit tests for DailyFollowerTracker (daily + 7-day follower growth) and UI wiring."""

from __future__ import annotations

import datetime
import tempfile
import unittest
from pathlib import Path


class TestFollowerStats(unittest.TestCase):
    def test_daily_tracking_persistence_and_day_rollover(self):
        from core.follower_stats import DailyFollowerTracker, format_follower_delta

        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "follower_history.json"
            d1 = datetime.date(2026, 12, 9)
            d2 = datetime.date(2026, 12, 10)

            t1 = DailyFollowerTracker(hist)
            # First reading on day 1 sets baseline -> delta 0
            self.assertEqual(t1.record("@acc_alpha", 1000, profile_key="p_0", profile_name="Studio Gốc", today=d1), 0)
            # Later same day -> +85
            self.assertEqual(t1.record("acc_alpha", 1085, profile_key="p_0", profile_name="Studio Gốc", today=d1), 85)
            # Invalid readings are safely ignored
            self.assertIsNone(t1.record("acc_alpha", None, profile_key="p_0", today=d1))
            self.assertIsNone(t1.record("acc_alpha", True, profile_key="p_0", today=d1))
            self.assertIsNone(t1.record("acc_alpha", -5, profile_key="p_0", today=d1))
            # Persists across restart!
            t2 = DailyFollowerTracker(hist)
            self.assertEqual(t2.get_today_delta("acc_alpha", profile_key="p_0", today=d1), 85)

            # Day 2 rollover: new baseline for d2, yesterday keeps +85, 7-day sums d1+d2
            self.assertEqual(t2.record("acc_alpha", 1100, profile_key="p_0", profile_name="Studio Gốc", today=d2), 0)
            self.assertEqual(t2.record("acc_alpha", 1242, profile_key="p_0", profile_name="Studio Gốc", today=d2), 142)

            # Second account tracked independently (including slight unfollow negative delta)
            self.assertEqual(t2.record("acc_beta", 500, profile_key="p_1", profile_name="Studio 1", today=d2), 0)
            self.assertEqual(t2.record("acc_beta", 497, profile_key="p_1", profile_name="Studio 1", today=d2), -3)

            fleet_total, fleet_count = t2.get_fleet_today_total(today=d2)
            self.assertEqual(fleet_total, 139)  # 142 + (-3)
            self.assertEqual(fleet_count, 2)

            rows = t2.get_summary_rows(today=d2)
            self.assertEqual(len(rows), 2)
            # Sorted by today_delta descending -> acc_alpha first
            self.assertEqual(rows[0]["key"], "acc_alpha")
            self.assertEqual(rows[0]["label"], "@acc_alpha")
            self.assertEqual(rows[0]["current"], 1242)
            self.assertEqual(rows[0]["today_delta"], 142)
            self.assertEqual(rows[0]["yesterday_delta"], 85)
            self.assertEqual(rows[0]["last_7d_delta"], 227)  # 85 + 142

            self.assertEqual(rows[1]["key"], "acc_beta")
            self.assertEqual(rows[1]["today_delta"], -3)
            self.assertIsNone(rows[1]["yesterday_delta"])
            self.assertEqual(rows[1]["last_7d_delta"], -3)

            # Formatting helper
            self.assertEqual(format_follower_delta(None), "")
            self.assertEqual(format_follower_delta(0), "+0")
            self.assertEqual(format_follower_delta(142), "+142")
            self.assertEqual(format_follower_delta(1250), "+1.2K")
            self.assertEqual(format_follower_delta(-3), "-3")

    def test_reset_today_baseline_single_and_all_and_prunes_old_days(self):
        from core.follower_stats import DailyFollowerTracker

        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "follower_history.json"
            old_day = datetime.date(2026, 10, 1)
            today = datetime.date(2026, 12, 10)

            tracker = DailyFollowerTracker(hist)
            tracker.record("acc_a", 100, profile_key="p_0", today=old_day)
            tracker.record("acc_a", 200, profile_key="p_0", today=today)
            tracker.record("acc_a", 260, profile_key="p_0", today=today)
            tracker.record("acc_b", 500, profile_key="p_1", today=today)
            tracker.record("acc_b", 540, profile_key="p_1", today=today)

            # Old day (> 30d ago) should be pruned when recording today
            raw = tracker.get_channel_days("acc_a")
            self.assertNotIn("2026-10-01", raw)
            self.assertIn("2026-12-10", raw)

            # Reset single channel baseline -> acc_a becomes 0, acc_b remains +40
            self.assertEqual(tracker.reset_today_baseline("acc_a", today=today), 1)
            self.assertEqual(tracker.get_today_delta("acc_a", today=today), 0)
            self.assertEqual(tracker.get_today_delta("acc_b", today=today), 40)

            # New gains after shift reset count from 260
            self.assertEqual(tracker.record("acc_a", 275, profile_key="p_0", today=today), 15)

            # Reset all channels
            self.assertEqual(tracker.reset_today_baseline(None, today=today), 2)
            self.assertEqual(tracker.get_today_delta("acc_a", today=today), 0)
            self.assertEqual(tracker.get_today_delta("acc_b", today=today), 0)

            # Reload from disk confirms persisted reset
            reloaded = DailyFollowerTracker(hist)
            self.assertEqual(reloaded.get_today_delta("acc_a", today=today), 0)
            self.assertEqual(reloaded.get_today_delta("acc_b", today=today), 0)

    def test_profile_card_metrics_and_ui_wire_follower_stats(self):
        from core.multi_profile_ui import FollowerStatsDialog, format_profile_metrics_lines

        # 1. Card metrics include (+142) cleanly alongside follower count and goal
        _, _, r2_normal, _ = format_profile_metrics_lines(
            uid="shop_vn",
            ar_status="LIVE",
            restart_count=0,
            live_stats={"duration": "00:10:00", "viewers": 25, "peak_viewers": 40},
            follower_count=2600,
            heart_count=500,
            follower_goal_enabled=False,
            follower_today_delta=142,
        )
        self.assertIn("👤 2.6K (+142)", r2_normal)

        _, _, r2_goal, _ = format_profile_metrics_lines(
            uid="shop_vn",
            ar_status="LIVE",
            restart_count=0,
            live_stats={"duration": "00:10:00", "viewers": 10},
            follower_count=539,
            heart_count=100,
            follower_goal_enabled=True,
            follower_goal_target=1000,
            follower_today_delta=85,
        )
        self.assertIn("👤 539/🎯1K (+85)", r2_goal)

        # Backward compatible when delta is None
        _, _, r2_none, _ = format_profile_metrics_lines(
            uid="shop_vn",
            ar_status="IDLE",
            restart_count=0,
            live_stats={},
            follower_count=500,
            heart_count=10,
        )
        self.assertIn("👤 500", r2_none)
        self.assertNotIn("(+", r2_none)

        # 2. Dialog class & UI wiring exist
        self.assertTrue(callable(FollowerStatsDialog))
        ui_src = (Path(__file__).resolve().parent.parent / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")
        self.assertIn("DailyFollowerTracker", ui_src)
        self.assertIn("follower_history.json", ui_src)
        self.assertIn("btn_follower_stats", ui_src)
        self.assertIn("_open_follower_stats_dialog", ui_src)


if __name__ == "__main__":
    unittest.main()
