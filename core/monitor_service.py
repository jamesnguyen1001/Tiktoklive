import json
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from core.manager_core import (
    append_event_log,
    atomic_write_json,
    check_hook_status,
    install_hook_to_preload,
    is_hook_up_to_date,
    safe_read_json,
)

_CAPTCHA_LOG_RE = re.compile(
    r"(captcha_required|captcha_verify|secsdk[-_]?captcha|bdturing|verify_event|verify_center|"
    r"captcha.{0,40}(show|trigger|popup|challenge|punish|required|open)|"
    r"(show|trigger|popup|challenge|punish|required|open).{0,40}captcha)",
    re.IGNORECASE,
)


def parse_renderer_log_line(line: str) -> dict[str, Any] | None:
    if not line:
        return None
    if _CAPTCHA_LOG_RE.search(line):
        return {"event": "CAPTCHA_DETECTED", "raw": line.strip(), "counts": {}}
    if "[im],{" in line:
        idx = line.find("[im],{")
        json_part = line[idx + 5 :].strip()
        try:
            data = json.loads(json_part)
        except json.JSONDecodeError:
            data = {}
        if "WebcastAccessRecallMessage" in data or "WebcastAccessRecallMessage" in line:
            return {"event": "ACCESS_RECALL", "raw": line.strip(), "counts": data}
        if "WebcastPerceptionMessage" in data or "WebcastPerceptionMessage" in line:
            return {"event": "PERCEPTION_MESSAGE", "raw": line.strip(), "counts": data}
    if "【viewer limit】msg perception" in line:
        return {"event": "PERCEPTION_MESSAGE", "raw": line.strip(), "counts": {}}
    return None


