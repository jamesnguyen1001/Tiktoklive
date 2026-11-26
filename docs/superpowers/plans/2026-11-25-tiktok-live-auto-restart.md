# TikTok LIVE Studio Auto-Restart Tool Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a portable, multi-PC/multi-VM compatible tool that automatically detects TikTok LIVE Studio restriction notifications (`WebcastPerceptionMessage` / unoriginal content warnings) even when minimized, immediately ends the stream, waits a configurable cooldown (30s with optional jitter), and restarts the stream with Circuit Breaker protection and Telegram alerts.

**Architecture:** Two cooperating components communicating via atomic 4-file IPC in `%APPDATA%\TikTok LIVE Studio\auto_restart\`: (1) an Electron preload bootstrap (`servicePreload.js`) that injects a Main-World controller (`auto_restart_hook.js`) into `WIN_MAIN` via `webFrame.executeJavaScript`, managing a 6-state machine (`IDLE`, `LIVE`, `STOPPING`, `WAITING_COOLDOWN`, `STARTING`, `PAUSED_BREAKER`/`PAUSED_FATAL`), 3-group violation classification, hash-independent DOM fallback, and an In-App Floating Pill; and (2) a standalone Python/Tkinter Desktop Control Panel (`tiktok_auto_restart.py`) featuring Universal Path Discovery, UAC elevation, Auto-Rehook across TikTok updates, Layer 3 Log Watcher, and Telegram Bot notifications.

**Tech Stack:** Python 3 (stdlib `tkinter`, `ctypes`, `winreg`, `urllib.request`, `unittest`), Node.js / Electron Vanilla JavaScript (`webFrame`, `fs`, `path`).

**Spec:** `docs/superpowers/specs/2026-11-25-tiktok-live-auto-restart-design.md`

## Global Constraints

- Zero mouse hijacking or screen capture (`pyautogui` is forbidden); must work 100% in background when TikTok LIVE Studio is minimized.
- Never hardcode user-specific paths (`C:\Users\<Username>\...`), version strings (`1.40.2`), or Webpack CSS module hashes (`.living-RfcdOE`).
- Separate 4-file IPC in `%APPDATA%\TikTok LIVE Studio\auto_restart\`: `config.json` (written only by GUI via atomic `.tmp` replace), `state.json` (written only by Hook via atomic `.tmp` replace), `commands.json` (one-way command queue), `events.jsonl` (append-only event log).
- State Machine must protect manual actions: user manually clicking End LIVE transitions `LIVE -> IDLE` and must never trigger an automatic restart.

## Review Focus

- Concurrent file access on Windows (`PermissionError` when GUI reads `state.json` while Hook atomically replaces it): both Python and JS atomic read/write helpers must retry up to 5 times with short backoff before failing.
- Preload script running in multiple Electron windows (`serviceWindow`, `pluginWindow`, `main`): Hook injection must strictly check window identity so only `WIN_MAIN` runs the State Machine and Floating Pill.
- False-positive restriction triggers on recovery notifications (`dialog.scene === 21` or text containing `"đã được khôi phục"` / `"has been restored"`): classifier must return `"IGNORE"`.
- Fatal violations (`punishReason === "captcha"`, `PunishTypeId` in `[1, 4, 76]`, `WebcastAccessRecallMessage` with `scene === "live_studio"`): classifier must return `"FATAL"`, halting restarts (`PAUSED_FATAL`) and firing Telegram alert.
- Circuit Breaker tripping when stream gets restricted repeatedly (> `max_restarts_per_hour` or 3 consecutive short streams < `min_live_duration_sec`): must transition to `PAUSED_BREAKER` and alert user.

---

### Task 1: Universal Path Discovery, 4-File Atomic IPC & Hook Installer Core (`core/manager_core.py`)

**Files:**
- Create: `core/__init__.py`
- Create: `core/manager_core.py`
- Test: `tests/test_manager_core.py`

**Interfaces:**
- Produces:
  - `get_appdata_dir(custom_appdata: str | None = None) -> Path`
  - `get_ipc_dir(appdata_dir: Path | None = None) -> Path`
  - `atomic_write_json(path: Path, data: dict) -> None`
  - `safe_read_json(path: Path, default: dict | None = None) -> dict`
  - `append_event_log(ipc_dir: Path, event_type: str, message: str, extra: dict | None = None) -> dict`
  - `discover_tiktok_studio_paths(extra_search_roots: list[Path] | None = None) -> dict` (returns `{"install_dir": Path | None, "current_version": str | None, "preload_files": list[Path], "exe_path": Path | None, "appdata_dir": Path}`)
  - `check_hook_status(preload_path: Path) -> bool`
  - `install_hook_to_preload(preload_path: Path, hook_js_path: Path) -> dict`
  - `uninstall_hook_from_preload(preload_path: Path) -> dict`

- [ ] **Step 1: Write the failing test in `tests/test_manager_core.py`**

```python
import json
import tempfile
import unittest
from pathlib import Path
from core.manager_core import (
    atomic_write_json,
    safe_read_json,
    append_event_log,
    discover_tiktok_studio_paths,
    check_hook_status,
    install_hook_to_preload,
    uninstall_hook_from_preload,
)

