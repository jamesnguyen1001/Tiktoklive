"""Per-account daily and 7-day TikTok follower growth tracker.

Zero third-party dependencies (Python 3 stdlib only).
Persists daily start/current follower baselines per @unique_id (keyed by local YYYY-MM-DD)
so gains survive Tool/Studio restarts and reset cleanly at midnight or on manual shift reset.
"""

from __future__ import annotations

import datetime
import threading
import time
from pathlib import Path
from typing import Any

from core.channel_info import clean_unique_id
from core.manager_core import atomic_write_json, safe_read_json

RETENTION_DAYS = 30


def _today_date(today: datetime.date | None = None) -> datetime.date:
    return today if isinstance(today, datetime.date) else datetime.date.today()


def _parse_count(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool) or raw == "":
        return None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return val if val >= 0 else None


def _compact_num(n: int) -> str:
    abs_n = abs(int(n))
    if abs_n >= 1_000_000:
        return f"{abs_n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if abs_n >= 1_000:
        return f"{abs_n / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    return str(abs_n)


def format_follower_delta(delta: int | None) -> str:
    """Format a follower delta as compact signed text (e.g. '+0', '+142', '+1.2K', '-3')."""
    if delta is None or isinstance(delta, bool):
        return ""
    try:
        val = int(delta)
    except (TypeError, ValueError):
        return ""
    sign = "-" if val < 0 else "+"
    return f"{sign}{_compact_num(val)}"


