"""Multi-profile Fleet Operations helpers for TikTok LIVE Studio.

Zero third-party dependencies (Python 3 stdlib only).
Provides:
- Single-pass per-profile RAM (MB) & PID aggregation
- RamWatchdogTracker (safe idle/cooldown recycle + critical OOM ceiling + cooldown)
- AutoMinimizeTracker (minimize Studio window once per LIVE session after settle delay)
- Staggered batch LIVE runner with cooperative cancellation
- Selective config preset merger that preserves per-profile media folders by default
"""

from __future__ import annotations

import copy
import os
import threading
import time
from typing import Any, Callable, Iterable


def _norm_path_lower(p: Any) -> str:
    if not p:
        return ""
    try:
        return os.path.normcase(os.path.abspath(str(p))).lower()
    except Exception:
        return str(p).lower()


def _is_studio_proc_name(name: str) -> bool:
    nl = (name or "").lower()
    return (
        "tiktok live studio" in nl
        or "tiktok_live_studio" in nl
        or "tiktoklivestudio" in nl
    )


def aggregate_studio_processes(
    procs: Iterable[dict[str, Any]],
    profiles: Iterable[Any],
) -> tuple[bool, set[int], dict[int, float], dict[int, set[int]]]:
    """Aggregate OS studio process list into per-profile running state, total RAM (MB), and PIDs.

    Returns (orig_running, running_profile_ids, profile_ram_mb, profile_pids).
    Profile ID 0 represents the default original TikTok LIVE Studio instance.
    """
    orig_running = False
    running_ids: set[int] = set()
    ram_bytes: dict[int, int] = {}
    pid_map: dict[int, set[int]] = {}

    profile_matchers = [
        (
            int(p.id),
            str(getattr(p, "cloned_exe_name", "") or "").lower(),
            _norm_path_lower(getattr(p, "user_data_dir", "")),
        )
        for p in profiles
    ]

    for proc_info in procs:
        if not isinstance(proc_info, dict):
            continue
        name_l = str(proc_info.get("name") or "").lower()
        cmd_l = str(proc_info.get("cmdline") or "").lower()
        if not _is_studio_proc_name(name_l):
            continue

        try:
            pid_val = int(proc_info.get("pid") or 0)
        except (TypeError, ValueError):
            pid_val = 0
        try:
            ws_bytes = max(0, int(proc_info.get("working_set_bytes") or 0))
        except (TypeError, ValueError):
            ws_bytes = 0

        matched_pid: int | None = None
        for p_id, cloned_l, udir_l in profile_matchers:
            if (cloned_l and name_l == cloned_l) or (udir_l and udir_l in cmd_l):
                matched_pid = p_id
                running_ids.add(p_id)
                break

        if matched_pid is None and "tiktok_profile_" not in name_l and "tiktok_profile_" not in cmd_l:
            matched_pid = 0
            orig_running = True

        if matched_pid is not None:
            ram_bytes[matched_pid] = ram_bytes.get(matched_pid, 0) + ws_bytes
            if pid_val > 0:
                pid_map.setdefault(matched_pid, set()).add(pid_val)

    profile_ram_mb = {k: round(v / (1024.0 * 1024.0), 1) for k, v in ram_bytes.items()}
    return orig_running, running_ids, profile_ram_mb, pid_map