class TestManagerCore(unittest.TestCase):
    def test_atomic_json_and_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.json"
            atomic_write_json(p, {"enabled": True, "cooldown_min_sec": 30})
            self.assertEqual(safe_read_json(p)["cooldown_min_sec"], 30)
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

            unres = uninstall_hook_from_preload(preload)
            self.assertTrue(unres["success"])
            self.assertFalse(check_hook_status(preload))
            self.assertEqual(preload.read_text(encoding="utf-8"), original_code)

if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_manager_core.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'core'`

- [ ] **Step 3: Implement `core/manager_core.py`**

Implement all functions listed in Interfaces, plus `default_config() -> dict` returning the spec's default settings (`enabled: True`, `cooldown_min_sec: 30`, `cooldown_max_sec: 35`, `use_jitter: False`, `filter_mode: "strict_restriction"`, `max_restarts_per_hour: 5`, `min_live_duration_sec: 60`, `telegram_bot_token: ""`, `telegram_chat_id: ""`, `machine_name: os.environ.get("COMPUTERNAME", "PC-LIVE")`), Windows retry loop (5 attempts, 30ms sleep) on `atomic_write_json` and `safe_read_json`, Registry discovery via `winreg`, process discovery, and idempotent marker block `/* === TIKTOK_AUTO_RESTART_HOOK_START === */` ... `/* === TIKTOK_AUTO_RESTART_HOOK_END === */`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests/test_manager_core.py -v`
Expected: PASS

---

### Task 2: Electron Main-World Auto-Restart Hook & State Machine (`hook/auto_restart_hook.js`)

**Files:**
- Create: `hook/auto_restart_hook.js`
- Test: `tests/test_hook_logic.py`

**Interfaces:**
- Consumes: 4-file IPC directory `%APPDATA%\TikTok LIVE Studio\auto_restart\` (`config.json`, `state.json`, `commands.json`, `events.jsonl`)
- Produces:
  - Node/Browser dual-export module (`module.exports` when required in Node test runner, and self-initializing preload/Main-World controller when loaded inside Electron):
    - `classifyPerceptionPayload(payload, filterMode)` -> returns `{ category: "IGNORE" | "RESTART" | "FATAL", reason: string }`
    - `classifyDomText(text, filterMode)` -> returns `{ category: "IGNORE" | "RESTART" | "FATAL", reason: string }`
    - `AutoRestartEngine` class implementing the 6-state machine (`IDLE`, `LIVE`, `STOPPING`, `WAITING_COOLDOWN`, `STARTING`, `PAUSED_BREAKER`, `PAUSED_FATAL`), Circuit Breaker (`max_restarts_per_hour`, 3 consecutive short streams < `min_live_duration_sec`), Cooldown with Jitter (`cooldown_min_sec`..`cooldown_max_sec`), manual End LIVE protection, hash-independent DOM selectors (`[class*="living-"]`, `[class*="live-btn-duration-"]`, `[data-testid="main-start-live-button"]`), `PubSub.publishSync('MAIN_PROCESS.STOP_STREAM')` / `PubSub.publishSync('MAIN_PROCESS.START_STREAM')`, and In-App Floating Pill UI.

- [ ] **Step 1: Write the failing test in `tests/test_hook_logic.py` (executes `hook/auto_restart_hook.js` via Node or TikTok LIVE Studio's bundled Electron Node)**

```python
import json
import subprocess
import unittest
from pathlib import Path