class DailyFollowerTracker:
    """Thread-safe persistent tracker for daily & 7-day follower gains per TikTok account."""

    def __init__(self, history_path: Path) -> None:
        self.history_path = Path(history_path)
        self._lock = threading.Lock()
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

    def _bucket_key(self, unique_id: str, profile_key: str = "") -> str:
        uid = clean_unique_id(unique_id).lower()
        if uid:
            return uid
        pk = str(profile_key or "").strip()
        return f"profile:{pk}" if pk else ""

    def _prune_old_days_locked(self, days: dict[str, Any], ref_date: datetime.date) -> bool:
        cutoff = ref_date - datetime.timedelta(days=RETENTION_DAYS)
        removed = False
        for k in list(days.keys()):
            try:
                dt = datetime.date.fromisoformat(str(k))
            except ValueError:
                days.pop(k, None)
                removed = True
                continue
            if dt < cutoff:
                days.pop(k, None)
                removed = True
        return removed

    def record(
        self,
        unique_id: str,
        follower_count: Any,
        profile_key: str = "",
        profile_name: str = "",
        today: datetime.date | None = None,
    ) -> int | None:
        """Record the latest follower count for a channel and return today's delta."""
        count = _parse_count(follower_count)
        if count is None:
            return None
        key = self._bucket_key(unique_id, profile_key)
        if not key:
            return None

        ref_date = _today_date(today)
        day_key = ref_date.isoformat()
        uid_clean = clean_unique_id(unique_id)
        pname = str(profile_name or "").strip()
        now_ts = int(time.time())

        with self._lock:
            channels = self._data.setdefault("channels", {})
            bucket = channels.get(key)
            changed = False
            if not isinstance(bucket, dict):
                bucket = {"display_id": uid_clean, "profile_name": pname, "days": {}}
                channels[key] = bucket
                changed = True

            if uid_clean and bucket.get("display_id") != uid_clean:
                bucket["display_id"] = uid_clean
                changed = True
            if pname and bucket.get("profile_name") != pname:
                bucket["profile_name"] = pname
                changed = True

            days = bucket.setdefault("days", {})
            if not isinstance(days, dict):
                days = {}
                bucket["days"] = days
                changed = True

            if self._prune_old_days_locked(days, ref_date):
                changed = True

            entry = days.get(day_key)
            if not isinstance(entry, dict) or _parse_count(entry.get("start")) is None:
                entry = {"start": count, "current": count, "updated_ts": now_ts}
                days[day_key] = entry
                changed = True
            else:
                if entry.get("current") != count:
                    entry["current"] = count
                    entry["updated_ts"] = now_ts
                    changed = True

            if changed:
                self._save_locked()

            start_val = int(entry["start"])
            cur_val = int(entry["current"])
            return cur_val - start_val

    def get_today_delta(
        self,
        unique_id: str,
        profile_key: str = "",
        today: datetime.date | None = None,
    ) -> int | None:
        key = self._bucket_key(unique_id, profile_key)
        if not key:
            return None
        day_key = _today_date(today).isoformat()
        with self._lock:
            bucket = (self._data.get("channels") or {}).get(key)
            if not isinstance(bucket, dict):
                return None
            entry = (bucket.get("days") or {}).get(day_key)
            if not isinstance(entry, dict):
                return None
            s = _parse_count(entry.get("start"))
            c = _parse_count(entry.get("current"))
            if s is None or c is None:
                return None
            return c - s

    def get_channel_days(self, unique_id: str, profile_key: str = "") -> dict[str, dict[str, Any]]:
        key = self._bucket_key(unique_id, profile_key)
        if not key:
            return {}
        with self._lock:
            bucket = (self._data.get("channels") or {}).get(key)
            if not isinstance(bucket, dict) or not isinstance(bucket.get("days"), dict):
                return {}
            return {k: dict(v) for k, v in bucket["days"].items() if isinstance(v, dict)}

    def get_fleet_today_total(self, today: datetime.date | None = None) -> tuple[int, int]:
        """Return (sum_of_today_deltas, tracked_channels_today) across all accounts."""
        day_key = _today_date(today).isoformat()
        total = 0
        count = 0
        with self._lock:
            channels = self._data.get("channels") or {}
            for bucket in channels.values():
                if not isinstance(bucket, dict):
                    continue
                entry = (bucket.get("days") or {}).get(day_key)
                if not isinstance(entry, dict):
                    continue
                s = _parse_count(entry.get("start"))
                c = _parse_count(entry.get("current"))
                if s is not None and c is not None:
                    total += c - s
                    count += 1
        return total, count

    def get_summary_rows(self, today: datetime.date | None = None) -> list[dict[str, Any]]:
        """Return per-account rows with current, today, yesterday, and 7-day deltas."""
        ref_date = _today_date(today)
        today_key = ref_date.isoformat()
        yest_key = (ref_date - datetime.timedelta(days=1)).isoformat()
        last7_keys = [(ref_date - datetime.timedelta(days=i)).isoformat() for i in range(7)]

        rows: list[dict[str, Any]] = []
        with self._lock:
            channels = self._data.get("channels") or {}
            for key, bucket in channels.items():
                if not isinstance(bucket, dict):
                    continue
                days = bucket.get("days") if isinstance(bucket.get("days"), dict) else {}
                if not days:
                    continue

                def _day_delta(dk: str) -> int | None:
                    e = days.get(dk)
                    if not isinstance(e, dict):
                        return None
                    s = _parse_count(e.get("start"))
                    c = _parse_count(e.get("current"))
                    return (c - s) if (s is not None and c is not None) else None

                today_delta = _day_delta(today_key)
                yest_delta = _day_delta(yest_key)

                sum_7d = 0
                has_7d = False
                for dk in last7_keys:
                    d = _day_delta(dk)
                    if d is not None:
                        sum_7d += d
                        has_7d = True

                # Latest known current count across recorded days
                latest_day = max(days.keys())
                latest_entry = days.get(latest_day) if isinstance(days.get(latest_day), dict) else {}
                cur_val = _parse_count(latest_entry.get("current")) or 0
                today_entry = days.get(today_key) if isinstance(days.get(today_key), dict) else None
                today_start = _parse_count(today_entry.get("start")) if today_entry else None
                updated_ts = int(latest_entry.get("updated_ts") or 0)

                disp_id = clean_unique_id(bucket.get("display_id", ""))
                pname = str(bucket.get("profile_name") or "").strip()
                label = f"@{disp_id}" if disp_id else (pname or key)

                rows.append(
                    {
                        "key": key,
                        "label": label,
                        "profile_name": pname,
                        "current": cur_val,
                        "today_start": today_start,
                        "today_delta": today_delta,
                        "yesterday_delta": yest_delta,
                        "last_7d_delta": sum_7d if has_7d else None,
                        "days_tracked": len(days),
                        "updated_ts": updated_ts,
                    }
                )

        rows.sort(
            key=lambda r: (
                r["today_delta"] if r["today_delta"] is not None else -10**9,
                r["last_7d_delta"] if r["last_7d_delta"] is not None else -10**9,
                r["current"],
            ),
            reverse=True,
        )
        return rows

    def reset_today_baseline(
        self,
        channel_key: str | None = None,
        today: datetime.date | None = None,
    ) -> int:
        """Set today's start baseline equal to current count (for 1 channel or all channels)."""
        day_key = _today_date(today).isoformat()
        target_key = clean_unique_id(channel_key).lower() if channel_key and not str(channel_key).startswith("profile:") else (str(channel_key).strip() if channel_key else None)
        reset_count = 0
        now_ts = int(time.time())

        with self._lock:
            channels = self._data.get("channels") or {}
            keys = [target_key] if target_key is not None else list(channels.keys())
            for k in keys:
                bucket = channels.get(k)
                if not isinstance(bucket, dict):
                    continue
                days = bucket.get("days")
                if not isinstance(days, dict):
                    continue
                entry = days.get(day_key)
                if not isinstance(entry, dict):
                    continue
                c = _parse_count(entry.get("current"))
                if c is None:
                    continue
                entry["start"] = c
                entry["updated_ts"] = now_ts
                reset_count += 1
            if reset_count > 0:
                self._save_locked()
        return reset_count
