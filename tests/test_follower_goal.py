import subprocess
import unittest
from pathlib import Path

from core.manager_core import default_config


class TestFollowerGoalStop(unittest.TestCase):
    def test_default_config_has_follower_goal_keys(self):
        cfg = default_config()
        self.assertIn("follower_goal_enabled", cfg)
        self.assertIn("follower_goal_target", cfg)
        self.assertFalse(cfg["follower_goal_enabled"])
        self.assertEqual(cfg["follower_goal_target"], 1000)

    def test_follower_goal_tracker_logic_and_dedup(self):
        from core.channel_info import FollowerGoalTracker, sanitize_follower_target

        self.assertEqual(sanitize_follower_target("1500"), 1500)
        self.assertEqual(sanitize_follower_target("0", default=1000), 1000)
        self.assertEqual(sanitize_follower_target("abc", default=500), 500)

        tracker = FollowerGoalTracker()
        cfg = {"follower_goal_enabled": True, "follower_goal_target": 1000}

        # Disabled -> never triggers
        self.assertIsNone(
            tracker.check("p_0", {"follower_goal_enabled": False, "follower_goal_target": 1000}, 1200, "LIVE", "acc1")
        )
        # Below target -> does not trigger
        self.assertIsNone(tracker.check("p_0", cfg, 999, "LIVE", "acc1"))
        # IDLE -> does not trigger
        self.assertIsNone(tracker.check("p_0", cfg, 1050, "IDLE", "acc1"))
        # None / invalid count -> does not trigger
        self.assertIsNone(tracker.check("p_0", cfg, None, "LIVE", "acc1"))

        # Reaches target while LIVE -> triggers ONCE
        hit = tracker.check("p_0", cfg, 1000, "LIVE", "acc1")
        self.assertIsNotNone(hit)
        self.assertEqual(hit["current_followers"], 1000)
        self.assertEqual(hit["target_followers"], 1000)
        self.assertEqual(hit["unique_id"], "acc1")

        # Subsequent poll with same (@acc1, 1000) -> deduplicated (None)
        self.assertIsNone(tracker.check("p_0", cfg, 1010, "LIVE", "acc1"))

        # Other profile p_1 is independent -> triggers when it reaches its own target
        hit_p1 = tracker.check(
            "p_1",
            {"follower_goal_enabled": True, "follower_goal_target": 500},
            520,
            "WAITING_COOLDOWN",
            "acc2",
        )
        self.assertIsNotNone(hit_p1)
        self.assertEqual(hit_p1["target_followers"], 500)

        # Raising target on p_0 to 2000 -> does not trigger at 1500, triggers at 2000
        cfg_2k = {"follower_goal_enabled": True, "follower_goal_target": 2000}
        self.assertIsNone(tracker.check("p_0", cfg_2k, 1500, "LIVE", "acc1"))
        hit_2k = tracker.check("p_0", cfg_2k, 2005, "LIVE", "acc1")
        self.assertIsNotNone(hit_2k)
        self.assertEqual(hit_2k["target_followers"], 2000)

        # Switching account on p_0 -> triggers for new account
        hit_new_acc = tracker.check("p_0", cfg, 1005, "LIVE", "acc3")
        self.assertIsNotNone(hit_new_acc)
        self.assertEqual(hit_new_acc["unique_id"], "acc3")

        # Explicit clear_profile resets dedup
        tracker.clear_profile("p_0")
        self.assertIsNotNone(tracker.check("p_0", cfg, 1005, "LIVE", "acc3"))

    def test_hook_engine_paused_goal_and_stop_follower_goal_command(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const vm = require('vm');
        const core = require(process.argv[1]);

        let live = true;
        let stopCalls = 0;
        let startCalls = 0;
        const events = [];
        const engine = new core.AutoRestartEngine({
            config: { enabled: true, cooldown_min_sec: 10, scheduled_restart_enabled: true },
            isLiveFn: () => live,
            stopLiveFn: () => { stopCalls++; live = false; },
            startLiveFn: () => { startCalls++; },
            onLogEvent: (t, m, ex) => events.push({ t, m, ex }),
            onStateChange: () => {}
        });
        engine.syncLiveStatus(true);
        assert.strictEqual(engine.state, 'LIVE');

        // Trigger follower goal stop
        engine.triggerGoalStop('Đạt mục tiêu 1,000 follow (@demo)', { current_followers: 1005, target_followers: 1000 });
        assert.strictEqual(engine.state, 'PAUSED_GOAL');
        assert.strictEqual(stopCalls, 1, 'Expected stopLiveFn called once');
        assert.strictEqual(startCalls, 0, 'Must never restart after follower goal stop');
        assert(events.some((e) => e.t === 'FOLLOWER_GOAL_REACHED'), 'Expected FOLLOWER_GOAL_REACHED log event');

        // syncLiveStatus(false) and triggerRestriction() must NOT escape PAUSED_GOAL or restart!
        engine.syncLiveStatus(false);
        assert.strictEqual(engine.state, 'PAUSED_GOAL');
        const trigRes = engine.triggerRestriction('late_restriction', false);
        assert.strictEqual(trigRes, false);
        assert.strictEqual(engine.state, 'PAUSED_GOAL');

        // resetBreaker() unlocks PAUSED_GOAL cleanly
        engine.resetBreaker();
        assert.strictEqual(engine.state, 'IDLE');

        // Also check STOP_FOLLOWER_GOAL command wiring in Main World script
        const src = fs.readFileSync(process.argv[1], 'utf8');
        assert(src.includes("cmd === 'STOP_FOLLOWER_GOAL'"), 'Expected STOP_FOLLOWER_GOAL handler in Main World');
        assert(src.includes('PAUSED_GOAL'), 'Expected PAUSED_GOAL status handling in Main World');
        console.log('FOLLOWER_GOAL_JS_OK');
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("FOLLOWER_GOAL_JS_OK", res.stdout)

    def test_gui_and_multi_profile_wire_follower_goal(self):
        repo = Path(__file__).resolve().parent.parent
        gui_src = (repo / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        mp_src = (repo / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")

        self.assertIn("PAUSED_GOAL", gui_src)
        self.assertIn("var_follower_goal_enabled", gui_src)
        self.assertIn("var_follower_goal_target", gui_src)

        sw_start = gui_src.index("def _switch_active_profile(")
        sw_end = gui_src.index("def _on_edit_active_profile_click(", sw_start)
        sw_body = gui_src[sw_start:sw_end]
        self.assertIn("var_follower_goal_enabled", sw_body)
        self.assertIn("var_follower_goal_target", sw_body)

        self.assertIn("STOP_FOLLOWER_GOAL", mp_src)
        self.assertIn("FollowerGoalTracker", mp_src)


if __name__ == "__main__":
    unittest.main()
