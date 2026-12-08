"""Fetch & cache public TikTok channel stats (followerCount, heartCount) by @unique_id.

Zero third-party dependencies (uses urllib.request).
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def clean_unique_id(raw: str | None) -> str:
    if not raw:
        return ""
    s = str(raw).strip().lstrip("@").strip()
    if not s or " " in s or len(s) > 64:
        return ""
    return s


def channel_url(unique_id: str) -> str:
    uid = clean_unique_id(unique_id)
    return f"https://www.tiktok.com/@{uid}" if uid else ""


def parse_channel_stats_from_html(html: str, fallback_uid: str = "") -> dict[str, Any] | None:
    """Extract {unique_id, nickname, follower_count, heart_count} from TikTok profile HTML."""
    if not html:
        return None
    m = re.search(
        r'<script[^>]*id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
        html,
        re.DOTALL,
    )
    if m:
        try:
            data = json.loads(m.group(1))
            ud = (data.get("__DEFAULT_SCOPE__") or {}).get("webapp.user-detail") or {}
            ui = ud.get("userInfo") or {}
            user = ui.get("user") or {}
            stats = ui.get("stats") or ui.get("statsV2") or {}
            uid = clean_unique_id(user.get("uniqueId") or fallback_uid)
            nickname = str(user.get("nickname") or "")
            fc = stats.get("followerCount")
            hc = stats.get("heartCount", stats.get("heart"))
            if fc is not None or hc is not None:
                return {
                    "unique_id": uid,
                    "nickname": nickname,
                    "follower_count": int(fc) if fc is not None else 0,
                    "heart_count": int(hc) if hc is not None else 0,
                }
        except (ValueError, TypeError, AttributeError):
            pass

    fc_m = re.search(r'"followerCount"\s*:\s*"?(\d+)"?', html)
    hc_m = re.search(r'"heartCount"\s*:\s*"?(\d+)"?', html) or re.search(r'"heart"\s*:\s*"?(\d+)"?', html)
    if fc_m or hc_m:
        return {
            "unique_id": clean_unique_id(fallback_uid),
            "nickname": "",
            "follower_count": int(fc_m.group(1)) if fc_m else 0,
            "heart_count": int(hc_m.group(1)) if hc_m else 0,
        }
    return None


def fetch_tiktok_channel_stats(unique_id: str, timeout: float = 8.0) -> dict[str, Any] | None:
    url = channel_url(unique_id)
    if not url:
        return None
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        return parse_channel_stats_from_html(html, fallback_uid=unique_id)
    except Exception:
        return None


class ChannelStatsCache:
    """Thread-safe TTL cache that fetches TikTok channel stats in background threads."""

    def __init__(self, ttl_seconds: float = 90.0) -> None:
        self.ttl_seconds = float(ttl_seconds)
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._in_flight: set[str] = set()

    def get_cached(self, unique_id: str) -> dict[str, Any] | None:
        key = clean_unique_id(unique_id).lower()
        if not key:
            return None
        with self._lock:
            entry = self._cache.get(key)
            return dict(entry[1]) if entry else None

    def ensure_fresh_async(
        self, unique_id: str, ttl_override: float | None = None
    ) -> dict[str, Any] | None:
        uid = clean_unique_id(unique_id)
        key = uid.lower()
        if not key:
            return None
        ttl = self.ttl_seconds if ttl_override is None else max(10.0, float(ttl_override))
        now = time.time()
        with self._lock:
            entry = self._cache.get(key)
            cached = dict(entry[1]) if entry else None
            if entry and (now - entry[0]) < ttl:
                return cached
            if key not in self._in_flight:
                self._in_flight.add(key)
                threading.Thread(target=self._worker, args=(uid, key), daemon=True).start()
            return cached

    def _worker(self, uid: str, key: str) -> None:
        try:
            stats = fetch_tiktok_channel_stats(uid)
            with self._lock:
                if stats is not None:
                    self._cache[key] = (time.time(), stats)
                elif key not in self._cache:
                    # Short negative cache to avoid hammering
                    self._cache[key] = (time.time() - max(0.0, self.ttl_seconds - 20.0), {"unique_id": uid})
        finally:
            with self._lock:
                self._in_flight.discard(key)


_ACTIVE_GOAL_STATUSES = frozenset({"LIVE", "WAITING_COOLDOWN", "STOPPING", "STARTING"})


def sanitize_follower_target(raw: Any, default: int = 1000) -> int:
    """Parse a positive integer follower target, falling back to default if invalid or <= 0."""
    try:
        cleaned = str(raw).replace(",", "").replace(".", "").replace(" ", "").strip()
        val = int(cleaned)
        return val if val > 0 else int(default)
    except (TypeError, ValueError):
        return int(default)


class FollowerGoalTracker:
    """Per-profile deduplicated evaluator that triggers once when follower_count >= target."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._triggered: dict[str, tuple[str, int]] = {}

    def clear_profile(self, profile_key: str) -> None:
        with self._lock:
            self._triggered.pop(str(profile_key), None)

    def check(
        self,
        profile_key: str,
        config: dict[str, Any] | None,
        current_followers: int | None,
        status: str,
        unique_id: str = "",
    ) -> dict[str, Any] | None:
        if not config or not config.get("follower_goal_enabled"):
            return None
        target = sanitize_follower_target(config.get("follower_goal_target"), default=0)
        if target <= 0:
            return None
        if current_followers is None or isinstance(current_followers, bool):
            return None
        try:
            cur_int = int(current_followers)
        except (TypeError, ValueError):
            return None
        if cur_int < 0 or cur_int < target:
            return None
        if str(status or "").upper() not in _ACTIVE_GOAL_STATUSES:
            return None

        pkey = str(profile_key)
        uid_clean = clean_unique_id(unique_id)
        sig = (uid_clean.lower(), target)
        with self._lock:
            if self._triggered.get(pkey) == sig:
                return None
            self._triggered[pkey] = sig

        return {
            "profile_key": pkey,
            "unique_id": uid_clean,
            "current_followers": cur_int,
            "target_followers": target,
        }
