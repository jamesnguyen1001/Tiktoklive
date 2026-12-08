"""Per-account violation statistics tracker and TikTok log/record parser.

Zero third-party dependencies (Python 3 stdlib only).
Tracks real LIVE violations per @unique_id (persisted across Studio restarts),
excluding proactive scheduled restarts, manual tests, and follower-goal stops.
"""

from __future__ import annotations

import datetime
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from core.channel_info import clean_unique_id
from core.manager_core import atomic_write_json, safe_read_json

VIOLATION_EVENT_TYPES = frozenset(
    {
        "RESTRICTION_DETECTED",
        "CIRCUIT_BREAKER",
        "FATAL_STOP",
        "CAPTCHA_DETECTED",
        "CAPTCHA_WINDOW_DETECTED",
    }
)

_SUSPENDED_30D_RE = re.compile(
    r"LIVE access suspended[^}]{0,220}?progress:\s*(\d+)",
    re.IGNORECASE | re.DOTALL,
)


def parse_tiktok_30d_suspensions_from_logs(logs_dir: Path) -> int | None:
    """Read the latest 30-day LIVE suspension count from TikTok LIVE Studio's LS-renderer log."""
    ld = Path(logs_dir)
    if not ld.exists():
        return None
    candidates = sorted(ld.glob("LS-renderer*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    for log_file in candidates[:2]:
        try:
            text = log_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        matches = _SUSPENDED_30D_RE.findall(text)
        if matches:
            try:
                return int(matches[-1])
            except ValueError:
                pass
    return None


def format_violation_badge(summary: dict[str, Any] | None) -> tuple[str, str]:
    """Return (label_text, hex_color) for compact display on a Profile card."""
    s = summary or {}
    today = int(s.get("today_count") or 0)
    total = int(s.get("total_count") or 0)
    s30 = s.get("tiktok_30d_suspensions")
    rec = s.get("tiktok_record_count")
    s30_int = int(s30) if isinstance(s30, int) and not isinstance(s30, bool) else 0
    rec_int = int(rec) if isinstance(rec, int) and not isinstance(rec, bool) else 0

    if today == 0 and total == 0 and s30_int == 0 and rec_int == 0:
        return "🛡 0 vi phạm", "#00c853"

    parts: list[str] = []
    if total > 0 or today > 0:
        parts.append(f"⚠ Vi phạm: {today} hôm nay (Tổng: {total})")
    else:
        parts.append("⚠ Vi phạm: 0 hôm nay")

    if s30_int > 0:
        parts.append(f"Khóa 30d: {s30_int}")
    if rec_int > 0 and total == 0:
        parts.append(f"Hồ sơ TT: {rec_int}")

    color = "#e53935" if (today >= 2 or s30_int >= 1) else "#fb8c00"
    return " • ".join(parts), color


class ViolationStatsTracker:
    """Thread-safe persistent per-account violation counter."""

    def __init__(self, history_path: Path) -> None:
        self.history_path = Path(history_path)
        self._lock = threading.Lock()
        self._session_start_ms = int(time.time() * 1000)
        self._file_sigs: dict[str, tuple[int, int]] = {}
        self._data: dict[str, Any] = {"channels": {}}
        self._load()

    def _load(self) -> None:
        raw = safe_read_json(self.history_path, default=None)
        if isinstance(raw, dict) and isinstance(raw.get("channels"), dict):
            self._data = raw

    def _save_locked(self) -> None:
        try:
            atomic_write_json(self.history_path, self._data)
        except OSError:
            pass

    def _bucket_key(self, unique_id: str, profile_key: str) -> str:
        uid = clean_unique_id(unique_id).lower()
        return uid if uid else f"profile:{profile_key}"

    def _ensure_bucket_locked(self, key: str) -> dict[str, Any]:
        channels = self._data.setdefault("channels", {})
        bucket = channels.get(key)
        if not isinstance(bucket, dict):
            bucket = {
                "events": [],
                "tiktok_30d_suspensions": None,
                "tiktok_record_count": None,
                "updated_ts": 0,
            }
            channels[key] = bucket
        if not isinstance(bucket.get("events"), list):
            bucket["events"] = []
        return bucket

    def ingest_events_file(
        self,
        events_path: Path,
        profile_key: str,
        active_uid: str = "",
        now_dt: datetime.datetime | None = None,
    ) -> int:
        """Read new real violation events from events.jsonl without double-counting."""
        p = Path(events_path)
        if not p.exists():
            return 0
        try:
            st = p.stat()
            sig = (int(st.st_size), int(st.st_mtime_ns))
        except OSError:
            return 0

        key_path = str(p.resolve())
        with self._lock:
            if self._file_sigs.get(key_path) == sig:
                return 0

        try:
            lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return 0

        added = 0
        clean_active = clean_unique_id(active_uid).lower()
        with self._lock:
            changed = False
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(rec, dict):
                    continue
                ev_type = str(rec.get("type") or "")
                if ev_type not in VIOLATION_EVENT_TYPES:
                    continue
                try:
                    ev_ts = int(rec.get("ts") or 0)
                except (TypeError, ValueError):
                    continue
                if ev_ts <= 0:
                    continue
                extra = rec.get("extra") if isinstance(rec.get("extra"), dict) else {}
                ev_uid = clean_unique_id(extra.get("unique_id", "")).lower()

                if ev_uid:
                    target_key = ev_uid
                elif clean_active and ev_ts >= self._session_start_ms:
                    target_key = clean_active
                else:
                    target_key = f"profile:{profile_key}"

                bucket = self._ensure_bucket_locked(target_key)
                existing_keys = {(int(e.get("ts") or 0), str(e.get("type") or "")) for e in bucket["events"]}
                if (ev_ts, ev_type) in existing_keys:
                    continue
                reason = str(extra.get("reason") or rec.get("message") or "")[:120]
                bucket["events"].append({"ts": ev_ts, "type": ev_type, "reason": reason})
                if len(bucket["events"]) > 500:
                    bucket["events"] = bucket["events"][-500:]
                bucket["updated_ts"] = int((now_dt.timestamp() if now_dt else time.time()) * 1000)
                added += 1
                changed = True

            self._file_sigs[key_path] = sig
            if changed:
                self._save_locked()
        return added

    def update_tiktok_meta(
        self,
        unique_id: str,
        profile_key: str,
        tiktok_30d_suspensions: int | None = None,
        tiktok_record_count: int | None = None,
    ) -> None:
        key = self._bucket_key(unique_id, profile_key)
        with self._lock:
            bucket = self._ensure_bucket_locked(key)
            changed = False
            if tiktok_30d_suspensions is not None and bucket.get("tiktok_30d_suspensions") != int(tiktok_30d_suspensions):
                bucket["tiktok_30d_suspensions"] = int(tiktok_30d_suspensions)
                changed = True
            if tiktok_record_count is not None and bucket.get("tiktok_record_count") != int(tiktok_record_count):
                bucket["tiktok_record_count"] = int(tiktok_record_count)
                changed = True
            if changed:
                bucket["updated_ts"] = int(time.time() * 1000)
                self._save_locked()

    def get_summary(
        self,
        unique_id: str,
        profile_key: str,
        now_dt: datetime.datetime | None = None,
    ) -> dict[str, Any]:
        ref = now_dt or datetime.datetime.now()
        day_start = datetime.datetime(ref.year, ref.month, ref.day, 0, 0, 0)
        day_start_ms = int(day_start.timestamp() * 1000)
        key = self._bucket_key(unique_id, profile_key)
        with self._lock:
            bucket = (self._data.get("channels") or {}).get(key)
            if not isinstance(bucket, dict):
                return {
                    "today_count": 0,
                    "total_count": 0,
                    "tiktok_30d_suspensions": None,
                    "tiktok_record_count": None,
                }
            evs = bucket.get("events") if isinstance(bucket.get("events"), list) else []
            today_cnt = sum(1 for e in evs if int(e.get("ts") or 0) >= day_start_ms)
            return {
                "today_count": today_cnt,
                "total_count": len(evs),
                "tiktok_30d_suspensions": bucket.get("tiktok_30d_suspensions"),
                "tiktok_record_count": bucket.get("tiktok_record_count"),
            }
