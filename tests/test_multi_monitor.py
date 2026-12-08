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


if __name__ == "__main__":
    unittest.main()