def send_telegram_alert(
    bot_token: str,
    chat_id: str,
    machine_name: str,
    title: str,
    message: str,
    timeout: int = 6,
) -> dict[str, Any]:
    bot_token = (bot_token or "").strip()
    chat_id = (chat_id or "").strip()
    if not bot_token or not chat_id:
        return {"success": False, "error": "Chưa cấu hình Telegram Bot Token hoặc Chat ID"}
    text = f"🚨 *[{machine_name or 'PC-LIVE'}] {title}*\n{message}"
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = urllib.parse.urlencode(
        {"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}
    ).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=payload, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
            return {"success": bool(body.get("ok")), "response": body}
    except Exception as e:
        return {"success": False, "error": str(e)}


_CMD_LOCKS_GUARD = threading.Lock()
_CMD_LOCKS: dict[str, threading.Lock] = {}


def _get_cmd_lock(ipc_dir: Path) -> threading.Lock:
    key = str(Path(ipc_dir).resolve())
    with _CMD_LOCKS_GUARD:
        lock = _CMD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _CMD_LOCKS[key] = lock
        return lock


def _extract_existing_cmd_queue(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, dict):
        return []
    q = raw.get("queue")
    if isinstance(q, list):
        return [dict(item) for item in q if isinstance(item, dict) and item.get("cmd")]
    if raw.get("cmd"):
        return [{k: v for k, v in raw.items() if k != "queue"}]
    return []


class LogWatcher:
    """
    Layer 3 External Monitor:
    - Tails the latest `LS-renderer.*.log` file in `%APPDATA%\\TikTok LIVE Studio\\logs`.
    - Verifies Hook heartbeat (`last_updated_ts` in `state.json`).
    - If `WebcastPerceptionMessage` appears in log and Hook has not entered `STOPPING` / `WAITING_COOLDOWN`
      within 3 seconds, issues fallback `TRIGGER_RESTART` command via `commands.json`.
    - Dispatches Telegram alerts when Hook enters `PAUSED_FATAL` or `PAUSED_BREAKER`.
    """

    def __init__(
        self,
        ipc_dir: Path,
        logs_dir: Path,
        hook_js_path: Path | None = None,
        discover_fn: Callable[[], list[Path]] | None = None,
        rescan_interval_sec: float = 30.0,
        async_alerts: bool = True,
        profile_label: str = "",
    ):
        self.ipc_dir = Path(ipc_dir)
        self.logs_dir = Path(logs_dir)
        self.profile_label = str(profile_label or "")
        self.hook_js_path = Path(hook_js_path) if hook_js_path else None
        self.discover_fn = discover_fn
        self.rescan_interval_sec = float(rescan_interval_sec)
        self.async_alerts = bool(async_alerts)
        self._current_log_file: Path | None = None
        self._file_offset: int = 0
        self._pending_log_perception_ts: float = 0.0
        self._last_consumed_ignored_ts: int = 0
        self._last_alerted_state: str = ""
        self._last_alerted_captcha_win_ts: int = 0
        self._last_alerted_restriction_ts: int = 0
        self._last_alerted_log_captcha_ts: float = 0.0
        self._last_rescan_ts: float = 0.0
        self._cached_preloads: list[Path] = []
        self._admin_needed_preloads: set[str] = set()

    def _sender_label(self, config: dict[str, Any], state: dict[str, Any] | None = None) -> str:
        machine = str(config.get("machine_name") or "PC-LIVE").strip() or "PC-LIVE"
        parts = [machine]
        if self.profile_label:
            parts.append(self.profile_label)
        if isinstance(state, dict):
            ch = state.get("channel_info")
            if isinstance(ch, dict):
                uid = str(ch.get("unique_id") or "").strip().lstrip("@")
                if uid:
                    parts.append(f"@{uid}")
        return " | ".join(parts)

    def _dispatch_telegram_alert(
        self, token: str, chat_id: str, machine: str, title: str, message: str
    ) -> None:
        if not token or not chat_id:
            return
        if self.async_alerts:
            threading.Thread(
                target=send_telegram_alert,
                args=(token, chat_id, machine, title, message),
                daemon=True,
            ).start()
        else:
            send_telegram_alert(token, chat_id, machine, title, message)

    def issue_command(self, cmd: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        cmd_obj = {
            "cmd": cmd,
            "ts": int(time.time() * 1000),
            **(payload or {}),
        }
        cmd_path = self.ipc_dir / "commands.json"
        with _get_cmd_lock(self.ipc_dir):
            existing = safe_read_json(cmd_path, default={}) if cmd_path.exists() else {}
            queue = _extract_existing_cmd_queue(existing)
            queue.append(cmd_obj)
            if len(queue) > 20:
                queue = queue[-20:]
            doc = dict(cmd_obj)
            doc["queue"] = queue
            atomic_write_json(cmd_path, doc)
        return cmd_obj

    def _find_latest_renderer_log(self) -> Path | None:
        if not self.logs_dir.exists():
            return None
        candidates = list(self.logs_dir.glob("LS-renderer*.log"))
        if not candidates:
            return None
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return candidates[0]

    def poll_once(self, config: dict[str, Any], preload_files: list[Path] | None = None) -> dict[str, Any]:
        # 1. Auto-Rehook check if enabled (periodically rescan for newly updated TikTok versions)
        if config.get("auto_rehook", True) and self.hook_js_path and self.hook_js_path.exists():
            now_ts = time.time()
            if self.discover_fn and (now_ts - self._last_rescan_ts >= self.rescan_interval_sec):
                self._last_rescan_ts = now_ts
                try:
                    self._cached_preloads = list(self.discover_fn() or [])
                except Exception:
                    pass

            targets: list[Path] = []
            for p in list(preload_files or []) + self._cached_preloads:
                p_obj = Path(p)
                if p_obj not in targets:
                    targets.append(p_obj)

            for pr in targets:
                pr_key = str(pr)
                if pr_key in self._admin_needed_preloads:
                    continue
                if pr.exists() and not is_hook_up_to_date(pr, self.hook_js_path):
                    res = install_hook_to_preload(pr, self.hook_js_path, self.ipc_dir)
                    if res.get("success"):
                        append_event_log(
                            self.ipc_dir,
                            "AUTO_REHOOK",
                            f"Tự động gắn lại Hook cho phiên bản mới: {pr.parent.parent.parent.parent.parent.name}",
                            {},
                        )
                    elif res.get("needs_admin"):
                        self._admin_needed_preloads.add(pr_key)
                        append_event_log(
                            self.ipc_dir,
                            "AUTO_REHOOK_NEEDS_ADMIN",
                            f"Phát hiện phiên bản mới ({pr.parent.parent.parent.parent.parent.name}) cần quyền Admin (UAC) để gắn Hook — hãy bấm 'Kích hoạt / Cập nhật Hook'.",
                            {},
                        )

        # 2. Read current state.json
        state = safe_read_json(self.ipc_dir / "state.json", default={})
        status = state.get("status", "IDLE")
        sender_lbl = self._sender_label(config, state)
        token = str(config.get("telegram_bot_token") or "").strip()
        chat_id = str(config.get("telegram_chat_id") or "").strip()

        # 2b. Dedicated CAPTCHA popup window alert (captcha_window_alert.json)
        cap_win_path = self.ipc_dir / "captcha_window_alert.json"
        if cap_win_path.exists():
            cap_doc = safe_read_json(cap_win_path, default={})
            det_ts = int(cap_doc.get("detected_at") or 0)
            if cap_doc.get("active") and det_ts > self._last_alerted_captcha_win_ts:
                self._last_alerted_captcha_win_ts = det_ts
                reason = str(cap_doc.get("reason") or "Phát hiện cửa sổ Captcha riêng")
                self.issue_command("PAUSE_CAPTCHA", {"reason": reason})
                append_event_log(
                    self.ipc_dir,
                    "CAPTCHA_WINDOW_DETECTED",
                    f"Phát hiện cửa sổ Captcha riêng ({reason}).",
                    {},
                )
                if token and chat_id:
                    self._dispatch_telegram_alert(
                        token,
                        chat_id,
                        sender_lbl,
                        "PHÁT HIỆN CAPTCHA — CẦN XÁC MINH THỦ CÔNG",
                        f"Loại: CỬA SỔ CAPTCHA RIÊNG\nLý do: {reason}\n⚠ Đã tạm dừng Auto-Restart và giữ nguyên cửa sổ Studio.",
                    )

        # 2c. Restriction alert inside state.json (CAPTCHA / FATAL)
        ralert = state.get("restriction_alert")
        if isinstance(ralert, dict) and ralert.get("active"):
            sev = str(ralert.get("severity") or "")
            det_ts = int(ralert.get("detected_at") or 0)
            if sev in ("CAPTCHA", "FATAL") and det_ts > self._last_alerted_restriction_ts:
                self._last_alerted_restriction_ts = det_ts
                reason = str(ralert.get("reason") or "Phát hiện sự cố nghiêm trọng")
                if token and chat_id:
                    title = (
                        "PHÁT HIỆN CAPTCHA — CẦN XÁC MINH THỦ CÔNG"
                        if sev == "CAPTCHA"
                        else "KHÓA QUYỀN LIVE / DỪNG KHẨN CẤP"
                    )
                    self._dispatch_telegram_alert(token, chat_id, sender_lbl, title, f"Loại: {sev}\nLý do: {reason}")

        # 3. Check if state transitioned to PAUSED_BREAKER or PAUSED_FATAL -> send Telegram alert once (non-blocking)
        if status in ("PAUSED_BREAKER", "PAUSED_FATAL") and status != self._last_alerted_state:
            self._last_alerted_state = status
            reason = state.get("last_violation_reason", "Không rõ nguyên nhân")
            if token and chat_id:
                title = "DỪNG KHẨN CẤP (Captcha / Khóa LIVE)" if status == "PAUSED_FATAL" else "CẦU CHÌ NGẮT MẠCH (Tạm dừng bảo vệ)"
                self._dispatch_telegram_alert(token, chat_id, sender_lbl, title, f"Trạng thái: `{status}`\nLý do: {reason}")
        elif status not in ("PAUSED_BREAKER", "PAUSED_FATAL"):
            self._last_alerted_state = ""

        # 4. Tail latest renderer log file
        latest_log = self._find_latest_renderer_log()
        if latest_log is not None:
            if self._current_log_file != latest_log:
                self._current_log_file = latest_log
                try:
                    self._file_offset = latest_log.stat().st_size
                except OSError:
                    self._file_offset = 0
            else:
                try:
                    cur_size = latest_log.stat().st_size
                    if cur_size < self._file_offset:
                        self._file_offset = 0
                    if cur_size > self._file_offset:
                        with open(latest_log, "r", encoding="utf-8", errors="ignore") as f:
                            f.seek(self._file_offset)
                            new_lines = f.readlines()
                            self._file_offset = f.tell()
                        for line in new_lines:
                            parsed = parse_renderer_log_line(line)
                            if not parsed:
                                continue
                            if parsed["event"] == "ACCESS_RECALL":
                                self._pending_log_perception_ts = 0.0
                                reason = "Lớp 3 phát hiện WebcastAccessRecallMessage (Thu hồi quyền LIVE)"
                                self.issue_command("TRIGGER_FATAL", {"reason": reason})
                                append_event_log(
                                    self.ipc_dir,
                                    "LAYER3_ACCESS_RECALL",
                                    "Lớp 3 phát hiện thu hồi quyền LIVE (WebcastAccessRecallMessage) -> Dừng khẩn cấp.",
                                    {},
                                )
                                if self._last_alerted_state != "PAUSED_FATAL":
                                    self._last_alerted_state = "PAUSED_FATAL"
                                    token = config.get("telegram_bot_token", "")
                                    chat_id = config.get("telegram_chat_id", "")
                                    machine = config.get("machine_name", "PC-LIVE")
                                    if token and chat_id:
                                        self._dispatch_telegram_alert(
                                            token,
                                            chat_id,
                                            machine,
                                            "DỪNG KHẨN CẤP (Thu hồi quyền LIVE)",
                                            f"Trạng thái: `PAUSED_FATAL`\nLý do: {reason}",
                                        )
                            elif parsed["event"] == "PERCEPTION_MESSAGE":
                                self._pending_log_perception_ts = time.time()
                except OSError:
                    pass

        # 5. Layer 3 Fallback trigger: if 3.2s passed since log perception and Hook is still in LIVE
        if self._pending_log_perception_ts > 0:
            elapsed = time.time() - self._pending_log_perception_ts
            last_ignored_ts_ms = int(state.get("last_ignored_perception_ts", 0) or 0)
            last_ignored_ts_sec = last_ignored_ts_ms / 1000.0
            if status in ("STOPPING", "WAITING_COOLDOWN", "STARTING", "PAUSED_BREAKER", "PAUSED_FATAL"):
                # Layer 1 or 2 already handled it!
                self._pending_log_perception_ts = 0.0
            elif (
                last_ignored_ts_ms > self._last_consumed_ignored_ts
                and last_ignored_ts_sec >= self._pending_log_perception_ts - 20.0
            ):
                # Layer 1 or 2 already saw and intentionally IGNORED this perception (consume once!)
                self._last_consumed_ignored_ts = last_ignored_ts_ms
                self._pending_log_perception_ts = 0.0
            elif elapsed >= 3.2:
                self._pending_log_perception_ts = 0.0
                if config.get("enabled", True) and status == "LIVE":
                    self.issue_command(
                        "TRIGGER_RESTART",
                        {"reason": "Lớp 3 (File Log phát hiện WebcastPerceptionMessage)"},
                    )
                    append_event_log(
                        self.ipc_dir,
                        "LAYER3_FALLBACK",
                        "Lớp 3 kích hoạt dự phòng từ File Log (WebcastPerceptionMessage).",
                        {},
                    )

        return state


class MultiProfileMonitor:
    """Coordinates LogWatcher instances across Studio Gốc + all cloned profiles + auto-rehook."""

    def __init__(self, hook_js_path: Path | None = None) -> None:
        self.hook_js_path = Path(hook_js_path) if hook_js_path else None
        self._watchers: dict[str, LogWatcher] = {}

    def get_watcher(self, key: str, label: str, ipc_dir: Path, logs_dir: Path) -> LogWatcher:
        w = self._watchers.get(key)
        if w is None or Path(w.ipc_dir) != Path(ipc_dir):
            w = LogWatcher(
                ipc_dir=Path(ipc_dir),
                logs_dir=Path(logs_dir),
                hook_js_path=None,  # Rehook handled centrally via check_auto_rehook
                profile_label=label,
            )
            self._watchers[key] = w
        else:
            w.profile_label = label
        return w

    def check_auto_rehook(self, enabled: bool, preload_files: list[Path]) -> list[str]:
        if not enabled or not self.hook_js_path or not self.hook_js_path.exists():
            return []
        rehooked: list[str] = []
        for pr in preload_files:
            p = Path(pr)
            if p.exists() and not is_hook_up_to_date(p, self.hook_js_path):
                res = install_hook_to_preload(p, self.hook_js_path)
                if res.get("success"):
                    rehooked.append(str(p))
        return rehooked