class RamWatchdogTracker:
    """Monitors per-profile Electron RAM usage and recommends safe or critical app recycles."""

    SAFE_RECYCLE_STATES = {"IDLE", "WAITING_COOLDOWN", "STOPPING"}
    BLOCKED_STATES = {"PAUSED_GOAL", "PAUSED_FATAL", "PAUSED_BREAKER", "STARTING"}

    def __init__(self, cooldown_sec: float = 1800.0, critical_multiplier: float = 1.35) -> None:
        self.cooldown_sec = max(60.0, float(cooldown_sec))
        self.critical_multiplier = max(1.15, float(critical_multiplier))
        self._last_recycle_ts: dict[int, float] = {}

    def reset(self, profile_id: int) -> None:
        self._last_recycle_ts.pop(int(profile_id), None)

    def evaluate(
        self,
        profile_id: int,
        ram_mb: float,
        status: str,
        enabled: bool,
        limit_mb: int = 2500,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        if not enabled:
            return None
        try:
            ram_val = float(ram_mb or 0.0)
            lim_val = max(800, int(limit_mb or 2500))
        except (TypeError, ValueError):
            return None
        if ram_val < lim_val:
            return None

        st = str(status or "IDLE").upper()
        if st in self.BLOCKED_STATES:
            return None

        ts = time.time() if now is None else float(now)
        pid = int(profile_id)
        last_ts = self._last_recycle_ts.get(pid, 0.0)
        if last_ts > 0.0 and (ts - last_ts) < self.cooldown_sec:
            return None

        crit_limit = lim_val * self.critical_multiplier
        is_critical = ram_val >= crit_limit

        if st == "LIVE":
            if not is_critical:
                return None
        elif st not in self.SAFE_RECYCLE_STATES:
            if not is_critical:
                return None

        self._last_recycle_ts[pid] = ts
        return {
            "action": "recycle",
            "profile_id": pid,
            "critical": is_critical,
            "ram_mb": round(ram_val, 1),
            "limit_mb": lim_val,
            "status": st,
        }


class AutoMinimizeTracker:
    """Fires minimize once per continuous LIVE session after delay_sec."""

    def __init__(self, delay_sec: float = 5.0) -> None:
        self.delay_sec = max(0.0, float(delay_sec))
        self._live_since: dict[int, float] = {}
        self._minimized_session: set[int] = set()

    def reset(self, profile_id: int) -> None:
        pid = int(profile_id)
        self._live_since.pop(pid, None)
        self._minimized_session.discard(pid)

    def evaluate(
        self,
        profile_id: int,
        is_live: bool,
        enabled: bool,
        now: float | None = None,
    ) -> bool:
        pid = int(profile_id)
        if not is_live:
            self._live_since.pop(pid, None)
            self._minimized_session.discard(pid)
            return False

        if not enabled:
            return False

        if pid in self._minimized_session:
            return False

        ts = time.time() if now is None else float(now)
        since = self._live_since.get(pid)
        if since is None:
            self._live_since[pid] = ts
            if self.delay_sec <= 0.0:
                self._minimized_session.add(pid)
                return True
            return False

        if (ts - since) >= self.delay_sec:
            self._minimized_session.add(pid)
            return True
        return False


def run_staggered_batch_live(
    profile_ids: list[int],
    start_one_fn: Callable[[int], tuple[bool, str]],
    stagger_sec: float = 15.0,
    cancel_event: threading.Event | None = None,
    sleep_fn: Callable[[float], Any] = time.sleep,
    on_progress: Callable[[int, int, int, bool, str], Any] | None = None,
) -> list[tuple[int, bool, str]]:
    """Sequentially start LIVE across profiles with a stagger delay and cooperative cancellation."""
    results: list[tuple[int, bool, str]] = []
    total = len(profile_ids)
    delay = max(0.0, float(stagger_sec))

    for idx, pid in enumerate(profile_ids):
        if cancel_event is not None and cancel_event.is_set():
            break
        ok, msg = start_one_fn(pid)
        results.append((pid, ok, msg))
        if on_progress is not None:
            try:
                on_progress(idx + 1, total, pid, ok, msg)
            except Exception:
                pass
        if idx < total - 1 and delay > 0.0:
            rem = delay
            while rem > 0.0:
                if cancel_event is not None and cancel_event.is_set():
                    return results
                chunk = min(0.5, rem)
                sleep_fn(chunk)
                rem -= chunk
    return results


CORE_SYNC_KEYS: tuple[str, ...] = (
    "enabled",
    "cooldown_min_sec",
    "cooldown_max_sec",
    "use_jitter",
    "filter_mode",
    "max_restarts_per_hour",
    "min_live_duration_sec",
    "min_stream_duration_sec",
    "consecutive_short_limit",
    "dom_grace_sec",
    "video_rotation_enabled",
    "video_switch_on_end_enabled",
    "video_periodic_switch_enabled",
    "video_periodic_interval_min",
    "scheduled_restart_enabled",
    "scheduled_restart_min_min",
    "scheduled_restart_max_min",
    "disable_allow_gifts_before_live",
    "enable_auto_post_before_live",
    "hidden_image_enabled",
    "image_flash_on_viewers_enabled",
    "image_flash_viewer_threshold",
    "image_flash_duration_sec",
    "image_flash_cooldown_min",
    "auto_disable_preview_on_live",
    "optimize_media_hw_decode",
    "auto_minimize_on_live",
    "ram_watchdog_enabled",
    "ram_watchdog_limit_mb",
    "batch_start_stagger_sec",
    "hide_floating_overlay",
    "auto_rehook",
)

CHAT_TITLE_SYNC_KEYS: tuple[str, ...] = (
    "auto_chat_enabled",
    "auto_chat_greeting_enabled",
    "auto_chat_greetings",
    "auto_chat_messages",
    "auto_chat_interval_min_sec",
    "auto_chat_interval_max_sec",
    "auto_chat_human_typing",
    "title_rotation_enabled",
    "live_title_pool",
    "marquee_enabled",
    "marquee_filter_mode",
    "marquee_template",
    "marquee_idle_text",
    "marquee_font_size",
    "marquee_speed_px",
    "marquee_interleave_positive",
)

FOLLOWER_GOAL_SYNC_KEYS: tuple[str, ...] = (
    "follower_goal_enabled",
    "follower_goal_target",
)

MEDIA_DIR_SYNC_KEYS: tuple[str, ...] = (
    "video_library_dir",
    "video_source_name",
    "hidden_image_library_dir",
    "hidden_image_source_name",
)


def merge_profile_config_preset(
    source_cfg: dict[str, Any],
    target_cfg: dict[str, Any],
    *,
    include_core: bool = True,
    include_chat_titles: bool = True,
    include_follower_goal: bool = False,
    include_media_dirs: bool = False,
) -> dict[str, Any]:
    """Return a new config dict merging selected option groups from source_cfg into target_cfg."""
    merged = copy.deepcopy(target_cfg if isinstance(target_cfg, dict) else {})
    src = source_cfg if isinstance(source_cfg, dict) else {}

    groups: list[tuple[str, ...]] = []
    if include_core:
        groups.append(CORE_SYNC_KEYS)
    if include_chat_titles:
        groups.append(CHAT_TITLE_SYNC_KEYS)
    if include_follower_goal:
        groups.append(FOLLOWER_GOAL_SYNC_KEYS)
    if include_media_dirs:
        groups.append(MEDIA_DIR_SYNC_KEYS)

    for keys in groups:
        for k in keys:
            if k in src:
                merged[k] = copy.deepcopy(src[k])
    return merged


def format_ram_mb(ram_mb: float) -> str:
    """Format process RAM (MB) concisely for profile card display."""
    if ram_mb <= 0:
        return ""
    if ram_mb >= 1024.0:
        return f"{ram_mb / 1024.0:.2f} GB"
    return f"{int(round(ram_mb))} MB"
