"""Dark-themed Tkinter/ttk Multi-Profile Master Panel & Dialogs (2-Column Master-Detail).

Zero third-party dependencies (pure tkinter/ttk + core/* stdlib modules).
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from core.channel_info import (
    ChannelStatsCache,
    FollowerGoalTracker,
    channel_url,
    clean_unique_id,
    sanitize_follower_target,
)
from core.clone_manager import CloneManager, StudioProfile, kill_leaked_relaunch_processes
from core.fleet_ops import (
    AutoMinimizeTracker,
    RamWatchdogTracker,
    format_ram_mb,
    merge_profile_config_preset,
    run_staggered_batch_live,
)
from core.follower_stats import DailyFollowerTracker, format_follower_delta
from core.manager_core import (
    append_event_log,
    atomic_write_json,
    default_config,
    is_admin,
    safe_read_json,
    set_studio_disable_hotkeys,
)
from core.monitor_service import MultiProfileMonitor, send_telegram_alert
from core.paths import app_data_dir, default_studio_data_dir
from core.proxy_helper import check_proxy_connection, stop_all_proxy_forwarders
from core.shutdown_timer import ShutdownTimers, format_remaining, parse_when
from core.video_library import pick_next_video
from core.violation_stats import (
    ViolationStatsTracker,
    format_violation_badge,
    parse_tiktok_30d_suspensions_from_logs,
)
from core.window_manager import (
    hide_floating_overlays,
    minimize_studio_windows,
    restore_hidden_overlays,
    set_studio_windows_notifications,
    tile_studio_windows,
)

C_BG = "#12141c"
C_CARD = "#1b1e2b"
C_INNER = "#232738"
C_BORDER = "#2d3246"
C_SEL = "#00f2ea"
C_RED = "#e53935"
C_GREEN = "#00c853"
C_AMBER = "#fb8c00"
C_BLUE = "#2563eb"
C_TEXT = "#e8eaf0"
C_SUB = "#9ea4b8"


def _fmt_metric(val: Any) -> str:
    if val is None or val == "":
        return "0"
    try:
        n = int(val)
    except (TypeError, ValueError):
        return str(val)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    return str(n)


def format_profile_metrics_lines(
    uid: str,
    ar_status: str,
    restart_count: int,
    live_stats: dict[str, Any] | None,
    follower_count: Any = None,
    heart_count: Any = None,
    follower_goal_enabled: bool = False,
    follower_goal_target: Any = 1000,
    follower_today_delta: int | None = None,
) -> tuple[str, str, str, str]:
    """Return (row1_left, row1_right, row2_metrics_text, row2_color) cleanly without clipping."""
    ls = live_stats if isinstance(live_stats, dict) else {}
    dur = str(ls.get("duration") or "--:--:--")
    is_live = str(ar_status or "").upper() == "LIVE"
    row1_left = f"📺 @{uid}" if uid else "📺 --"

    if ar_status == "PAUSED_GOAL":
        row1_right = "🎯 ĐẠT MỤC TIÊU"
    elif is_live:
        row1_right = f"LIVE • Lần {int(restart_count or 0)} • ⏱ {dur}"
    else:
        row1_right = f"{ar_status or 'IDLE'} • Lần {int(restart_count or 0)}"

    fc = _fmt_metric(follower_count)
    hc = _fmt_metric(heart_count)
    parts: list[str] = []

    viewers_raw = ls.get("viewers")
    peak_raw = ls.get("peak_viewers")
    has_viewers = is_live and viewers_raw is not None and not isinstance(viewers_raw, bool)
    if has_viewers:
        try:
            v_int = max(0, int(viewers_raw))
            v_txt = f"👁 {_fmt_metric(v_int)}"
            if peak_raw is not None and not isinstance(peak_raw, bool):
                p_int = max(v_int, int(peak_raw))
                if p_int > 0:
                    v_txt += f" (Đỉnh: {_fmt_metric(p_int)})"
            parts.append(v_txt)
        except (TypeError, ValueError):
            has_viewers = False

    delta_txt = format_follower_delta(follower_today_delta)
    delta_suffix = f" ({delta_txt})" if delta_txt else ""
    if follower_goal_enabled:
        tgt = sanitize_follower_target(follower_goal_target, default=1000)
        parts.append(f"👤 {fc}/🎯{_fmt_metric(tgt)}{delta_suffix}")
    else:
        parts.append(f"👤 {fc}{delta_suffix}")
    parts.append(f"👍 {hc}")

    row2_text = " • ".join(parts)
    row2_color = C_SEL if has_viewers else C_SUB
    return row1_left, row1_right, row2_text, row2_color


def wait_for_hook_and_start_live(
    ipc_dir: Path,
    launch_ts_ms: int,
    issue_start_fn: Callable[[], Any],
    timeout_sec: float = 45.0,
    poll_interval_sec: float = 1.0,
    settle_sec: float = 4.0,
    sleep_fn: Callable[[float], Any] = time.sleep,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, str]:
    """Wait until the launched Studio's Hook writes a fresh state.json heartbeat, then issue START_LIVE."""
    state_file = Path(ipc_dir) / "state.json"
    elapsed = 0.0
    step = max(0.05, float(poll_interval_sec))
    limit = max(step, float(timeout_sec))

    while elapsed < limit:
        if cancel_event is not None and cancel_event.is_set():
            return False, "Đã hủy chờ tự động Phát LIVE."
        st = safe_read_json(state_file, default={})
        try:
            updated_ts = int(st.get("last_updated_ts") or 0)
        except (TypeError, ValueError):
            updated_ts = 0
        if updated_ts >= int(launch_ts_ms):
            # Give Studio a brief settle window so scene & Go LIVE button finish initializing
            rem_settle = max(0.0, float(settle_sec))
            while rem_settle > 0:
                if cancel_event is not None and cancel_event.is_set():
                    return False, "Đã hủy chờ tự động Phát LIVE."
                chunk = min(0.5, rem_settle)
                sleep_fn(chunk)
                rem_settle -= chunk
            if cancel_event is not None and cancel_event.is_set():
                return False, "Đã hủy chờ tự động Phát LIVE."
            latest = safe_read_json(state_file, default={})
            if str(latest.get("status") or "") == "LIVE" or bool(latest.get("is_live")):
                return True, "TikTok LIVE Studio đã mở và đang LIVE."
            issue_start_fn()
            return True, "Đã mở Studio & nạp Hook -> Tự động bấm Phát LIVE thành công!"
        sleep_fn(step)
        elapsed += step

    return False, "Đã mở Studio nhưng chưa thấy tín hiệu Hook sau thời gian chờ (kiểm tra đã gắn Hook / đăng nhập chưa)."


from core.profile_dialogs import (  # noqa: E402, F401
    FollowerStatsDialog,
    ProfileDialog,
    SyncConfigDialog,
    TimerDialog,
)