class TestHookLogic(unittest.TestCase):
    def test_classifier_and_state_machine_in_js(self):
        script = r"""
        const hook = require('./hook/auto_restart_hook.js');
        // 1. Recovery scene 21 -> IGNORE
        const r1 = hook.classifyPerceptionPayload({
            punishInfo: { punishTypeId: 70, punishReason: 'unoriginal' },
            dialog: { scene: 21, title: { defaultPattern: 'Phiên LIVE đã được khôi phục' } }
        }, 'strict_restriction');
        if (r1.category !== 'IGNORE') throw new Error('Expected IGNORE for scene 21, got ' + JSON.stringify(r1));

        // 2. Unoriginal content / Viewer limit (PunishTypeId 70 or 3) -> RESTART
        const r2 = hook.classifyPerceptionPayload({
            punishInfo: { punishTypeId: 70, punishType: 'viewer_limit', punishReason: 'unoriginal_content' },
            dialog: { scene: 1, title: { defaultPattern: 'Phiên LIVE đã bị hạn chế hiển thị' } }
        }, 'strict_restriction');
        if (r2.category !== 'RESTART') throw new Error('Expected RESTART for viewer limit, got ' + JSON.stringify(r2));

        // 3. Captcha or Room Ban -> FATAL
        const r3 = hook.classifyPerceptionPayload({
            punishInfo: { punishTypeId: 1, punishReason: 'captcha' },
            dialog: { scene: 0 }
        }, 'strict_restriction');
        if (r3.category !== 'FATAL') throw new Error('Expected FATAL for captcha, got ' + JSON.stringify(r3));

        // 4. DOM Text classification
        const d1 = hook.classifyDomText('Phiên LIVE của bạn không đủ điều kiện để được đề xuất và bị hạn chế trong kết quả tìm kiếm do phiên LIVE chứa nội dung sao chép hoặc không phải nguyên tác.', 'strict_restriction');
        if (d1.category !== 'RESTART') throw new Error('Expected RESTART for unoriginal Vietnamese text');

        const d2 = hook.classifyDomText('Khả năng hiển thị phiên LIVE của bạn đã được khôi phục sau khi thời gian hạn chế kết thúc.', 'strict_restriction');
        if (d2.category !== 'IGNORE') throw new Error('Expected IGNORE for restored Vietnamese text');

        console.log('ALL_JS_TESTS_PASSED');
        """
        # Run with node or Electron executable in node mode
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn("ALL_JS_TESTS_PASSED", res.stdout, f"JS test failed: {res.stderr}")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_hook_logic.py -v`
Expected: FAIL with `Cannot find module './hook/auto_restart_hook.js'`

- [ ] **Step 3: Implement `hook/auto_restart_hook.js`**

Implement:
- `classifyPerceptionPayload(payload, filterMode)` and `classifyDomText(text, filterMode)` covering all 3 groups (IGNORE, RESTART, FATAL).
- `AutoRestartEngine` state machine (`IDLE`, `LIVE`, `STOPPING`, `WAITING_COOLDOWN`, `STARTING`, `PAUSED_BREAKER`, `PAUSED_FATAL`), Circuit Breaker, Jitter calculation (exact `cooldown_min_sec` when `use_jitter === false`, random integer in `[cooldown_min_sec, cooldown_max_sec]` when `use_jitter === true`), manual stop protection, and retry up to 3 times on start failure.
- Preload bootstrap that detects main renderer window (`WIN_MAIN` — checking `--windowInjectedParams` or main window URL/title, excluding `serviceWindow`, `pluginWindow`, `liveChatFloat`, etc.), bridges 4-file IPC (`config.json`, `state.json`, `commands.json`, `events.jsonl`) via `window.postMessage`, and injects the Main-World controller + Floating Pill via `webFrame.executeJavaScript`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests/test_hook_logic.py -v`
Expected: PASS

---

### Task 3: Layer 3 Log Watcher, Telegram Notifier & Desktop GUI (`tiktok_auto_restart.py` & `Chay_Tool_Auto_Restart.bat`)

**Files:**
- Create: `core/monitor_service.py`
- Create: `tiktok_auto_restart.py`
- Create: `Chay_Tool_Auto_Restart.bat`
- Test: `tests/test_monitor_service.py`

