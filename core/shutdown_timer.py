"""Per-profile scheduled shutdown timer logic."""

from __future__ import annotations

import datetime as dt
import re
import time

WARN_BEFORE_S = 60


def parse_when(text: str, now: float | None = None) -> float | None:
    """Parse user-entered shutdown time into a UNIX timestamp.

    Supported formats:
    - Minutes: "90", "90p", "90 phút", "45m"
    - Hours + minutes duration: "2h", "1h30", "1g30", "1h 30p"
    - Clock time: "22:30", "7:05" (if already passed today -> tomorrow)
    """
    raw = (text or "").strip().lower()
    if not raw:
        return None
    base = float(time.time() if now is None else now)

    # Clock time HH:MM
    m = re.fullmatch(r"(\d{1,2})\s*:\s*(\d{1,2})", raw)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            now_dt = dt.datetime.fromtimestamp(base)
            target = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if target.timestamp() <= base:
                target += dt.timedelta(days=1)
            return target.timestamp()
        return None

    # Pure integer -> minutes
    if re.fullmatch(r"\d+", raw):
        mins = int(raw)
        return base + mins * 60 if mins > 0 else None

    # Minutes with unit
    m = re.fullmatch(r"(\d+)\s*(p|ph|phút|phut|m|min)", raw)
    if m:
        mins = int(m.group(1))
        return base + mins * 60 if mins > 0 else None

    # Hours (+ optional minutes)
    m = re.fullmatch(r"(\d+)\s*(h|g|giờ|gio)\s*(?:(\d+)\s*(?:p|ph|phút|phut|m)?)?", raw)
    if m:
        hours = int(m.group(1))
        mins = int(m.group(3)) if m.group(3) else 0
        total_sec = hours * 3600 + mins * 60
        return base + total_sec if total_sec > 0 else None

    return None


def format_remaining(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    hours, rem = divmod(sec, 3600)
    mins, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h{mins:02d}p"
    if mins > 0:
        return f"{mins}p{secs:02d}s"
    return f"{secs}s"


class ShutdownTimers:
    """In-memory map of profile_id -> shutdown UNIX timestamp."""

    def __init__(self) -> None:
        self._deadlines: dict[int, float] = {}
        self._warned: set[int] = set()

    def set(self, p_id: int, deadline: float) -> None:
        self._deadlines[p_id] = float(deadline)
        self._warned.discard(p_id)

    def cancel(self, p_id: int) -> None:
        self._deadlines.pop(p_id, None)
        self._warned.discard(p_id)

    def get(self, p_id: int) -> float | None:
        return self._deadlines.get(p_id)

    def remaining(self, p_id: int, now: float | None = None) -> float | None:
        dl = self._deadlines.get(p_id)
        if dl is None:
            return None
        cur = float(time.time() if now is None else now)
        return max(0.0, dl - cur)

    def active_ids(self) -> list[int]:
        return list(self._deadlines.keys())

    def pop_due(self, now: float | None = None) -> list[int]:
        cur = float(time.time() if now is None else now)
        due = [pid for pid, dl in list(self._deadlines.items()) if dl <= cur]
        for pid in due:
            self._deadlines.pop(pid, None)
            self._warned.discard(pid)
        return due

    def pop_warn(self, now: float | None = None) -> list[int]:
        cur = float(time.time() if now is None else now)
        to_warn: list[int] = []
        for pid, dl in list(self._deadlines.items()):
            rem = dl - cur
            if 0 < rem <= WARN_BEFORE_S and pid not in self._warned:
                self._warned.add(pid)
                to_warn.append(pid)
        return to_warn