class MultiProfileTabController:
    """Manages the persistent Left-Column Profile List in the 2-Column Master-Detail Dashboard."""

    def __init__(
        self,
        root: tk.Tk,
        parent_frame: tk.Misc,
        hook_js_path: Path,
        launcher_script: Path,
        marquee_server: Any,
        on_select_profile: Callable[[int, str, Path, Path], None],
        on_apply_config_all: Callable[[], None],
        get_global_config: Callable[[], dict[str, Any]],
        get_preload_files: Callable[[], list[Path]],
        on_save_active_config: Callable[[], None] | None = None,
        discover_preloads: Callable[[], list[Path]] | None = None,
    ) -> None:
        self.root = root
        self.parent = parent_frame
        self.hook_js_path = Path(hook_js_path)
        self.launcher_script = Path(launcher_script)
        self.marquee_server = marquee_server
        self.on_select_profile = on_select_profile
        self.on_apply_config_all = on_apply_config_all
        self.get_global_config = get_global_config
        self.get_preload_files = get_preload_files
        self.on_save_active_config = on_save_active_config
        self.discover_preloads = discover_preloads

        self.manager = CloneManager()
        self.timers = ShutdownTimers()
        self.monitor = MultiProfileMonitor(hook_js_path=self.hook_js_path)
        self.channel_cache = ChannelStatsCache(ttl_seconds=90.0)
        self.follower_goals = FollowerGoalTracker()
        self.follower_stats = DailyFollowerTracker(app_data_dir() / "follower_history.json")
        self.violation_tracker = ViolationStatsTracker(app_data_dir() / "violation_history.json")
        self.ram_watchdog = RamWatchdogTracker(cooldown_sec=1800.0)
        self.auto_minimize = AutoMinimizeTracker(delay_sec=5.0)
        self.selected_profile_id: int = 0
        self._cards: dict[int, dict[str, Any]] = {}
        self._channel_ids: dict[int, str] = {}
        self._follower_counts: dict[int, int] = {}
        self._is_live_map: dict[int, bool] = {}
        self._image_visible_map: dict[int, bool] = {}
        self._image_toggle_hold_until: dict[int, float] = {}
        self._last_profile_states: dict[int, dict[str, Any]] = {}
        self._pending_auto_live: dict[int, threading.Event] = {}
        self._batch_live_cancel: threading.Event | None = None
        self._ram_recycling: set[int] = set()
        self._last_vio_log_scan: dict[int, float] = {}
        self._poll_busy = False
        self._closing = False
        self._last_overlay_hide = 0.0
        self._last_rehook_check = 0.0

        self.var_hide_overlay = tk.BooleanVar(
            value=bool(self.get_global_config().get("hide_floating_overlay", True))
        )

        self._ensure_all_profile_configs()
        self._register_all_marquee_profiles()
        self._build_ui()
        self._rebuild_cards()
        self._schedule_bg_poll()

    def _default_ipc_and_logs(self) -> tuple[Path, Path]:
        base = default_studio_data_dir()
        ipc = base / "auto_restart"
        ipc.mkdir(parents=True, exist_ok=True)
        return ipc, base / "logs"

    def _profile_ipc_dir(self, p_id: int) -> Path:
        if p_id == 0:
            return self._default_ipc_and_logs()[0]
        prof = self.manager.get_profile(p_id)
        return prof.ipc_dir if prof else self._default_ipc_and_logs()[0]

    def _profile_video_label(self, p_id: int) -> str:
        cfg = safe_read_json(self._profile_ipc_dir(p_id) / "config.json", default={})
        vdir = str(cfg.get("video_library_dir") or "").strip()
        if not vdir:
            return "🎬 Chưa chọn kho video"
        name = Path(vdir).name or vdir
        enabled = bool(cfg.get("video_rotation_enabled", False))
        return f"🎬 {name}" + ("" if enabled else " (tắt)")

    def refresh_video_badges(self) -> None:
        """Refresh the per-card video folder badges after config changes in Right Pane."""
        for pid, wd in self._cards.items():
            lbl = wd.get("lbl_video")
            if lbl:
                lbl.configure(text=self._profile_video_label(pid))

    def _ensure_all_profile_configs(self) -> None:
        base_cfg = default_config()
        g_cfg = self.get_global_config()
        for prof in self.manager.profiles:
            cfg_file = prof.ipc_dir / "config.json"
            if not cfg_file.exists():
                merged = dict(base_cfg)
                merged["telegram_bot_token"] = g_cfg.get("telegram_bot_token", "")
                merged["telegram_chat_id"] = g_cfg.get("telegram_chat_id", "")
                merged["machine_name"] = g_cfg.get("machine_name", "PC-LIVE")
                merged["enabled"] = bool(prof.auto_restart_enabled)
                atomic_write_json(cfg_file, merged)

    def _register_all_marquee_profiles(self) -> None:
        if not self.marquee_server or not hasattr(self.marquee_server, "register_profile"):
            return
        for prof in self.manager.profiles:
            p_ipc = prof.ipc_dir
            self.marquee_server.register_profile(
                f"p_{prof.id}",
                p_ipc,
                lambda d=p_ipc: safe_read_json(d / "config.json", default=default_config()),
            )

    def _build_ui(self) -> None:
        # Left pane header
        hdr = tk.Frame(self.parent, bg=C_CARD, padx=10, pady=8)
        hdr.pack(fill=tk.X, padx=(10, 6), pady=(6, 4))

        self.lbl_list_title = tk.Label(
            hdr,
            text="📋 DANH SÁCH PROFILE",
            bg=C_CARD,
            fg=C_SEL,
            font=("Segoe UI", 10, "bold"),
        )
        self.lbl_list_title.pack(side=tk.LEFT)

        tk.Button(
            hdr,
            text="＋ Thêm Profile",
            command=self._add_profile,
            bg=C_BLUE,
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.RIGHT)

        # Compact batch toolbar (Row 1: App lifecycle & Window layout)
        bar = tk.Frame(self.parent, bg=C_CARD, padx=8, pady=4)
        bar.pack(fill=tk.X, padx=(10, 6), pady=(0, 2))

        def _b(parent_bar: tk.Frame, txt: str, cmd: Callable[[], Any], bg: str, fg: str = "#ffffff") -> tk.Button:
            b = tk.Button(
                parent_bar,
                text=txt,
                command=cmd,
                bg=bg,
                fg=fg,
                relief=tk.FLAT,
                padx=7,
                pady=3,
                cursor="hand2",
                font=("Segoe UI", 8, "bold"),
            )
            b.pack(side=tk.LEFT, padx=(0, 4))
            return b

        _b(bar, "▶ Mở hết", self._launch_all_staggered, C_GREEN)
        _b(bar, "⏹ Đóng hết", self._stop_all, C_RED)
        _b(bar, "⊞ Xếp lưới", self._tile_windows, C_BORDER, C_SEL)
        _b(bar, "⬇ Thu gọn", self._minimize_all_windows, C_BORDER, C_TEXT)
        _b(bar, "⌨ Hotkey", self._disable_hotkeys_all, C_BORDER, C_TEXT)
        if not is_admin():
            tk.Button(
                bar,
                text="🛡 Admin",
                command=self._relaunch_as_admin,
                bg=C_AMBER,
                fg="#ffffff",
                relief=tk.FLAT,
                padx=7,
                pady=3,
                cursor="hand2",
                font=("Segoe UI", 8, "bold"),
            ).pack(side=tk.RIGHT)

        # Compact batch toolbar (Row 2: Fleet LIVE control & Config Sync)
        bar2 = tk.Frame(self.parent, bg=C_CARD, padx=8, pady=4)
        bar2.pack(fill=tk.X, padx=(10, 6), pady=(0, 4))
        _b(bar2, "🔴 LIVE hết", self._start_live_all_staggered, "#fe2c55")
        _b(bar2, "⏹ Dừng LIVE hết", self._stop_live_all, "#b91c1c")
        _b(bar2, "📋 Đồng bộ", self._open_sync_config_dialog, C_BLUE)
        self.btn_follower_stats = _b(bar2, "📈 Follow", self._open_follower_stats_dialog, C_BORDER, C_SEL)
        self._refresh_follower_stats_button()

        opt = tk.Frame(self.parent, bg=C_BG, padx=10, pady=2)
        opt.pack(fill=tk.X)
        tk.Checkbutton(
            opt,
            text="Ẩn bảng nổi LIVE & tắt Toast Windows",
            variable=self.var_hide_overlay,
            command=self._on_toggle_hide_overlay,
            bg=C_BG,
            fg=C_SUB,
            selectcolor=C_INNER,
            activebackground=C_BG,
            font=("Segoe UI", 8),
        ).pack(side=tk.LEFT)

        self.lbl_status = tk.Label(
            self.parent,
            text="Bấm vào 1 Profile để chỉnh Kho Video / Chat / Tiêu đề riêng.",
            bg=C_BG,
            fg=C_SUB,
            font=("Segoe UI", 8),
            anchor=tk.W,
            wraplength=390,
            justify=tk.LEFT,
        )
        self.lbl_status.pack(fill=tk.X, padx=12, pady=(0, 4))

        # Scrollable cards list
        list_outer = tk.Frame(self.parent, bg=C_BG)
        list_outer.pack(fill=tk.BOTH, expand=True, padx=(10, 6), pady=(0, 8))
        list_outer.grid_rowconfigure(0, weight=1)
        list_outer.grid_columnconfigure(0, weight=1)

        self._list_canvas = tk.Canvas(list_outer, bg=C_BG, highlightthickness=0, bd=0)
        vbar = ttk.Scrollbar(list_outer, orient=tk.VERTICAL, command=self._list_canvas.yview)
        self._list_canvas.configure(yscrollcommand=vbar.set)
        self._list_canvas.grid(row=0, column=0, sticky="nsew")
        vbar.grid(row=0, column=1, sticky="ns")

        self.cards_container = tk.Frame(self._list_canvas, bg=C_BG)
        self._cards_win_id = self._list_canvas.create_window((0, 0), window=self.cards_container, anchor="nw")

        def _sync_left_scroll(_e=None) -> None:
            try:
                w = max(self._list_canvas.winfo_width(), 200)
                self._list_canvas.itemconfigure(self._cards_win_id, width=w)
                self._list_canvas.configure(scrollregion=self._list_canvas.bbox("all"))
            except Exception:
                pass

        self.cards_container.bind("<Configure>", _sync_left_scroll)
        self._list_canvas.bind("<Configure>", _sync_left_scroll)

    def _set_status(self, msg: str) -> None:
        try:
            self.lbl_status.configure(text=msg)
        except Exception:
            pass

    def _rebuild_cards(self) -> None:
        for w in self.cards_container.winfo_children():
            w.destroy()
        self._cards.clear()

        self._create_card(
            p_id=0,
            title="🏠 Studio Gốc (Mặc định)",
            meta="Mặc định • Không Proxy",
            is_default=True,
        )
        for prof in self.manager.profiles:
            self._create_card(
                p_id=prof.id,
                title=f"#{prof.id}  {prof.name}",
                meta=f"Port {prof.port} • Proxy: {prof.proxy_short}",
                is_default=False,
            )

    def _create_card(self, p_id: int, title: str, meta: str, is_default: bool) -> None:
        is_sel = p_id == self.selected_profile_id
        card = tk.Frame(
            self.cards_container,
            bg=C_CARD,
            highlightthickness=2 if is_sel else 1,
            highlightbackground=C_SEL if is_sel else C_BORDER,
            padx=9,
            pady=7,
            cursor="hand2",
        )
        card.pack(fill=tk.X, pady=4)

        top = tk.Frame(card, bg=C_CARD)
        top.pack(fill=tk.X)
        lbl_title = tk.Label(top, text=title, bg=C_CARD, fg="#ffffff", font=("Segoe UI", 10, "bold"), cursor="hand2")
        lbl_title.pack(side=tk.LEFT)
        lbl_alert = tk.Label(top, text="", bg=C_RED, fg="#ffffff", font=("Segoe UI", 8, "bold"), padx=5, pady=1)
        lbl_run = tk.Label(top, text="○ Đã tắt", bg=C_CARD, fg=C_SUB, font=("Segoe UI", 8, "bold"))
        lbl_run.pack(side=tk.RIGHT)

        row_info = tk.Frame(card, bg=C_CARD)
        row_info.pack(fill=tk.X, pady=(2, 1))
        lbl_chan = tk.Label(row_info, text="📺 --", bg=C_CARD, fg=C_SEL, font=("Segoe UI", 8, "bold"))
        lbl_chan.pack(side=tk.LEFT)
        lbl_ar = tk.Label(row_info, text="IDLE", bg=C_CARD, fg=C_SUB, font=("Segoe UI", 8, "bold"))
        lbl_ar.pack(side=tk.RIGHT)

        row_metrics = tk.Frame(card, bg=C_CARD)
        row_metrics.pack(fill=tk.X, pady=(0, 1))
        lbl_metrics = tk.Label(row_metrics, text="👤 -- • 👍 --", bg=C_CARD, fg=C_SUB, font=("Segoe UI", 8))
        lbl_metrics.pack(side=tk.LEFT)

        row_meta = tk.Frame(card, bg=C_CARD)
        row_meta.pack(fill=tk.X, pady=(1, 2))
        lbl_video = tk.Label(
            row_meta,
            text=self._profile_video_label(p_id),
            bg=C_CARD,
            fg="#a5b4fc",
            font=("Segoe UI", 8, "bold"),
        )
        lbl_video.pack(side=tk.LEFT)
        lbl_meta = tk.Label(row_meta, text=meta, bg=C_CARD, fg=C_SUB, font=("Segoe UI", 8))
        lbl_meta.pack(side=tk.RIGHT)

        row_vio = tk.Frame(card, bg=C_CARD)
        row_vio.pack(fill=tk.X, pady=(0, 3))
        lbl_vio = tk.Label(
            row_vio,
            text="🛡 0 vi phạm",
            bg=C_CARD,
            fg=C_GREEN,
            font=("Segoe UI", 8, "bold"),
            anchor=tk.W,
        )
        lbl_vio.pack(side=tk.LEFT)

        lbl_timer = tk.Label(card, text="", bg=C_CARD, fg=C_AMBER, font=("Segoe UI", 8, "bold"))

        btns = tk.Frame(card, bg=C_CARD)
        btns.pack(fill=tk.X, pady=(3, 0))

        def _b(parent_row: tk.Frame, txt: str, cmd: Callable[[], Any], bg: str, fg: str = "#ffffff") -> tk.Button:
            b = tk.Button(
                parent_row,
                text=txt,
                command=cmd,
                bg=bg,
                fg=fg,
                relief=tk.FLAT,
                padx=7,
                pady=2,
                cursor="hand2",
                font=("Segoe UI", 8, "bold"),
            )
            b.pack(side=tk.LEFT, padx=(0, 4))
            return b

        btn_live = _b(btns, "🔴 Phát LIVE", lambda pid=p_id: self._toggle_live(pid), "#fe2c55", "#ffffff")
        if is_default:
            _b(btns, "▶ Mở App", self._open_original, C_GREEN)
            _b(btns, "✖ Đóng App", self._stop_original, C_RED)
        else:
            _b(btns, "▶ Mở App", lambda pid=p_id: self._launch_profile(pid), C_GREEN)
            _b(btns, "✖ Đóng App", lambda pid=p_id: self._stop_profile(pid), C_RED)

        _b(btns, "🔄", lambda pid=p_id: self._send_cmd(pid, "TEST_RESTART"), C_AMBER)
        _b(btns, "🌐", lambda pid=p_id: self._open_channel(pid), C_BORDER, C_SEL)

        btns_row2 = tk.Frame(card, bg=C_CARD)
        btns_row2.pack(fill=tk.X, pady=(4, 0))
        btn_image = _b(btns_row2, "🖼️ Hiện ảnh", lambda pid=p_id: self._toggle_hidden_image(pid), "#4c1d95", "#ffffff")
        if not is_default:
            _b(btns_row2, "🌐 Sửa Proxy", lambda pid=p_id: self._edit_profile(pid), C_BLUE, "#ffffff")
            _b(btns_row2, "⏰ Hẹn giờ", lambda pid=p_id: self._set_timer(pid), C_BORDER, C_TEXT)
            _b(btns_row2, "🧹", lambda pid=p_id: self._wipe_profile(pid), C_BORDER, C_TEXT)
            _b(btns_row2, "🗑", lambda pid=p_id: self._delete_profile(pid), C_RED)

        # Clicking anywhere on the card selects this profile immediately!
        for clickable in (
            card,
            top,
            lbl_title,
            row_info,
            lbl_chan,
            row_metrics,
            lbl_metrics,
            row_meta,
            lbl_video,
            lbl_meta,
            row_vio,
            lbl_vio,
        ):
            clickable.bind("<Button-1>", lambda _e, pid=p_id: self._select_profile(pid))
            if not is_default:
                clickable.bind("<Double-Button-1>", lambda _e, pid=p_id: self._edit_profile(pid))

        self._cards[p_id] = {
            "card": card,
            "lbl_run": lbl_run,
            "lbl_ar": lbl_ar,
            "lbl_chan": lbl_chan,
            "lbl_metrics": lbl_metrics,
            "lbl_video": lbl_video,
            "lbl_vio": lbl_vio,
            "lbl_alert": lbl_alert,
            "lbl_timer": lbl_timer,
            "btns": btns,
            "btn_live": btn_live,
            "btn_image": btn_image,
        }

    def _select_profile(self, p_id: int) -> None:
        self.selected_profile_id = p_id
        for pid, wd in self._cards.items():
            wd["card"].configure(
                highlightthickness=2 if pid == p_id else 1,
                highlightbackground=C_SEL if pid == p_id else C_BORDER,
            )
        if p_id == 0:
            ipc, logs = self._default_ipc_and_logs()
            label = "🏠 Studio Gốc (Mặc định)"
        else:
            prof = self.manager.get_profile(p_id)
            if not prof:
                return
            ipc, logs = prof.ipc_dir, prof.logs_dir
            label = f"#{prof.id} {prof.name}"
        self.on_select_profile(p_id, label, ipc, logs)
        self._set_status(f"Đang chỉnh cấu hình riêng cho: {label}")

    def _apply_video_dir_to_profile(self, p_id: int, video_dir: str) -> None:
        ipc = self._profile_ipc_dir(p_id)
        cfg_path = ipc / "config.json"
        cfg = default_config()
        saved = safe_read_json(cfg_path, default=None)
        if saved:
            cfg.update(saved)
        prev_dir = str(cfg.get("video_library_dir") or "").strip()
        clean_dir = str(video_dir or "").strip()
        cfg["video_library_dir"] = clean_dir
        if clean_dir:
            cfg["video_rotation_enabled"] = True
        atomic_write_json(cfg_path, cfg)

        if clean_dir and clean_dir.lower() != prev_dir.lower():
            orig_running, running_ids = self.manager.get_running_status_snapshot()
            is_running = orig_running if p_id == 0 else (p_id in running_ids)
            if is_running:
                res = pick_next_video(
                    clean_dir,
                    ipc / "video_state.json",
                    profile_key=f"p_{p_id}",
                    shared_claims_path=app_data_dir() / "shared_video_claims.json",
                )
                if res.get("success"):
                    if p_id == 0:
                        ipc_w, logs_w = self._default_ipc_and_logs()
                        lbl_w = "Studio Gốc"
                    else:
                        prof = self.manager.get_profile(p_id)
                        ipc_w = prof.ipc_dir if prof else ipc
                        logs_w = prof.logs_dir if prof else (ipc.parent / "logs")
                        lbl_w = prof.name if prof else f"Profile #{p_id}"
                    self.monitor.get_watcher(f"p_{p_id}", lbl_w, ipc_w, logs_w).issue_command(
                        "SWITCH_VIDEO",
                        {
                            "video_path": res["video_path"],
                            "video_name": res["video_name"],
                            "source_name": cfg.get("video_source_name", ""),
                            "played_count": res["played_count"],
                            "total_count": res["total_count"],
                            "cycle_reset": res["cycle_reset"],
                        },
                    )
                    append_event_log(
                        ipc_w,
                        "AUTO_LOAD_VIDEO_FOLDER",
                        f"Đã đổi kho video mới -> Tự nạp sẵn video vào Scene: {res['video_name']} ({res['played_count']}/{res['total_count']})",
                        {},
                    )

    def _add_profile(self) -> None:
        dlg = ProfileDialog(self.root, "Thêm Profile TikTok LIVE Studio mới")
        self.root.wait_window(dlg)
        if not dlg.result:
            return
        prof = self.manager.add_profile(
            name=dlg.result["name"],
            proxy=dlg.result["proxy"],
            notes=dlg.result["notes"],
        )
        self._ensure_all_profile_configs()
        if dlg.result.get("video_dir"):
            self._apply_video_dir_to_profile(prof.id, dlg.result["video_dir"])
        self._register_all_marquee_profiles()
        self._rebuild_cards()
        self._select_profile(prof.id)
        self._set_status(f"Đã tạo Profile '{prof.name}' (port {prof.port}).")

    def _edit_profile(self, p_id: int) -> None:
        prof = self.manager.get_profile(p_id)
        if not prof:
            return
        cur_cfg = safe_read_json(prof.ipc_dir / "config.json", default={})
        dlg = ProfileDialog(
            self.root,
            f"Sửa Profile #{prof.id}",
            initial=prof,
            initial_video_dir=str(cur_cfg.get("video_library_dir") or ""),
        )
        self.root.wait_window(dlg)
        if not dlg.result:
            return
        self.manager.update_profile(
            p_id,
            name=dlg.result["name"],
            proxy=dlg.result["proxy"],
            notes=dlg.result["notes"],
        )
        self._apply_video_dir_to_profile(p_id, dlg.result.get("video_dir", ""))
        self._rebuild_cards()
        if self.selected_profile_id == p_id:
            self._select_profile(p_id)
        self._set_status(f"Đã cập nhật Profile #{p_id}.")

    def _launch_profile(self, p_id: int) -> None:
        self._set_status(f"⏳ Đang mở Profile #{p_id}...")

        def _w() -> None:
            ok, msg = self.manager.launch_profile(p_id)
            if not self._closing:
                self.root.after(0, lambda: self._after_launch(ok, msg))

        threading.Thread(target=_w, daemon=True).start()

    def _after_launch(self, ok: bool, msg: str) -> None:
        self._set_status(msg)
        if not ok:
            messagebox.showwarning("Không thể mở Profile", msg)

    def _launch_all_staggered(self) -> None:
        ids = [p.id for p in self.manager.profiles]
        if not ids:
            return
        self._set_status(f"⏳ Đang mở giãn cách {len(ids)} Profile (cách nhau 3.5s)...")

        def _w() -> None:
            self.manager.launch_profiles_staggered(
                ids,
                delay_sec=3.5,
                on_progress=lambda pid, _ok, m: (
                    None if self._closing else self.root.after(0, lambda msg=m: self._set_status(msg))
                ),
            )

        threading.Thread(target=_w, daemon=True).start()

    def _cancel_pending_auto_live(self, p_id: int) -> None:
        ev = self._pending_auto_live.pop(int(p_id), None)
        if ev is not None:
            ev.set()

    def _stop_profile(self, p_id: int) -> None:
        self._cancel_pending_auto_live(p_id)
        self.timers.cancel(p_id)
        self._set_status(f"⏳ Đang đóng Profile #{p_id}...")

        def _w() -> None:
            _, msg = self.manager.stop_profile(p_id)
            if not self._closing:
                self.root.after(0, lambda: self._set_status(msg))

        threading.Thread(target=_w, daemon=True).start()

    def _stop_all(self) -> None:
        if self._batch_live_cancel is not None:
            self._batch_live_cancel.set()
            self._batch_live_cancel = None
        for pid in list(self._pending_auto_live.keys()):
            self._cancel_pending_auto_live(pid)
        for pid in list(self.timers.active_ids()):
            self.timers.cancel(pid)
        self._set_status("⏳ Đang đóng toàn bộ TikTok LIVE Studio...")

        def _w() -> None:
            cnt = self.manager.stop_all()
            if not self._closing:
                self.root.after(0, lambda: self._set_status(f"Đã đóng toàn bộ TikTok LIVE Studio ({cnt} tiến trình)."))

        threading.Thread(target=_w, daemon=True).start()

    def _minimize_all_windows(self) -> None:
        cnt = minimize_studio_windows()
        if cnt > 0:
            self._set_status(f"⬇ Đã thu gọn {cnt} cửa sổ TikTok LIVE Studio xuống thanh tác vụ.")
        else:
            self._set_status("Không có cửa sổ TikTok LIVE Studio nào đang hiển thị để thu gọn.")

    def _profile_label(self, p_id: int) -> str:
        if int(p_id) == 0:
            return "🏠 Studio Gốc (Mặc định)"
        prof = self.manager.get_profile(int(p_id))
        return f"#{prof.id} {prof.name}" if prof else f"Profile #{p_id}"

    def _start_live_all_staggered(self) -> None:
        if self._batch_live_cancel is not None:
            self._batch_live_cancel.set()
        all_ids = [0] + [p.id for p in self.manager.profiles]
        eligible: list[int] = []
        skipped = 0
        for pid in all_ids:
            if self._is_live_map.get(pid, False):
                skipped += 1
                continue
            st = self._last_profile_states.get(pid) or {}
            status_str = str(st.get("status") or "IDLE").upper()
            if status_str in ("PAUSED_GOAL", "PAUSED_FATAL", "PAUSED_BREAKER"):
                skipped += 1
                continue
            eligible.append(pid)

        if not eligible:
            self._set_status("Tất cả Profile hợp lệ hiện đã LIVE (hoặc đang tạm dừng bảo vệ/đủ mục tiêu).")
            return

        sel_cfg = safe_read_json(self._profile_ipc_dir(self.selected_profile_id) / "config.json", default={})
        g_cfg = dict(self.get_global_config() or {})
        raw_stagger = sel_cfg.get("batch_start_stagger_sec", g_cfg.get("batch_start_stagger_sec", 15))
        try:
            stagger_sec = max(3.0, min(120.0, float(raw_stagger)))
        except (TypeError, ValueError):
            stagger_sec = 15.0

        cancel_ev = threading.Event()
        self._batch_live_cancel = cancel_ev
        stagger_lbl = int(stagger_sec) if stagger_sec.is_integer() else round(stagger_sec, 1)
        self._set_status(
            f"🔴 Bắt đầu Phát LIVE giãn cách {len(eligible)} Profile (cách nhau {stagger_lbl}s"
            + (f", bỏ qua {skipped}" if skipped else "")
            + ")..."
        )

        def _dispatch_one(pid: int) -> tuple[bool, str]:
            lbl = self._profile_label(pid)
            if self._closing or cancel_ev.is_set():
                return False, f"Đã hủy '{lbl}'"
            done = threading.Event()

            def _run_on_ui() -> None:
                try:
                    if not self._closing and not cancel_ev.is_set():
                        self.start_live_or_launch(pid)
                finally:
                    done.set()

            try:
                self.root.after(0, _run_on_ui)
                done.wait(timeout=5.0)
                return True, f"Đã kích hoạt Phát LIVE cho '{lbl}'"
            except Exception as exc:
                return False, f"Lỗi kích hoạt '{lbl}': {exc}"

        def _worker() -> None:
            try:
                run_staggered_batch_live(
                    profile_ids=eligible,
                    start_one_fn=_dispatch_one,
                    stagger_sec=stagger_sec,
                    cancel_event=cancel_ev,
                    on_progress=lambda i, tot, _pid, _ok, msg: (
                        None
                        if self._closing
                        else self.root.after(0, lambda m=f"🔴 [{i}/{tot}] {msg}": self._set_status(m))
                    ),
                )
                if not self._closing:
                    final_msg = (
                        "⏹ Đã hủy hàng đợi Phát LIVE hàng loạt."
                        if cancel_ev.is_set()
                        else f"✅ Đã gửi lệnh Phát LIVE giãn cách cho {len(eligible)} Profile!"
                    )
                    self.root.after(0, lambda m=final_msg: self._set_status(m))
            finally:
                if self._batch_live_cancel is cancel_ev:
                    self._batch_live_cancel = None

        threading.Thread(target=_worker, daemon=True).start()

    def _stop_live_all(self) -> None:
        if self._batch_live_cancel is not None:
            self._batch_live_cancel.set()
            self._batch_live_cancel = None
        for pid in list(self._pending_auto_live.keys()):
            self._cancel_pending_auto_live(pid)

        all_ids = [0] + [p.id for p in self.manager.profiles]
        stopped = 0
        for pid in all_ids:
            st = self._last_profile_states.get(pid) or {}
            status_str = str(st.get("status") or "IDLE").upper()
            if self._is_live_map.get(pid, False) or status_str in ("LIVE", "STARTING", "WAITING_COOLDOWN", "STOPPING"):
                self._send_cmd(pid, "STOP_LIVE")
                stopped += 1
        if stopped > 0:
            self._set_status(f"⏹ Đã gửi lệnh Dừng LIVE cho {stopped} Profile (giữ nguyên cửa sổ Studio).")
        else:
            self._set_status("⏹ Đã hủy hàng đợi LIVE — hiện không có Profile nào đang phát LIVE.")

    def _open_sync_config_dialog(self) -> None:
        if callable(self.on_save_active_config):
            try:
                self.on_save_active_config()
            except Exception:
                pass
        src_pid = int(self.selected_profile_id)
        src_label = self._profile_label(src_pid)
        all_ids = [0] + [p.id for p in self.manager.profiles]
        targets = [(pid, self._profile_label(pid)) for pid in all_ids if pid != src_pid]
        if not targets:
            messagebox.showinfo("Đồng bộ cấu hình", "Chưa có Profile nào khác để đồng bộ. Hãy bấm '＋ Thêm Profile' trước.")
            return

        dlg = SyncConfigDialog(self.root, src_label, targets)
        self.root.wait_window(dlg)
        if not dlg.result:
            return

        src_cfg = default_config()
        saved_src = safe_read_json(self._profile_ipc_dir(src_pid) / "config.json", default=None)
        if saved_src:
            src_cfg.update(saved_src)

        applied = 0
        for tid in dlg.result["target_ids"]:
            t_ipc = self._profile_ipc_dir(tid)
            t_cfg_path = t_ipc / "config.json"
            t_cfg = default_config()
            saved_t = safe_read_json(t_cfg_path, default=None)
            if saved_t:
                t_cfg.update(saved_t)
            merged = merge_profile_config_preset(
                src_cfg,
                t_cfg,
                include_core=bool(dlg.result["include_core"]),
                include_chat_titles=bool(dlg.result["include_chat_titles"]),
                include_follower_goal=bool(dlg.result["include_follower_goal"]),
                include_media_dirs=bool(dlg.result["include_media_dirs"]),
            )
            atomic_write_json(t_cfg_path, merged)
            applied += 1

        self.refresh_video_badges()
        self._set_status(f"📋 Đã đồng bộ cấu hình từ '{src_label}' sang {applied} Profile thành công!")

    def _recycle_profile_for_ram(
        self,
        p_id: int,
        label: str,
        ipc_dir: Path,
        logs_dir: Path,
        hit: dict[str, Any],
    ) -> None:
        pid = int(p_id)
        if pid in self._ram_recycling:
            return
        self._ram_recycling.add(pid)
        was_live_or_cd = str(hit.get("status") or "").upper() in ("LIVE", "WAITING_COOLDOWN", "STOPPING")
        crit_txt = "KHẨN CẤP" if hit.get("critical") else "AN TOÀN"
        ram_txt = format_ram_mb(float(hit.get("ram_mb") or 0.0))
        lim_mb = int(hit.get("limit_mb") or 2500)
        append_event_log(
            ipc_dir,
            "RAM_WATCHDOG_RECYCLE",
            f"🧹 [RAM Watchdog - {crit_txt}] '{label}' đạt {ram_txt} (>= {lim_mb} MB) -> Đang đóng & mở lại Studio sạch RAM...",
            hit,
        )
        if not self._closing:
            self.root.after(
                0,
                lambda: self._set_status(
                    f"🧹 [RAM Watchdog] '{label}' đạt {ram_txt} -> Đang tự khởi động lại sạch RAM..."
                ),
            )

        def _worker() -> None:
            try:
                if str(hit.get("status") or "").upper() == "LIVE":
                    self.monitor.get_watcher(f"p_{pid}", label, ipc_dir, logs_dir).issue_command("STOP_LIVE")
                    time.sleep(2.5)
                if pid == 0:
                    self.manager.stop_original_studio()
                else:
                    self.manager.stop_profile(pid)
                time.sleep(2.5)
                if self._closing:
                    return
                if was_live_or_cd:
                    self.root.after(0, lambda: self.start_live_or_launch(pid))
                else:
                    if pid == 0:
                        self.manager.launch_original_studio()
                    else:
                        self.manager.launch_profile(pid)
                    self.root.after(
                        0,
                        lambda: self._set_status(f"🧹 [RAM Watchdog] Đã mở lại sạch RAM cho '{label}'."),
                    )
            finally:
                self._ram_recycling.discard(pid)

        threading.Thread(target=_worker, daemon=True).start()

    def _open_original(self) -> None:
        threading.Thread(
            target=lambda: self.root.after(0, lambda: self._set_status(self.manager.launch_original_studio()[1])),
            daemon=True,
        ).start()

    def _stop_original(self) -> None:
        self._cancel_pending_auto_live(0)
        threading.Thread(
            target=lambda: self.root.after(0, lambda: self._set_status(self.manager.stop_original_studio()[1])),
            daemon=True,
        ).start()

    def _tile_windows(self) -> None:
        _, msg = tile_studio_windows()
        self._set_status(msg)

    def _disable_hotkeys_all(self) -> None:
        self._set_status("⏳ Đang tắt Hotkey cho tất cả Studio...")

        def _w() -> None:
            saved_cnt = 0
            if set_studio_disable_hotkeys(default_studio_data_dir(), True):
                saved_cnt += 1
            ipc0, logs0 = self._default_ipc_and_logs()
            self.monitor.get_watcher("p_0", "Studio Gốc", ipc0, logs0).issue_command("DISABLE_HOTKEYS")
            for prof in self.manager.profiles:
                if set_studio_disable_hotkeys(prof.user_data_dir, True):
                    saved_cnt += 1
                self.monitor.get_watcher(f"p_{prof.id}", prof.name, prof.ipc_dir, prof.logs_dir).issue_command(
                    "DISABLE_HOTKEYS"
                )
            if not self._closing:
                self.root.after(
                    0,
                    lambda: self._set_status(f"⌨ Đã gửi lệnh Tắt Hotkey cho tất cả Studio (lưu {saved_cnt} cấu hình)."),
                )

        threading.Thread(target=_w, daemon=True).start()

    def _on_toggle_hide_overlay(self) -> None:
        hide = bool(self.var_hide_overlay.get())
        set_studio_windows_notifications(not hide)
        # Persist hide_floating_overlay to Studio Gốc + all cloned profiles so the preload hook honors it
        ipc_dirs = [self._default_ipc_and_logs()[0]] + [p.ipc_dir for p in self.manager.profiles]
        for ipc in ipc_dirs:
            cfg_p = ipc / "config.json"
            cfg = default_config()
            saved = safe_read_json(cfg_p, default=None)
            if saved:
                cfg.update(saved)
            cfg["hide_floating_overlay"] = hide
            atomic_write_json(cfg_p, cfg)
        if hide:
            n = hide_floating_overlays()
            self._set_status(f"Đã ẩn {n} bảng nổi LIVE & tắt thông báo Toast.")
        else:
            n = restore_hidden_overlays()
            self._set_status(f"Đã hiện lại {n} bảng nổi LIVE & bật thông báo.")

    def _relaunch_as_admin(self) -> None:
        params = f'"{self.launcher_script}"'
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, str(self.launcher_script.parent), 1)
        if int(rc) > 32:
            self.root.destroy()
        else:
            self._set_status("Đã hủy yêu cầu chạy quyền Admin.")

    def start_live_or_launch(self, p_id: int) -> None:
        """Start LIVE immediately if Studio is running; otherwise auto-launch Studio, wait for Hook, and go LIVE."""
        pid = int(p_id)
        if pid == 0:
            ipc, logs = self._default_ipc_and_logs()
            label = "Studio Gốc"
        else:
            prof = self.manager.get_profile(pid)
            if not prof:
                return
            ipc, logs = prof.ipc_dir, prof.logs_dir
            label = prof.name

        self.follower_goals.clear_profile(f"p_{pid}")

        if pid in self._pending_auto_live:
            self._set_status(f"⏳ '{label}' đang mở & chờ nạp Hook để tự Phát LIVE...")
            return

        orig_running, running_ids = self.manager.get_running_status_snapshot()
        is_running = orig_running if pid == 0 else (pid in running_ids)
        if is_running:
            self._send_cmd(pid, "START_LIVE")
            return

        cancel_ev = threading.Event()
        self._pending_auto_live[pid] = cancel_ev
        wd = self._cards.get(pid)
        if wd and wd.get("btn_live"):
            try:
                wd["btn_live"].configure(text="⏳ Đang mở...", bg=C_AMBER)
            except Exception:
                pass
        self._set_status(f"⏳ '{label}' chưa mở -> Đang tự động mở app & chờ nạp Hook để Phát LIVE...")
        append_event_log(
            ipc,
            "AUTO_LAUNCH_FOR_LIVE",
            f"'{label}' chưa mở -> Tự động khởi chạy TikTok LIVE Studio rồi tự bật Phát LIVE.",
            {},
        )

        def _worker() -> None:
            try:
                launch_ts_ms = int(time.time() * 1000)
                if pid == 0:
                    ok_launch, launch_msg = self.manager.launch_original_studio()
                else:
                    ok_launch, launch_msg = self.manager.launch_profile(pid)
                if not ok_launch:
                    append_event_log(ipc, "AUTO_LAUNCH_ERROR", f"Không thể mở '{label}': {launch_msg}", {})
                    if not self._closing:
                        self.root.after(0, lambda m=launch_msg: self._after_launch(False, m))
                    return

                def _issue_start() -> None:
                    self.monitor.get_watcher(f"p_{pid}", label, ipc, logs).issue_command("START_LIVE")
                    append_event_log(
                        ipc,
                        "USER_START_LIVE",
                        f"'{label}' đã mở & nạp Hook xong -> Đã tự động gửi lệnh Phát LIVE!",
                        {},
                    )

                ok_live, res_msg = wait_for_hook_and_start_live(
                    ipc_dir=ipc,
                    launch_ts_ms=launch_ts_ms,
                    issue_start_fn=_issue_start,
                    timeout_sec=45.0,
                    poll_interval_sec=1.0,
                    settle_sec=4.0,
                    cancel_event=cancel_ev,
                )
                if not ok_live and not cancel_ev.is_set():
                    append_event_log(ipc, "AUTO_LAUNCH_LIVE_TIMEOUT", res_msg, {})
                if not self._closing:
                    self.root.after(0, lambda m=f"[{label}] {res_msg}": self._set_status(m))
            finally:
                if self._pending_auto_live.get(pid) is cancel_ev:
                    self._pending_auto_live.pop(pid, None)

        threading.Thread(target=_worker, daemon=True).start()

    def _toggle_live(self, p_id: int) -> None:
        is_live = bool(self._is_live_map.get(p_id, False))
        if is_live:
            self._cancel_pending_auto_live(p_id)
            self._send_cmd(p_id, "STOP_LIVE")
        else:
            self.start_live_or_launch(p_id)

    def _toggle_hidden_image(self, p_id: int) -> None:
        pid = int(p_id)
        want_visible = not bool(self._image_visible_map.get(pid, False))
        if pid == 0:
            ipc, logs = self._default_ipc_and_logs()
            label = "Studio Gốc"
        else:
            prof = self.manager.get_profile(pid)
            if not prof:
                return
            ipc, logs = prof.ipc_dir, prof.logs_dir
            label = prof.name

        self._image_visible_map[pid] = want_visible
        self._image_toggle_hold_until[pid] = time.time() + 2.5
        wd = self._cards.get(pid)
        if wd and wd.get("btn_image"):
            try:
                wd["btn_image"].configure(
                    text="🙈 Đang hiện" if want_visible else "🖼️ Hiện ảnh",
                    bg="#d97706" if want_visible else "#4c1d95",
                )
            except Exception:
                pass

        self.monitor.get_watcher(f"p_{pid}", label, ipc, logs).issue_command(
            "SET_HIDDEN_IMAGE_VISIBLE",
            {"visible": want_visible},
        )
        action_txt = "BẬT hiện Ảnh (giữ nguyên tới khi bấm ẩn)" if want_visible else "ẨN Ảnh"
        append_event_log(ipc, "USER_TOGGLE_HIDDEN_IMAGE", f"Đã gửi lệnh {action_txt} cho '{label}'.", {"visible": want_visible})
        self._set_status(f"{'🖼️' if want_visible else '🙈'} [{label}] Đã gửi lệnh {action_txt}.")

    def _send_cmd(self, p_id: int, cmd: str, extra: dict[str, Any] | None = None) -> None:
        if p_id == 0:
            ipc, logs = self._default_ipc_and_logs()
            label = "Studio Gốc"
        else:
            prof = self.manager.get_profile(p_id)
            if not prof:
                return
            ipc, logs = prof.ipc_dir, prof.logs_dir
            label = prof.name
        self.monitor.get_watcher(f"p_{p_id}", label, ipc, logs).issue_command(cmd, extra)
        append_event_log(ipc, "MANUAL_CMD", f"Đã gửi lệnh {cmd} tới '{label}'.", {})
        self._set_status(f"Đã gửi lệnh {cmd} tới '{label}'.")

    def _open_channel(self, p_id: int) -> None:
        uid = clean_unique_id(self._channel_ids.get(p_id, ""))
        if not uid:
            self._set_status("Chưa nhận diện được @ID TikTok — hãy mở Studio và đăng nhập.")
            return
        webbrowser.open(channel_url(uid))

    def _refresh_follower_stats_button(self) -> None:
        btn = getattr(self, "btn_follower_stats", None)
        if btn is None:
            return
        total_delta, tracked_cnt = self.follower_stats.get_fleet_today_total()
        if tracked_cnt <= 0:
            btn.configure(text="📈 Follow", bg=C_BORDER, fg=C_SEL)
        else:
            d_txt = format_follower_delta(total_delta)
            bg_col = "#065f46" if total_delta > 0 else ("#7f1d1d" if total_delta < 0 else C_BORDER)
            fg_col = "#ffffff" if total_delta != 0 else C_SEL
            btn.configure(text=f"📈 {d_txt} FL", bg=bg_col, fg=fg_col)

    def _open_follower_stats_dialog(self) -> None:
        def _after_reset() -> None:
            self._refresh_follower_stats_button()
            self._set_status("📈 Đã đặt lại mốc tăng Follow hôm nay.")

        dlg = FollowerStatsDialog(self.root, self.follower_stats, on_changed=_after_reset)
        self.root.wait_window(dlg)
        self._refresh_follower_stats_button()

    def _set_timer(self, p_id: int) -> None:
        prof = self.manager.get_profile(p_id)
        if not prof:
            return
        if self.timers.get(p_id) is not None:
            if messagebox.askyesno("Hủy hẹn giờ?", f"Profile '{prof.name}' đang có hẹn giờ tắt. Hủy hẹn giờ này?"):
                self.timers.cancel(p_id)
                self._set_status(f"Đã hủy hẹn giờ tắt của '{prof.name}'.")
            return
        dlg = TimerDialog(self.root, prof.name)
        self.root.wait_window(dlg)
        if dlg.deadline is not None:
            self.timers.set(p_id, dlg.deadline)
            self._set_status(f"Đã đặt hẹn giờ tắt '{prof.name}' sau {format_remaining(dlg.deadline - time.time())}.")

    def _wipe_profile(self, p_id: int) -> None:
        prof = self.manager.get_profile(p_id)
        if not prof:
            return
        if not messagebox.askyesno(
            "Xóa dữ liệu Profile?",
            f"Xóa toàn bộ phiên đăng nhập & cache của '{prof.name}'?\n(Lần mở sau sẽ cần đăng nhập lại TikTok)",
        ):
            return
        self._set_status(f"⏳ Đang xóa dữ liệu '{prof.name}'...")

        def _w() -> None:
            _, msg = self.manager.wipe_profile_data(p_id)
            self._ensure_all_profile_configs()
            if not self._closing:
                self.root.after(0, lambda: self._set_status(msg))

        threading.Thread(target=_w, daemon=True).start()

    def _delete_profile(self, p_id: int) -> None:
        if len(self.manager.profiles) <= 1:
            messagebox.showinfo("Thông báo", "Cần giữ lại ít nhất 1 Profile.")
            return
        prof = self.manager.get_profile(p_id)
        if not prof:
            return
        if not messagebox.askyesno("Xóa Profile?", f"Xóa vĩnh viễn Profile '{prof.name}' và toàn bộ dữ liệu của nó?"):
            return
        self.timers.cancel(p_id)

        def _w() -> None:
            _, msg = self.manager.delete_profile(p_id, remove_data=True)
            if not self._closing:
                self.root.after(
                    0,
                    lambda: (
                        self._rebuild_cards(),
                        self._select_profile(0),
                        self._set_status(msg),
                    ),
                )

        threading.Thread(target=_w, daemon=True).start()

    def _schedule_bg_poll(self) -> None:
        if self._closing:
            return
        if not self._poll_busy:
            self._poll_busy = True
            hide_overlay = bool(self.var_hide_overlay.get())
            g_cfg = dict(self.get_global_config() or {})
            preloads = list(self.get_preload_files() or [])
            threading.Thread(
                target=self._bg_poll_worker,
                args=(hide_overlay, g_cfg, preloads),
                daemon=True,
            ).start()
        self.root.after(2200, self._schedule_bg_poll)

    def get_follower_count(self, p_id: int) -> int | None:
        return self._follower_counts.get(int(p_id))

    def _check_follower_goal_for_profile(
        self,
        p_id: int,
        label: str,
        ipc_dir: Path,
        logs_dir: Path,
        cfg: dict[str, Any],
        state: dict[str, Any],
    ) -> None:
        ch = state.get("channel_info") if isinstance(state.get("channel_info"), dict) else {}
        uid = clean_unique_id(ch.get("unique_id", "")) or self._channel_ids.get(p_id, "")
        fc: int | None = None
        if uid:
            self._channel_ids[p_id] = uid
            ttl_ov = 45.0 if cfg.get("follower_goal_enabled") else None
            cstats = self.channel_cache.ensure_fresh_async(uid, ttl_override=ttl_ov) or {}
            if cstats.get("follower_count") is not None:
                try:
                    fc = int(cstats["follower_count"])
                except (TypeError, ValueError):
                    fc = None
        if fc is None and ch.get("follower_count") is not None:
            try:
                fc = int(ch["follower_count"])
            except (TypeError, ValueError):
                fc = None
        if fc is not None:
            self._follower_counts[p_id] = fc

        status = str(state.get("status") or "IDLE")
        hit = self.follower_goals.check(f"p_{p_id}", cfg, fc, status, uid)
        if not hit:
            return

        cur_f = hit["current_followers"]
        tgt_f = hit["target_followers"]
        uid_lbl = f"@{hit['unique_id']}" if hit["unique_id"] else label
        reason = f"Đạt {cur_f:,}/{tgt_f:,} follow ({uid_lbl})"

        self.monitor.get_watcher(f"p_{p_id}", label, ipc_dir, logs_dir).issue_command(
            "STOP_FOLLOWER_GOAL",
            {
                "current_followers": cur_f,
                "target_followers": tgt_f,
                "unique_id": hit["unique_id"],
                "reason": reason,
            },
        )
        append_event_log(
            ipc_dir,
            "FOLLOWER_GOAL_REACHED",
            f"🎯 Đã đạt mục tiêu Follow ({cur_f:,}/{tgt_f:,}) cho {uid_lbl} -> Gửi lệnh tắt LIVE & dừng tự phát lại!",
            hit,
        )

        token = str(cfg.get("telegram_bot_token") or "").strip()
        chat_id = str(cfg.get("telegram_chat_id") or "").strip()
        if token and chat_id:
            machine = str(cfg.get("machine_name") or "PC-LIVE")
            sender_lbl = f"{machine} [{label}]"
            threading.Thread(
                target=send_telegram_alert,
                args=(
                    token,
                    chat_id,
                    sender_lbl,
                    "ĐÃ ĐẠT MỤC TIÊU FOLLOW — ĐÃ DỪNG LIVE",
                    f"Kênh: {uid_lbl}\nFollow hiện tại: {cur_f:,} / Mục tiêu: {tgt_f:,}\n✅ Đã tắt phiên LIVE và dừng Auto-Restart (giữ nguyên cửa sổ Studio).",
                ),
                daemon=True,
            ).start()

    def _collect_violation_summary(
        self,
        p_id: int,
        ipc_dir: Path,
        logs_dir: Path,
        state: dict[str, Any],
        now: float,
    ) -> dict[str, Any]:
        ch = state.get("channel_info") if isinstance(state.get("channel_info"), dict) else {}
        uid = clean_unique_id(ch.get("unique_id", "")) or self._channel_ids.get(p_id, "")
        pkey = f"p_{p_id}"
        self.violation_tracker.ingest_events_file(ipc_dir / "events.jsonl", profile_key=pkey, active_uid=uid)

        tk_30d: int | None = None
        if now - self._last_vio_log_scan.get(p_id, 0.0) >= 30.0:
            self._last_vio_log_scan[p_id] = now
            tk_30d = parse_tiktok_30d_suspensions_from_logs(logs_dir)

        vsum = state.get("violation_summary") if isinstance(state.get("violation_summary"), dict) else {}
        tk_rec = vsum.get("tiktok_record_count")
        if not isinstance(tk_rec, int) or isinstance(tk_rec, bool):
            tk_rec = None
        if tk_30d is not None or tk_rec is not None:
            self.violation_tracker.update_tiktok_meta(
                uid, pkey, tiktok_30d_suspensions=tk_30d, tiktok_record_count=tk_rec
            )
        return self.violation_tracker.get_summary(uid, pkey)

    def _bg_poll_worker(
        self,
        hide_overlay: bool,
        g_cfg: dict[str, Any],
        preloads: list[Path],
    ) -> None:
        try:
            now = time.time()
            if hide_overlay and (now - self._last_overlay_hide >= 5.0):
                self._last_overlay_hide = now
                hide_floating_overlays()

            if g_cfg.get("auto_rehook", True) and (now - self._last_rehook_check >= 30.0):
                self._last_rehook_check = now
                target_preloads = list(preloads)
                if self.discover_preloads:
                    try:
                        for pr in self.discover_preloads() or []:
                            if pr not in target_preloads:
                                target_preloads.append(pr)
                    except Exception:
                        pass
                self.monitor.check_auto_rehook(True, target_preloads)

            for due_id in self.timers.pop_due(now):
                self.manager.stop_profile(due_id)

            orig_running, running_ids, ram_map, pid_map = self.manager.get_running_status_details()
            states: dict[int, dict[str, Any]] = {}
            cfgs: dict[int, dict[str, Any]] = {}
            vio_summaries: dict[int, dict[str, Any]] = {}

            ipc0, logs0 = self._default_ipc_and_logs()
            cfg0 = safe_read_json(ipc0 / "config.json", default=dict(g_cfg))
            cfgs[0] = cfg0
            states[0] = self.monitor.get_watcher("p_0", "Studio Gốc", ipc0, logs0).poll_once(cfg0)
            self._check_follower_goal_for_profile(0, "Studio Gốc", ipc0, logs0, cfg0, states[0])
            vio_summaries[0] = self._collect_violation_summary(0, ipc0, logs0, states[0], now)

            for prof in list(self.manager.profiles):
                # Auto-recover if TikTok's auto-updater relaunched this clone without --user-data-dir
                leak_alert_path = prof.ipc_dir / "relaunch_leak_alert.json"
                if leak_alert_path.exists():
                    leak_doc = safe_read_json(leak_alert_path, default={})
                    try:
                        leak_alert_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    det_ms = int(leak_doc.get("detected_at") or 0)
                    if leak_doc.get("leaked") and (det_ms <= 0 or (now * 1000 - det_ms) < 120_000):
                        self._recover_leaked_profile_async(prof.id, prof.name, prof.ipc_dir)

                cfg_p = safe_read_json(prof.ipc_dir / "config.json", default=default_config())
                if not cfg_p.get("telegram_bot_token") and g_cfg.get("telegram_bot_token"):
                    cfg_p["telegram_bot_token"] = g_cfg.get("telegram_bot_token", "")
                    cfg_p["telegram_chat_id"] = g_cfg.get("telegram_chat_id", "")
                    cfg_p["machine_name"] = g_cfg.get("machine_name", "PC-LIVE")
                cfgs[prof.id] = cfg_p
                states[prof.id] = self.monitor.get_watcher(
                    f"p_{prof.id}", prof.name, prof.ipc_dir, prof.logs_dir
                ).poll_once(cfg_p)
                self._check_follower_goal_for_profile(
                    prof.id, prof.name, prof.ipc_dir, prof.logs_dir, cfg_p, states[prof.id]
                )
                vio_summaries[prof.id] = self._collect_violation_summary(
                    prof.id, prof.ipc_dir, prof.logs_dir, states[prof.id], now
                )

            # Evaluate Auto-Minimize on LIVE & RAM Watchdog per profile
            profile_meta_rows: list[tuple[int, str, Path, Path, bool]] = [
                (0, "Studio Gốc", ipc0, logs0, orig_running)
            ] + [
                (p.id, p.name, p.ipc_dir, p.logs_dir, p.id in running_ids)
                for p in list(self.manager.profiles)
            ]
            for pid_row, lbl_row, ipc_row, logs_row, is_run_row in profile_meta_rows:
                st_row = states.get(pid_row) or {}
                cfg_row = cfgs.get(pid_row) or {}
                ar_st = str(st_row.get("status") or "IDLE").upper()
                live_row = is_run_row and (ar_st == "LIVE" or bool(st_row.get("is_live")))

                if self.auto_minimize.evaluate(
                    pid_row,
                    is_live=live_row,
                    enabled=bool(cfg_row.get("auto_minimize_on_live", False)),
                    now=now,
                ):
                    target_pids = pid_map.get(pid_row)
                    if target_pids:
                        cnt_min = minimize_studio_windows(target_pids)
                        if cnt_min > 0:
                            append_event_log(
                                ipc_row,
                                "AUTO_MINIMIZED_ON_LIVE",
                                f"⬇ Đã tự động thu gọn cửa sổ '{lbl_row}' sau 5s lên LIVE để nhẹ máy.",
                                {"minimized": cnt_min},
                            )

                if is_run_row and pid_row not in self._ram_recycling:
                    hit_ram = self.ram_watchdog.evaluate(
                        pid_row,
                        ram_mb=ram_map.get(pid_row, 0.0),
                        status=ar_st,
                        enabled=bool(cfg_row.get("ram_watchdog_enabled", False)),
                        limit_mb=int(cfg_row.get("ram_watchdog_limit_mb", 2500) or 2500),
                        now=now,
                    )
                    if hit_ram:
                        self._recycle_profile_for_ram(pid_row, lbl_row, ipc_row, logs_row, hit_ram)

            if not self._closing:
                try:
                    self.root.after(
                        0,
                        lambda: self._apply_poll_ui(
                            now, orig_running, running_ids, states, cfgs, vio_summaries, ram_map
                        ),
                    )
                except (tk.TclError, RuntimeError):
                    pass
        finally:
            self._poll_busy = False

    def _recover_leaked_profile_async(self, p_id: int, label: str, ipc_dir: Path) -> None:
        """Close stray --update_relaunch Studio Gốc process and reopen the clone cleanly on the new version."""
        pid = int(p_id)
        if pid in self._ram_recycling:
            return
        self._ram_recycling.add(pid)
        if not self._closing:
            try:
                self.root.after(
                    0,
                    lambda: self._set_status(
                        f"🛡 [{label}] TikTok vừa tự cập nhật làm rơi profile -> Đang tự đóng bản lạc và mở lại đúng '{label}'..."
                    ),
                )
            except (tk.TclError, RuntimeError):
                pass

        def _worker() -> None:
            try:
                kill_leaked_relaunch_processes()
                time.sleep(1.5)
                ok, msg = self.manager.launch_profile(pid)
                append_event_log(
                    ipc_dir,
                    "PROFILE_LEAK_RECOVERED" if ok else "PROFILE_LEAK_RECOVER_ERROR",
                    f"🛡 Tự động khôi phục '{label}' sau bản cập nhật TikTok: {msg}",
                    {"ok": ok},
                )
                if not self._closing:
                    try:
                        self.root.after(0, lambda m=msg: self._set_status(f"🛡 [{label}] {m}"))
                    except (tk.TclError, RuntimeError):
                        pass
            finally:
                self._ram_recycling.discard(pid)

        threading.Thread(target=_worker, name=f"LeakRecover-{pid}", daemon=True).start()

    def _apply_poll_ui(
        self,
        now: float,
        orig_running: bool,
        running_ids: set[int],
        states: dict[int, dict[str, Any]],
        cfgs: dict[int, dict[str, Any]] | None = None,
        vio_summaries: dict[int, dict[str, Any]] | None = None,
        ram_map: dict[int, float] | None = None,
    ) -> None:
        if self._closing:
            return
        cfgs = cfgs or {}
        vio_summaries = vio_summaries or {}
        ram_map = ram_map or {}
        self._last_profile_states = dict(states or {})
        total_live_viewers = 0
        any_live_viewers = False
        for pid, wd in self._cards.items():
            is_run = orig_running if pid == 0 else (pid in running_ids)
            cfg = cfgs.get(pid) or {}
            ram_mb = float(ram_map.get(pid, 0.0) or 0.0)
            ram_str = format_ram_mb(ram_mb) if is_run and ram_mb > 0 else ""
            if is_run:
                lim_mb = max(800, int(cfg.get("ram_watchdog_limit_mb", 2500) or 2500))
                run_fg = C_RED if ram_mb >= lim_mb else (C_AMBER if ram_mb >= lim_mb * 0.85 else C_GREEN)
                run_txt = f"● Đang chạy • {ram_str}" if ram_str else "● Đang chạy"
            else:
                run_fg = C_SUB
                run_txt = "○ Đã tắt"
            wd["lbl_run"].configure(text=run_txt, fg=run_fg)
            lbl_vio = wd.get("lbl_vio")
            if lbl_vio is not None:
                v_txt, v_fg = format_violation_badge(vio_summaries.get(pid))
                lbl_vio.configure(text=v_txt, fg=v_fg)
            st = states.get(pid) or {}
            ar_status = str(st.get("status") or "IDLE")
            is_live_now = ar_status == "LIVE" or bool(st.get("is_live"))
            self._is_live_map[pid] = is_live_now
            btn_live = wd.get("btn_live")
            if btn_live:
                if pid in self._pending_auto_live:
                    btn_live.configure(text="⏳ Đang mở...", bg=C_AMBER)
                elif is_live_now:
                    btn_live.configure(text="⏹ Dừng LIVE", bg="#b91c1c")
                else:
                    btn_live.configure(text="🔴 Phát LIVE", bg="#fe2c55")
            btn_image = wd.get("btn_image")
            if btn_image:
                if not is_run:
                    img_vis = False
                    self._image_visible_map[pid] = False
                    self._image_toggle_hold_until.pop(pid, None)
                else:
                    reported_vis = bool(
                        st.get("hidden_image_visible")
                        or st.get("image_flash_showing")
                        or st.get("image_manual_showing")
                    )
                    hold_until = self._image_toggle_hold_until.get(pid, 0.0)
                    if now < hold_until and reported_vis != bool(self._image_visible_map.get(pid, False)):
                        img_vis = bool(self._image_visible_map.get(pid, False))
                    else:
                        img_vis = reported_vis
                        self._image_visible_map[pid] = img_vis
                        if hold_until > 0.0:
                            self._image_toggle_hold_until.pop(pid, None)
                btn_image.configure(
                    text="🙈 Đang hiện" if img_vis else "🖼️ Hiện ảnh",
                    bg="#d97706" if img_vis else "#4c1d95",
                )
            rcnt = int(st.get("restart_count_total") or 0)
            ch = st.get("channel_info") if isinstance(st.get("channel_info"), dict) else {}
            uid = clean_unique_id(ch.get("unique_id", "")) or self._channel_ids.get(pid, "")
            if uid:
                self._channel_ids[pid] = uid
            cstats = self.channel_cache.get_cached(uid) if uid else None
            cstats = cstats or {}
            fc_raw = cstats.get("follower_count") if cstats.get("follower_count") is not None else ch.get("follower_count")
            hc_raw = cstats.get("heart_count")
            prof_obj = self.manager.get_profile(pid) if pid != 0 else None
            prof_name = "Studio Gốc" if pid == 0 else (prof_obj.name if prof_obj else f"Profile #{pid}")
            today_fl_delta: int | None = None
            if fc_raw is not None and not isinstance(fc_raw, bool):
                today_fl_delta = self.follower_stats.record(
                    uid, fc_raw, profile_key=f"p_{pid}", profile_name=prof_name
                )
            elif uid:
                today_fl_delta = self.follower_stats.get_today_delta(uid, profile_key=f"p_{pid}")
            ls = st.get("live_stats") if isinstance(st.get("live_stats"), dict) else {}
            if is_live_now and ls.get("viewers") is not None and not isinstance(ls.get("viewers"), bool):
                try:
                    total_live_viewers += max(0, int(ls["viewers"]))
                    any_live_viewers = True
                except (TypeError, ValueError):
                    pass

            r1_left, r1_right, r2_text, r2_color = format_profile_metrics_lines(
                uid=uid,
                ar_status="LIVE" if (is_live_now and ar_status != "PAUSED_GOAL") else ar_status,
                restart_count=rcnt,
                live_stats=ls,
                follower_count=fc_raw,
                heart_count=hc_raw,
                follower_goal_enabled=bool(cfg.get("follower_goal_enabled")),
                follower_goal_target=cfg.get("follower_goal_target", 1000),
                follower_today_delta=today_fl_delta,
            )
            wd["lbl_chan"].configure(text=r1_left)
            wd["lbl_ar"].configure(
                text=r1_right,
                fg=C_GREEN if (ar_status == "PAUSED_GOAL" or is_live_now) else (C_RED if "PAUSED" in ar_status else C_SUB),
            )
            lbl_metrics = wd.get("lbl_metrics")
            if lbl_metrics is not None:
                lbl_metrics.configure(text=r2_text, fg=r2_color)

            ralert = st.get("restriction_alert") if isinstance(st.get("restriction_alert"), dict) else None
            if ar_status == "PAUSED_GOAL":
                wd["lbl_alert"].configure(text="🎯 ĐỦ FOLLOW", bg=C_GREEN)
                wd["lbl_alert"].pack(side=tk.LEFT, padx=(6, 0))
            elif ralert and ralert.get("active"):
                sev = ralert.get("severity", "ALERT")
                wd["lbl_alert"].configure(text=f"⚠ {sev}", bg=C_RED)
                wd["lbl_alert"].pack(side=tk.LEFT, padx=(6, 0))
            else:
                wd["lbl_alert"].pack_forget()

            rem = self.timers.remaining(pid, now)
            if rem is not None:
                wd["lbl_timer"].configure(text=f"⏰ Hẹn giờ tắt còn: {format_remaining(rem)}")
                wd["lbl_timer"].pack(anchor=tk.W, before=wd["btns"])
            else:
                wd["lbl_timer"].pack_forget()

        self._refresh_follower_stats_button()
        if hasattr(self, "lbl_list_title"):
            if any_live_viewers:
                self.lbl_list_title.configure(text=f"📋 DANH SÁCH PROFILE • 👁 {_fmt_metric(total_live_viewers)}")
            else:
                self.lbl_list_title.configure(text="📋 DANH SÁCH PROFILE")

    def shutdown(self) -> None:
        self._closing = True
        if self._batch_live_cancel is not None:
            self._batch_live_cancel.set()
            self._batch_live_cancel = None
        for pid in list(self._pending_auto_live.keys()):
            self._cancel_pending_auto_live(pid)
        stop_all_proxy_forwarders()