**Interfaces:**
- Consumes: `core/manager_core.py`
- Produces:
  - `LogWatcher` in `core/monitor_service.py`: tails `LS-renderer.YYYY-MM-DD.log` for `[im],{..."WebcastPerceptionMessage":...}` and `WebcastAccessRecallMessage`, checks `state.json` heartbeat, sends fallback `TRIGGER_RESTART` to `commands.json` if Hook state is still `LIVE` 3 seconds after a log restriction event, and sends Telegram messages via `send_telegram_alert(bot_token, chat_id, machine_name, title, message)`.
  - `tiktok_auto_restart.py`: Full Vietnamese Tkinter GUI + CLI flags (`--install-hook-elevated`, `--uninstall-hook-elevated`, `--self-test`).

- [ ] **Step 1: Write the failing test in `tests/test_monitor_service.py`**

```python
import tempfile
import unittest
from pathlib import Path
from core.monitor_service import parse_renderer_log_line, LogWatcher
from core.manager_core import atomic_write_json, safe_read_json

class TestMonitorService(unittest.TestCase):
    def test_parse_renderer_log_line(self):
        line1 = '[2026-11-25T12:42:31.048] [INFO] renderer - [info](renderer.serviceWindow) [im],{"WebcastRoomUserSeqMessage":26,"WebcastPerceptionMessage":1}'
        ev1 = parse_renderer_log_line(line1)
        self.assertIsNotNone(ev1)
        self.assertEqual(ev1["event"], "PERCEPTION_MESSAGE")

        line2 = '[2026-11-25T14:44:43.615] [INFO] renderer - [info](renderer.serviceWindow) [im],{"WebcastAccessRecallMessage":1,"WebcastPerceptionMessage":1}'
        ev2 = parse_renderer_log_line(line2)
        self.assertEqual(ev2["event"], "ACCESS_RECALL")

        line3 = '[2026-11-25T18:32:21.720] [INFO] renderer - [info](renderer.serviceWindow) [im],{"WebcastRoomUserSeqMessage":1}'
        self.assertIsNone(parse_renderer_log_line(line3))

    def test_log_watcher_fallback_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            ipc_dir = Path(tmp) / "ipc"
            logs_dir = Path(tmp) / "logs"
            ipc_dir.mkdir()
            logs_dir.mkdir()
            atomic_write_json(ipc_dir / "state.json", {"status": "LIVE", "is_live": True, "last_updated_ts": 9999999999999})
            watcher = LogWatcher(ipc_dir=ipc_dir, logs_dir=logs_dir)
            cmd = watcher.issue_command("TEST_RESTART", {"reason": "Manual test"})
            self.assertEqual(safe_read_json(ipc_dir / "commands.json")["cmd"], "TEST_RESTART")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_monitor_service.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'core.monitor_service'`

- [ ] **Step 3: Implement `core/monitor_service.py`, `tiktok_auto_restart.py`, and `Chay_Tool_Auto_Restart.bat`**

Implement:
- `core/monitor_service.py` with `parse_renderer_log_line`, `send_telegram_alert`, and `LogWatcher` (with Auto-Rehook check on version folder changes and heartbeat check).
- `tiktok_auto_restart.py` with full Vietnamese GUI:
  - Path detection status & manual folder picker
  - 1-click **"Kích hoạt Hook Tự Động"** (with automatic UAC elevation if `C:\Program Files\...` is read-only) & **"Khôi phục Gốc (Gỡ Hook)"**
  - **"Khởi động lại TikTok LIVE Studio"** button when Hook was just installed on an already-running instance
  - Cooldown config (`30` giây mặc định, tùy chọn bật Random Jitter `30–40s`), Circuit Breaker config (`5 lần / giờ`), Chế độ lọc vi phạm, và cài đặt **Telegram Bot** (kèm nút Test gửi Telegram)
  - Nút **"Test Tắt & Phát lại Ngay (Nghỉ 30s)"**, **"Hủy Đếm Ngược"**, **"Reset Cầu Chì"**
  - Bảng trạng thái thời gian thực (Trạng thái State Machine, Đồng hồ đếm ngược, Số lần phát lại, Nhịp tim Hook) & Nhật ký sự kiện.
- `Chay_Tool_Auto_Restart.bat` for 1-click startup on any Windows PC/VM.

- [ ] **Step 4: Run full test suite to verify all tests pass**

Run: `python -m unittest discover -s tests -v`
Expected: PASS
