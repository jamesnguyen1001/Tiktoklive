import argparse
import ctypes
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from core.channel_info import sanitize_follower_target
from core.chat_config import (
    parse_comment_lines,
    parse_greeting_list,
    sanitize_chat_intervals,
)
from core.manager_core import (
    append_event_log,
    atomic_write_json,
    check_hook_status,
    compute_events_signature,
    default_config,
    discover_tiktok_studio_paths,
    get_appdata_dir,
    get_ipc_dir,
    install_hook_to_preload,
    is_hook_up_to_date,
    is_tiktok_studio_running,
    read_recent_events,
    restart_tiktok_studio,
    run_elevated_hook_action,
    safe_read_json,
    uninstall_hook_from_preload,
)
from core.monitor_service import LogWatcher, send_telegram_alert
from core.marquee_overlay import (
    DEFAULT_MARQUEE_IDLE_TEXT,
    DEFAULT_MARQUEE_PORT,
    DEFAULT_MARQUEE_TEMPLATE,
    MarqueeOverlayServer,
)
from core.multi_profile_ui import MultiProfileTabController
from core.paths import app_data_dir
from core.title_rotation import get_title_summary, parse_title_lines, pick_next_title
from core.updater import (
    bump_patch_version,
    check_for_update,
    download_and_apply_update,
    is_git_repo_dir,
    publish_update_to_github,
    read_local_version,
)
from core.image_library import get_image_library_summary, pick_next_image
from core.system_monitor import SystemHealthMonitor
from core.video_library import get_library_summary, pick_next_video

BASE_DIR = Path(__file__).resolve().parent
HOOK_JS_PATH = BASE_DIR / "hook" / "auto_restart_hook.js"

STATUS_LABELS_VI = {
    "IDLE": ("⚪ ĐANG CHỜ (Chưa phát LIVE)", "#00f2ea"),
    "LIVE": ("🟢 ĐANG CANH LIVE (Hoạt động ngầm 100%)", "#00e676"),
    "STOPPING": ("🟠 ĐANG TẮT LIVE TỰ ĐỘNG...", "#ffb800"),
    "WAITING_COOLDOWN": ("⏳ ĐANG ĐẾM NGƯỢC NGHỈ CHỜ PHÁT LẠI", "#ffb800"),
    "STARTING": ("🔵 ĐANG TỰ ĐỘNG PHÁT LIVE LẠI...", "#00f2ea"),
    "PAUSED_BREAKER": ("🔴 CẦU CHÌ NGẮT MẠCH (Tạm dừng bảo vệ kênh)", "#ff3b5c"),
    "PAUSED_FATAL": ("🚨 DỪNG KHẨN CẤP (Captcha / Khóa LIVE)", "#ff3b5c"),
    "PAUSED_GOAL": ("🎯 ĐÃ ĐẠT MỤC TIÊU FOLLOW (Đã dừng LIVE — Không tự bật lại)", "#00e676"),
}


def enable_windows_dpi_awareness() -> None:
    """Prevent Windows 10/11 125%-150% laptop scaling from blowing up the Tkinter window."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def compute_adaptive_window_geometry(screen_w: int, screen_h: int) -> tuple[int, int, int, int]:
    """Compute comfortable window (w, h, x, y) that fits both 1366x768 laptops and 1080p+ desktops."""
    sw = max(800, int(screen_w or 1366))
    sh = max(600, int(screen_h or 768))
    w = min(940, max(640, int(sw * 0.90)))
    h = min(840, max(500, int(sh * 0.85)))
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h - 40) // 2)
    return w, h, x, y


class TikTokAutoRestartApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.local_version_info = read_local_version(BASE_DIR)
        self._latest_update_info = None
        self._update_busy = False
        ver_str = self.local_version_info.get("version", "2.3.0")
        self.root.title(f"TikTok LIVE Studio - Auto Restart, Kho Video & Tương Tác Chat (v{ver_str} Multi-VM)")
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w, h, x, y = compute_adaptive_window_geometry(sw, sh)
        if sw >= 1280:
            w = min(1260, sw - 60)
            x = max(0, (sw - w) // 2)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(600, 440)
        self.root.resizable(True, True)
        self.root.configure(bg="#12141c")

        self.appdata_dir = get_appdata_dir()
        self.ipc_dir = get_ipc_dir(self.appdata_dir)
        self.active_profile_id = 0
        self.active_profile_label = "🏠 Studio Gốc (Mặc định)"
        self.config_path = self.ipc_dir / "config.json"
        self.video_state_path = self.ipc_dir / "video_state.json"
        self.image_state_path = self.ipc_dir / "image_state.json"
        self.title_state_path = self.ipc_dir / "title_state.json"

        self.config = default_config()
        saved_cfg = safe_read_json(self.config_path, default=None)
        if saved_cfg:
            self.config.update(saved_cfg)
        else:
            atomic_write_json(self.config_path, self.config)

        extra_roots = [Path(self.config["custom_install_dir"])] if self.config.get("custom_install_dir") else None
        self.studio_info = discover_tiktok_studio_paths(extra_search_roots=extra_roots)
        self.watcher = LogWatcher(
            ipc_dir=self.ipc_dir,
            logs_dir=self.appdata_dir / "logs",
            hook_js_path=HOOK_JS_PATH,
            discover_fn=self._discover_preloads_for_watcher,
            rescan_interval_sec=30.0,
            async_alerts=True,
        )
        self._last_event_sig = None
        self._last_proc_check_ts = 0.0
        self._last_studio_running = False
        self._active_is_live = False
        self._active_preview_on = True
        self._last_video_summary_ts = 0.0
        self.sys_monitor = SystemHealthMonitor()
        self._last_sys_health_ts = 0.0
        self._tg_token_visible = False

        self._default_ipc_dir = self.ipc_dir
        self.marquee_server = MarqueeOverlayServer(
            ipc_dir=self.ipc_dir,
            config_getter=lambda: (
                self.config
                if self.active_profile_id == 0
                else safe_read_json(self._default_ipc_dir / "config.json", default=default_config())
            ),
            port=int(self.config.get("marquee_port", DEFAULT_MARQUEE_PORT) or DEFAULT_MARQUEE_PORT),
        )
        try:
            self.marquee_server.start()
        except Exception:
            pass

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_window)
        self._refresh_hook_status_ui()
        self._refresh_video_summary_ui()
        self._refresh_hidden_image_summary_ui()
        self._refresh_title_summary_ui()
        self.root.after(2500, self._check_update_background)
        self._poll_loop()

    def _build_ui(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TFrame", background="#12141c")
        style.configure("Card.TFrame", background="#1b1e2b")
        style.configure("TLabel", background="#1b1e2b", foreground="#e8eaf0", font=("Segoe UI", 10))
        style.configure("Header.TLabel", background="#12141c", foreground="#00f2ea", font=("Segoe UI", 12, "bold"))
        style.configure("Section.TLabel", background="#1b1e2b", foreground="#00f2ea", font=("Segoe UI", 10, "bold"))
        style.configure("TNotebook", background="#12141c", borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            background="#1b1e2b",
            foreground="#9ea4b8",
            padding=(14, 6),
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#232738")],
            foreground=[("selected", "#00f2ea")],
        )

        # Top Header
        header_frame = ttk.Frame(self.root)
        header_frame.pack(fill=tk.X, padx=16, pady=(12, 6))
        ttk.Label(
            header_frame,
            text="⚡ TIKTOK LIVE MANAGER — ĐA LUỒNG & AUTO-RESTART",
            style="Header.TLabel",
        ).pack(side=tk.LEFT)
        self.lbl_active_profile = tk.Label(
            header_frame,
            text=f"  [Đang cấu hình: {self.active_profile_label}]",
            bg="#12141c",
            fg="#fbbf24",
            font=("Segoe UI", 9, "bold"),
        )
        self.lbl_active_profile.pack(side=tk.LEFT, padx=(8, 0))
        self.btn_update = tk.Button(
            header_frame,
            text=f"⬆️ Kiểm tra Update (v{self.local_version_info.get('version', '2.3.0')})",
            command=self._on_check_update_click,
            bg="#2d3246",
            fg="#00f2ea",
            activebackground="#3b425c",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )
        self.btn_update.pack(side=tk.RIGHT)

        self.btn_publish_update = None
        if is_git_repo_dir(BASE_DIR):
            self.btn_publish_update = tk.Button(
                header_frame,
                text="🚀 Đẩy bản mới lên GitHub",
                command=self._on_publish_update_click,
                bg="#7c4dff",
                fg="#ffffff",
                activebackground="#651fff",
                activeforeground="#ffffff",
                relief=tk.FLAT,
                padx=10,
                pady=4,
                cursor="hand2",
                font=("Segoe UI", 9, "bold"),
            )
            self.btn_publish_update.pack(side=tk.RIGHT, padx=(0, 8))

        self.lbl_sys_health = tk.Label(
            header_frame,
            text="💻 CPU --% • RAM --/-- GB",
            bg="#1b1e2b",
            fg="#00e676",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=4,
        )
        self.lbl_sys_health.pack(side=tk.RIGHT, padx=(0, 8))

        # 2-Column Master-Detail Layout: Left = Persistent Profile List | Right = Per-Profile Config & Tabs
        self.main_paned = tk.PanedWindow(
            self.root,
            orient=tk.HORIZONTAL,
            bg="#12141c",
            sashwidth=6,
            sashrelief=tk.FLAT,
            bd=0,
        )
        self.main_paned.pack(fill=tk.BOTH, expand=True)

        left_pane = tk.Frame(self.main_paned, bg="#12141c", width=410)
        right_pane = tk.Frame(self.main_paned, bg="#12141c")
        self.main_paned.add(left_pane, minsize=340, width=415)
        self.main_paned.add(right_pane, minsize=500)

        self.multi_profile_ctrl = MultiProfileTabController(
            root=self.root,
            parent_frame=left_pane,
            hook_js_path=HOOK_JS_PATH,
            launcher_script=Path(__file__).resolve(),
            marquee_server=self.marquee_server,
            on_select_profile=self._switch_active_profile,
            on_apply_config_all=self._apply_config_to_all_profiles,
            get_global_config=lambda: self.config,
            get_preload_files=lambda: list(self.studio_info.get("preload_files") or []),
            on_save_active_config=self._save_config_from_ui,
            discover_preloads=self._discover_preloads_for_watcher,
        )

        # Prominent per-profile banner at top of Right Pane
        right_banner = tk.Frame(right_pane, bg="#1b1e2b", padx=12, pady=7)
        right_banner.pack(fill=tk.X, padx=(6, 12), pady=(6, 4))
        self.lbl_right_profile = tk.Label(
            right_banner,
            text=f"⚙ CẤU HÌNH RIÊNG: {self.active_profile_label}",
            bg="#1b1e2b",
            fg="#fbbf24",
            font=("Segoe UI", 10, "bold"),
        )
        self.lbl_right_profile.pack(side=tk.LEFT)
        tk.Button(
            right_banner,
            text="📋 Áp dụng tất cả Profile",
            command=self._apply_config_to_all_profiles,
            bg="#6d28d9",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 8, "bold"),
        ).pack(side=tk.RIGHT)
        self.btn_edit_profile_proxy = tk.Button(
            right_banner,
            text="🌐 Sửa Proxy / Profile",
            command=self._on_edit_active_profile_click,
            bg="#2563eb",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 8, "bold"),
        )
        # Shown only when a cloned Profile (#1, #2...) is selected

        # Scrollable right-pane body container (vertical + auto horizontal)
        body_outer = ttk.Frame(right_pane, style="TFrame")
        body_outer.pack(fill=tk.BOTH, expand=True)
        body_outer.grid_rowconfigure(0, weight=1)
        body_outer.grid_columnconfigure(0, weight=1)

        self.main_canvas = tk.Canvas(
            body_outer,
            bg="#12141c",
            highlightthickness=0,
            bd=0,
        )
        self.v_scroll = ttk.Scrollbar(body_outer, orient=tk.VERTICAL, command=self.main_canvas.yview)
        self.h_scroll = ttk.Scrollbar(body_outer, orient=tk.HORIZONTAL, command=self.main_canvas.xview)
        self.main_canvas.configure(
            yscrollcommand=self.v_scroll.set,
            xscrollcommand=self.h_scroll.set,
        )
        self.main_canvas.grid(row=0, column=0, sticky="nsew")
        self.v_scroll.grid(row=0, column=1, sticky="ns")
        self.h_scroll.grid(row=1, column=0, sticky="ew")

        self.content_frame = ttk.Frame(self.main_canvas, style="TFrame")
        self._canvas_window_id = self.main_canvas.create_window(
            (0, 0),
            window=self.content_frame,
            anchor="nw",
        )

        def _sync_scroll_layout(_event=None):
            try:
                self.content_frame.update_idletasks()
                canvas_w = max(self.main_canvas.winfo_width(), 1)
                canvas_h = max(self.main_canvas.winfo_height(), 1)
                req_w = max(self.content_frame.winfo_reqwidth(), 1)
                req_h = max(self.content_frame.winfo_reqheight(), 1)
                target_w = max(canvas_w, req_w)
                target_h = max(canvas_h, req_h + 20)
                # Do NOT hard-lock height on canvas window so content_frame always preserves true height!
                self.main_canvas.itemconfigure(self._canvas_window_id, width=target_w)
                self.main_canvas.configure(scrollregion=(0, 0, target_w, target_h))
                if canvas_w > 10 and req_w > canvas_w + 4:
                    self.h_scroll.grid(row=1, column=0, sticky="ew")
                elif canvas_w > 10:
                    self.h_scroll.grid_remove()
            except Exception:
                pass

        self._sync_scroll_layout = _sync_scroll_layout
        self.content_frame.bind("<Configure>", lambda _e: self.root.after_idle(_sync_scroll_layout))
        self.main_canvas.bind("<Configure>", lambda _e: self.root.after_idle(_sync_scroll_layout))

        def _on_mousewheel(event):
            try:
                step = -1 if event.delta > 0 else 1
                w = event.widget
                if isinstance(w, tk.Text):
                    t_top, t_bot = w.yview()
                    can_scroll_text = (t_top, t_bot) != (0.0, 1.0)
                    if can_scroll_text and not ((step < 0 and t_top <= 0.0) or (step > 0 and t_bot >= 1.0)):
                        return
                c_top, c_bot = self.main_canvas.yview()
                if (c_top, c_bot) == (0.0, 1.0):
                    return
                self.main_canvas.yview_scroll(step * 3, "units")
            except Exception:
                pass

        def _on_shift_mousewheel(event):
            try:
                c_left, c_right = self.main_canvas.xview()
                if (c_left, c_right) == (0.0, 1.0):
                    return
                step = -1 if event.delta > 0 else 1
                self.main_canvas.xview_scroll(step * 3, "units")
            except Exception:
                pass

        self.root.bind_all("<MouseWheel>", _on_mousewheel)
        self.root.bind_all("<Shift-MouseWheel>", _on_shift_mousewheel)
        self.root.after(120, _sync_scroll_layout)

        # 1. Path & Hook Installation Card
        card_hook = ttk.Frame(self.content_frame, style="Card.TFrame", padding=12)
        card_hook.pack(fill=tk.X, padx=16, pady=6)

        ttk.Label(card_hook, text="1. Đường dẫn TikTok LIVE Studio & Trạng thái Hook (Tương thích mọi máy & VM)", style="Section.TLabel").pack(anchor=tk.W)

        path_row = ttk.Frame(card_hook, style="Card.TFrame")
        path_row.pack(fill=tk.X, pady=(6, 4))
        ttk.Label(path_row, text="Thư mục cài đặt:").pack(side=tk.LEFT)
        self.path_var = tk.StringVar(value=str(self.studio_info.get("install_dir") or "Chưa tìm thấy"))
        path_entry = tk.Entry(
            path_row,
            textvariable=self.path_var,
            bg="#262a3b",
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 9),
        )
        path_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8, ipady=3)
        tk.Button(
            path_row,
            text="Chọn thư mục...",
            command=self._choose_custom_dir,
            bg="#32374d",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            cursor="hand2",
        ).pack(side=tk.LEFT)

        hook_status_row = ttk.Frame(card_hook, style="Card.TFrame")
        hook_status_row.pack(fill=tk.X, pady=(4, 4))
        self.hook_status_label = tk.Label(
            hook_status_row,
            text="Đang kiểm tra Hook...",
            bg="#1b1e2b",
            fg="#ffb800",
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        )
        self.hook_status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        hook_btn_row = ttk.Frame(card_hook, style="Card.TFrame")
        hook_btn_row.pack(fill=tk.X, pady=(2, 2))

        tk.Button(
            hook_btn_row,
            text="✅ Kích hoạt / Cập nhật Hook",
            command=self._on_install_hook_click,
            bg="#00c853",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=14,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            hook_btn_row,
            text="🔄 Khởi động lại TikTok LIVE Studio",
            command=self._on_restart_studio_click,
            bg="#2d3246",
            fg="#00f2ea",
            relief=tk.FLAT,
            padx=12,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            hook_btn_row,
            text="Khôi phục gốc (Gỡ Hook)",
            command=self._on_uninstall_hook_click,
            bg="#3a3d4d",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT)

        # Per-Profile 5-Tab Notebook (all tabs belong strictly to the selected profile on the left!)
        self.notebook = ttk.Notebook(self.content_frame)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=12, pady=(6, 12))

        tab_restart = ttk.Frame(self.notebook, style="TFrame")
        tab_video_logs = ttk.Frame(self.notebook, style="TFrame")
        tab_chat = ttk.Frame(self.notebook, style="TFrame")
        tab_marquee = ttk.Frame(self.notebook, style="TFrame")
        tab_titles = ttk.Frame(self.notebook, style="TFrame")
        self.notebook.add(tab_restart, text="⚡ Auto-Restart & Trạng thái")
        self.notebook.add(tab_video_logs, text="🎬 Kho Video & Nhật Ký")
        self.notebook.add(tab_chat, text="💬 Tương Tác Chat Tự Động")
        self.notebook.add(tab_marquee, text="✨ Chữ Chạy LIVE")
        self.notebook.add(tab_titles, text="📝 Tiêu Đề LIVE")
        self.notebook.bind("<<NotebookTabChanged>>", lambda _e: self.root.after_idle(self._sync_scroll_layout))

        # 2. Live Status & Real-time Countdown Card (inside Tab 1: Auto-Restart)
        card_state = ttk.Frame(tab_restart, style="Card.TFrame", padding=12)
        card_state.pack(fill=tk.X, pady=(6, 6))

        ttk.Label(card_state, text="2. Trạng thái Hoạt động Thời gian thực (Ẩn/Minimize cửa sổ vẫn chạy 100%)", style="Section.TLabel").pack(anchor=tk.W)

        state_grid = ttk.Frame(card_state, style="Card.TFrame")
        state_grid.pack(fill=tk.X, pady=(6, 4))

        self.state_banner = tk.Label(
            state_grid,
            text="⚪ ĐANG CHỜ KẾT NỐI VỚI TIKTOK LIVE STUDIO...",
            bg="#232738",
            fg="#00f2ea",
            font=("Segoe UI", 12, "bold"),
            padx=14,
            pady=8,
            anchor="w",
        )
        self.state_banner.pack(fill=tk.X, pady=(0, 6))

        metrics_row = ttk.Frame(card_state, style="Card.TFrame")
        metrics_row.pack(fill=tk.X)

        self.lbl_countdown = tk.Label(
            metrics_row,
            text="⏱ Đếm ngược: 0s",
            bg="#1b1e2b",
            fg="#ffb800",
            font=("Segoe UI", 10, "bold"),
        )
        self.lbl_countdown.pack(side=tk.LEFT, padx=(0, 20))

        self.lbl_restarts = tk.Label(
            metrics_row,
            text="🔁 Tổng lần phát lại: 0 (Trong 1h qua: 0)",
            bg="#1b1e2b",
            fg="#e8eaf0",
            font=("Segoe UI", 10),
        )
        self.lbl_restarts.pack(side=tk.LEFT, padx=(0, 20))

        self.lbl_live_viewers = tk.Label(
            metrics_row,
            text="👁 Đang xem: --",
            bg="#1b1e2b",
            fg="#9ea4b8",
            font=("Segoe UI", 10, "bold"),
        )
        self.lbl_live_viewers.pack(side=tk.LEFT)

        heartbeat_row = ttk.Frame(card_state, style="Card.TFrame")
        heartbeat_row.pack(fill=tk.X, pady=(4, 0))

        self.lbl_heartbeat = tk.Label(
            heartbeat_row,
            text="💓 Tín hiệu Hook: Đang chờ...",
            bg="#1b1e2b",
            fg="#9ea4b8",
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self.lbl_heartbeat.pack(side=tk.LEFT, fill=tk.X, expand=True)

        action_row = ttk.Frame(card_state, style="Card.TFrame")
        action_row.pack(fill=tk.X, pady=(8, 0))

        self.btn_toggle_live_main = tk.Button(
            action_row,
            text="🔴 Phát LIVE",
            command=self._on_toggle_live_main_click,
            bg="#fe2c55",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=14,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )
        self.btn_toggle_live_main.pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            action_row,
            text="🚀 TEST TẮT LIVE & PHÁT LẠI NGAY (Nghỉ 30s)",
            command=self._on_test_restart_click,
            bg="#d97706",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            action_row,
            text="⏹ Hủy Đếm Ngược",
            command=lambda: self.watcher.issue_command("CANCEL_COOLDOWN"),
            bg="#3a3d4d",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            action_row,
            text="🔓 Mở khóa Cầu chì (Reset Breaker)",
            command=self._on_reset_breaker_click,
            bg="#2d3246",
            fg="#00f2ea",
            relief=tk.FLAT,
            padx=12,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=(0, 8))

        self.btn_toggle_preview = tk.Button(
            action_row,
            text="⚡ Tắt Preview",
            command=self._on_toggle_preview_click,
            bg="#2d3246",
            fg="#ffe066",
            relief=tk.FLAT,
            padx=10,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )
        self.btn_toggle_preview.pack(side=tk.LEFT)

        # 3. Configuration & Circuit Breaker & Telegram Card (inside Tab 1: Auto-Restart)
        card_cfg = ttk.Frame(tab_restart, style="Card.TFrame", padding=12)
        card_cfg.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(card_cfg, text="3. Cấu hình Thời gian nghỉ (30s), Cầu chì Bảo vệ Kênh & Cảnh báo Telegram (Multi-VM)", style="Section.TLabel").pack(anchor=tk.W)

        row1 = ttk.Frame(card_cfg, style="Card.TFrame")
        row1.pack(fill=tk.X, pady=(6, 4))

        self.var_enabled = tk.BooleanVar(value=bool(self.config.get("enabled", True)))
        tk.Checkbutton(
            row1,
            text="Bật Tự động Tắt & Phát lại khi bị hạn chế",
            variable=self.var_enabled,
            bg="#1b1e2b",
            fg="#00e676",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00e676",
            font=("Segoe UI", 10, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 16))

        ttk.Label(row1, text="Thời gian nghỉ (giây):").pack(side=tk.LEFT)
        self.var_cooldown_min = tk.StringVar(value=str(self.config.get("cooldown_min_sec", 30)))
        tk.Entry(row1, textvariable=self.var_cooldown_min, width=6, bg="#262a3b", fg="#fff", insertbackground="#fff", relief=tk.FLAT).pack(side=tk.LEFT, padx=4, ipady=2)

        self.var_use_jitter = tk.BooleanVar(value=bool(self.config.get("use_jitter", False)))
        tk.Checkbutton(
            row1,
            text="Random Jitter đến (giây):",
            variable=self.var_use_jitter,
            bg="#1b1e2b",
            fg="#e8eaf0",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(8, 2))
        self.var_cooldown_max = tk.StringVar(value=str(self.config.get("cooldown_max_sec", 40)))
        tk.Entry(row1, textvariable=self.var_cooldown_max, width=6, bg="#262a3b", fg="#fff", insertbackground="#fff", relief=tk.FLAT).pack(side=tk.LEFT, padx=4, ipady=2)

        row2 = ttk.Frame(card_cfg, style="Card.TFrame")
        row2.pack(fill=tk.X, pady=4)

        ttk.Label(row2, text="Cầu chì (Số lần tối đa / 1 giờ):").pack(side=tk.LEFT)
        self.var_max_hour = tk.StringVar(value=str(self.config.get("max_restarts_per_hour", 5)))
        tk.Entry(row2, textvariable=self.var_max_hour, width=5, bg="#262a3b", fg="#fff", insertbackground="#fff", relief=tk.FLAT).pack(side=tk.LEFT, padx=(4, 16), ipady=2)

        ttk.Label(row2, text="Chế độ lọc:").pack(side=tk.LEFT)
        self.var_filter_mode = tk.StringVar(value=self.config.get("filter_mode", "strict_restriction"))
        filter_combo = ttk.Combobox(
            row2,
            textvariable=self.var_filter_mode,
            values=["strict_restriction", "all_warnings"],
            state="readonly",
            width=20,
        )
        filter_combo.pack(side=tk.LEFT, padx=6)
        filter_combo.bind("<<ComboboxSelected>>", lambda _e: self._save_config_from_ui())

        self.var_auto_rehook = tk.BooleanVar(value=bool(self.config.get("auto_rehook", True)))
        tk.Checkbutton(
            row2,
            text="Tự gắn lại Hook khi TikTok cập nhật",
            variable=self.var_auto_rehook,
            bg="#1b1e2b",
            fg="#e8eaf0",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=10)

        row2b = ttk.Frame(card_cfg, style="Card.TFrame")
        row2b.pack(fill=tk.X, pady=(0, 4))
        self.var_disable_allow_gifts = tk.BooleanVar(
            value=bool(self.config.get("disable_allow_gifts_before_live", True))
        )
        tk.Checkbutton(
            row2b,
            text="Tự tắt Allow Gifts (không nhận quà) trước khi LIVE",
            variable=self.var_disable_allow_gifts,
            bg="#1b1e2b",
            fg="#ffb800",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#ffb800",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 16))

        self.var_enable_auto_post = tk.BooleanVar(
            value=bool(self.config.get("enable_auto_post_before_live", True))
        )
        tk.Checkbutton(
            row2b,
            text="Tự bật Auto-post during LIVE trước khi LIVE",
            variable=self.var_enable_auto_post,
            bg="#1b1e2b",
            fg="#00e676",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00e676",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT)

        row2c = ttk.Frame(card_cfg, style="Card.TFrame")
        row2c.pack(fill=tk.X, pady=(0, 4))
        self.var_sched_restart_enabled = tk.BooleanVar(
            value=bool(self.config.get("scheduled_restart_enabled", False))
        )
        tk.Checkbutton(
            row2c,
            text="Chủ động tắt & phát lại định kỳ an toàn (ngẫu nhiên): Từ",
            variable=self.var_sched_restart_enabled,
            bg="#1b1e2b",
            fg="#00f2ea",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00f2ea",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 4))

        self.var_sched_restart_min = tk.StringVar(
            value=str(self.config.get("scheduled_restart_min_min", 30))
        )
        tk.Entry(
            row2c,
            textvariable=self.var_sched_restart_min,
            width=4,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=2, ipady=2)

        ttk.Label(row2c, text="đến").pack(side=tk.LEFT, padx=2)
        self.var_sched_restart_max = tk.StringVar(
            value=str(self.config.get("scheduled_restart_max_min", 40))
        )
        tk.Entry(
            row2c,
            textvariable=self.var_sched_restart_max,
            width=4,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=2, ipady=2)
        ttk.Label(row2c, text="phút").pack(side=tk.LEFT, padx=(2, 10))

        self.lbl_scheduled_restart = tk.Label(
            row2c,
            text="",
            bg="#1b1e2b",
            fg="#ffb800",
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self.lbl_scheduled_restart.pack(side=tk.LEFT, fill=tk.X, expand=True)

        row2d = ttk.Frame(card_cfg, style="Card.TFrame")
        row2d.pack(fill=tk.X, pady=(0, 4))
        self.var_follower_goal_enabled = tk.BooleanVar(
            value=bool(self.config.get("follower_goal_enabled", False))
        )
        tk.Checkbutton(
            row2d,
            text="🎯 Tự dừng LIVE (không bật lại) khi đạt đủ:",
            variable=self.var_follower_goal_enabled,
            bg="#1b1e2b",
            fg="#00e676",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00e676",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 4))

        self.var_follower_goal_target = tk.StringVar(
            value=str(sanitize_follower_target(self.config.get("follower_goal_target", 1000), default=1000))
        )
        tk.Entry(
            row2d,
            textvariable=self.var_follower_goal_target,
            width=7,
            bg="#262a3b",
            fg="#00e676",
            insertbackground="#fff",
            relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=2, ipady=2)
        ttk.Label(row2d, text="follow").pack(side=tk.LEFT, padx=(2, 10))
        self.lbl_follower_goal_status = tk.Label(
            row2d,
            text="",
            bg="#1b1e2b",
            fg="#9ea4b8",
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self.lbl_follower_goal_status.pack(side=tk.LEFT, fill=tk.X, expand=True)

        row2e = ttk.Frame(card_cfg, style="Card.TFrame")
        row2e.pack(fill=tk.X, pady=(0, 4))
        self.var_auto_disable_preview = tk.BooleanVar(
            value=bool(self.config.get("auto_disable_preview_on_live", False))
        )
        tk.Checkbutton(
            row2e,
            text="⚡ Tự tắt Preview khi đang LIVE (Giảm 30–50% GPU/VRAM cho đa nick)",
            variable=self.var_auto_disable_preview,
            bg="#1b1e2b",
            fg="#ffe066",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#ffe066",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 14))

        self.var_optimize_hw_decode = tk.BooleanVar(
            value=bool(self.config.get("optimize_media_hw_decode", True))
        )
        tk.Checkbutton(
            row2e,
            text="🎮 Ép giải mã GPU (enableHW) & tắt lớp ẩn",
            variable=self.var_optimize_hw_decode,
            bg="#1b1e2b",
            fg="#00f2ea",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00f2ea",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT)

        row2f = ttk.Frame(card_cfg, style="Card.TFrame")
        row2f.pack(fill=tk.X, pady=(0, 4))
        self.var_auto_minimize_on_live = tk.BooleanVar(
            value=bool(self.config.get("auto_minimize_on_live", False))
        )
        tk.Checkbutton(
            row2f,
            text="⬇ Tự thu nhỏ Studio sau 5s LIVE",
            variable=self.var_auto_minimize_on_live,
            bg="#1b1e2b",
            fg="#a5b4fc",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#a5b4fc",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 10))

        self.var_ram_watchdog_enabled = tk.BooleanVar(
            value=bool(self.config.get("ram_watchdog_enabled", False))
        )
        tk.Checkbutton(
            row2f,
            text="🧹 RAM Watchdog >",
            variable=self.var_ram_watchdog_enabled,
            bg="#1b1e2b",
            fg="#ffb800",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#ffb800",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 2))

        self.var_ram_watchdog_limit_mb = tk.StringVar(
            value=str(self.config.get("ram_watchdog_limit_mb", 2500))
        )
        tk.Entry(
            row2f,
            textvariable=self.var_ram_watchdog_limit_mb,
            width=5,
            bg="#262a3b",
            fg="#ffb800",
            insertbackground="#fff",
            relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=2, ipady=2)
        ttk.Label(row2f, text="MB").pack(side=tk.LEFT, padx=(2, 10))

        ttk.Label(row2f, text="Giãn cách LIVE hết:").pack(side=tk.LEFT)
        self.var_batch_start_stagger_sec = tk.StringVar(
            value=str(self.config.get("batch_start_stagger_sec", 15))
        )
        tk.Entry(
            row2f,
            textvariable=self.var_batch_start_stagger_sec,
            width=4,
            bg="#262a3b",
            fg="#00f2ea",
            insertbackground="#fff",
            relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=2, ipady=2)
        ttk.Label(row2f, text="giây").pack(side=tk.LEFT, padx=(2, 0))

        row3 = ttk.Frame(card_cfg, style="Card.TFrame")
        row3.pack(fill=tk.X, pady=(4, 2))

        ttk.Label(row3, text="Tên Máy/VM:").pack(side=tk.LEFT)
        self.var_machine = tk.StringVar(value=self.config.get("machine_name", "PC-LIVE"))
        tk.Entry(row3, textvariable=self.var_machine, width=12, bg="#262a3b", fg="#fff", insertbackground="#fff", relief=tk.FLAT).pack(side=tk.LEFT, padx=(4, 10), ipady=2)

        ttk.Label(row3, text="Telegram Bot Token:").pack(side=tk.LEFT)
        self.var_tg_token = tk.StringVar(value=self.config.get("telegram_bot_token", ""))
        self.entry_tg_token = tk.Entry(
            row3,
            textvariable=self.var_tg_token,
            show="*",
            width=20,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        )
        self.entry_tg_token.pack(side=tk.LEFT, padx=(4, 2), ipady=2)
        tk.Button(
            row3,
            text="👁",
            command=self._toggle_tg_token_visibility,
            bg="#32374d",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=4,
            cursor="hand2",
            font=("Segoe UI", 8),
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Label(row3, text="Chat ID:").pack(side=tk.LEFT)
        self.var_tg_chat = tk.StringVar(value=self.config.get("telegram_chat_id", ""))
        tk.Entry(row3, textvariable=self.var_tg_chat, width=12, bg="#262a3b", fg="#fff", insertbackground="#fff", relief=tk.FLAT).pack(side=tk.LEFT, padx=4, ipady=2)

        tk.Button(
            row3,
            text="💾 Lưu Cấu Hình",
            command=self._save_config_from_ui,
            bg="#00b0ff",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.RIGHT, padx=(6, 0))

        tk.Button(
            row3,
            text="Test Telegram",
            command=self._on_test_telegram_click,
            bg="#32374d",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side=tk.RIGHT)

        # 4. Video Library Rotation Card (inside Tab 2: Kho Video & Nhật Ký)
        card_video = ttk.Frame(tab_video_logs, style="Card.TFrame", padding=12)
        card_video.pack(fill=tk.X, pady=(6, 6))

        ttk.Label(
            card_video,
            text="4. Kho Video Tự Động Đổi (Ngẫu nhiên không trùng khi Auto-Restart)",
            style="Section.TLabel",
        ).pack(anchor=tk.W)

        vid_row1 = ttk.Frame(card_video, style="Card.TFrame")
        vid_row1.pack(fill=tk.X, pady=(6, 4))

        self.var_video_enabled = tk.BooleanVar(value=bool(self.config.get("video_rotation_enabled", False)))
        tk.Checkbutton(
            vid_row1,
            text="Tự động đổi video trong kho khi Auto-Restart",
            variable=self.var_video_enabled,
            bg="#1b1e2b",
            fg="#00e676",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00e676",
            font=("Segoe UI", 10, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(vid_row1, text="Tên nguồn Video (để trống = tự nhận):").pack(side=tk.LEFT)
        self.var_video_source_name = tk.StringVar(value=self.config.get("video_source_name", ""))
        tk.Entry(
            vid_row1,
            textvariable=self.var_video_source_name,
            width=18,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=6, ipady=2)

        vid_row2 = ttk.Frame(card_video, style="Card.TFrame")
        vid_row2.pack(fill=tk.X, pady=4)

        ttk.Label(vid_row2, text="Thư mục kho video:").pack(side=tk.LEFT)
        self.var_video_dir = tk.StringVar(value=self.config.get("video_library_dir", ""))
        tk.Entry(
            vid_row2,
            textvariable=self.var_video_dir,
            bg="#262a3b",
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8, ipady=3)

        tk.Button(
            vid_row2,
            text="Chọn kho...",
            command=self._choose_video_library_dir,
            bg="#32374d",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            vid_row2,
            text="🔀 Đổi Video Ngay",
            command=self._on_switch_video_now_click,
            bg="#7c4dff",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT)

        vid_row_eof = ttk.Frame(card_video, style="Card.TFrame")
        vid_row_eof.pack(fill=tk.X, pady=(0, 4))

        self.var_video_switch_on_end = tk.BooleanVar(
            value=bool(self.config.get("video_switch_on_end_enabled", True))
        )
        tk.Checkbutton(
            vid_row_eof,
            text="🔁 Hết video tự động chuyển sang video tiếp theo trong kho (nếu chỉ có 1 video sẽ tự lặp)",
            variable=self.var_video_switch_on_end,
            bg="#1b1e2b",
            fg="#00e676",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00e676",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT)

        vid_row_periodic = ttk.Frame(card_video, style="Card.TFrame")
        vid_row_periodic.pack(fill=tk.X, pady=(2, 4))

        self.var_video_periodic_enabled = tk.BooleanVar(
            value=bool(self.config.get("video_periodic_switch_enabled", False))
        )
        tk.Checkbutton(
            vid_row_periodic,
            text="Tự đổi video ngẫu nhiên khi đang LIVE sau (phút):",
            variable=self.var_video_periodic_enabled,
            bg="#1b1e2b",
            fg="#00f2ea",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00f2ea",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 4))

        self.var_video_periodic_min = tk.StringVar(value=str(self.config.get("video_periodic_interval_min", 40)))
        tk.Entry(
            vid_row_periodic,
            textvariable=self.var_video_periodic_min,
            width=5,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(2, 12), ipady=2)

        self.lbl_video_next_switch = tk.Label(
            vid_row_periodic,
            text="",
            bg="#1b1e2b",
            fg="#ffb800",
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self.lbl_video_next_switch.pack(side=tk.LEFT, fill=tk.X, expand=True)

        vid_row3 = ttk.Frame(card_video, style="Card.TFrame")
        vid_row3.pack(fill=tk.X, pady=(2, 0))
        self.lbl_video_summary = tk.Label(
            vid_row3,
            text="🎬 Kho video: Chưa chọn thư mục",
            bg="#1b1e2b",
            fg="#9ea4b8",
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.lbl_video_summary.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # 4B. Hidden Fullscreen Image Card (inside Tab 1)
        card_img = ttk.Frame(tab_video_logs, style="Card.TFrame", padding=12)
        card_img.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(
            card_img,
            text="🖼️ Ảnh Ẩn Full Màn Hình (Tự thêm từ thư mục, phóng full & ẩn 🙈)",
            style="Section.TLabel",
        ).pack(anchor=tk.W)

        img_row1 = ttk.Frame(card_img, style="Card.TFrame")
        img_row1.pack(fill=tk.X, pady=(6, 4))

        self.var_hidden_image_enabled = tk.BooleanVar(value=bool(self.config.get("hidden_image_enabled", False)))
        tk.Checkbutton(
            img_row1,
            text="Tự thêm/đổi Ảnh Ẩn full màn hình khi Phát LIVE & Auto-Restart",
            variable=self.var_hidden_image_enabled,
            bg="#1b1e2b",
            fg="#00e676",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00e676",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(img_row1, text="Tên nguồn (trống = Image):").pack(side=tk.LEFT)
        self.var_hidden_image_source_name = tk.StringVar(value=self.config.get("hidden_image_source_name", ""))
        tk.Entry(
            img_row1,
            textvariable=self.var_hidden_image_source_name,
            width=14,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=6, ipady=2)

        img_row2 = ttk.Frame(card_img, style="Card.TFrame")
        img_row2.pack(fill=tk.X, pady=4)

        ttk.Label(img_row2, text="Thư mục kho ảnh:").pack(side=tk.LEFT)
        self.var_hidden_image_dir = tk.StringVar(value=self.config.get("hidden_image_library_dir", ""))
        tk.Entry(
            img_row2,
            textvariable=self.var_hidden_image_dir,
            bg="#262a3b",
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8, ipady=3)

        tk.Button(
            img_row2,
            text="Chọn ảnh...",
            command=self._choose_hidden_image_dir,
            bg="#32374d",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            img_row2,
            text="🖼️ Thêm / Đổi Ảnh Ẩn Ngay",
            command=self._on_apply_hidden_image_now_click,
            bg="#0ea5e9",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=3,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT)

        img_row3 = ttk.Frame(card_img, style="Card.TFrame")
        img_row3.pack(fill=tk.X, pady=(2, 0))
        self.lbl_hidden_image_summary = tk.Label(
            img_row3,
            text="🖼️ Kho ảnh ẩn: Chưa chọn thư mục",
            bg="#1b1e2b",
            fg="#9ea4b8",
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.lbl_hidden_image_summary.pack(side=tk.LEFT, fill=tk.X, expand=True)

        img_row_flash = ttk.Frame(card_img, style="Card.TFrame")
        img_row_flash.pack(fill=tk.X, pady=(6, 2))

        self.var_img_flash_enabled = tk.BooleanVar(
            value=bool(self.config.get("image_flash_on_viewers_enabled", False))
        )
        tk.Checkbutton(
            img_row_flash,
            text="👁 Khi mắt xem ≥",
            variable=self.var_img_flash_enabled,
            bg="#1b1e2b",
            fg="#00f2ea",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00f2ea",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 3))

        self.var_img_flash_threshold = tk.StringVar(
            value=str(self.config.get("image_flash_viewer_threshold", 50))
        )
        tk.Entry(
            img_row_flash,
            textvariable=self.var_img_flash_threshold,
            width=5,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=2, ipady=2)

        ttk.Label(img_row_flash, text="người -> hiện ảnh").pack(side=tk.LEFT, padx=(2, 3))
        self.var_img_flash_duration = tk.StringVar(
            value=str(self.config.get("image_flash_duration_sec", 5))
        )
        tk.Entry(
            img_row_flash,
            textvariable=self.var_img_flash_duration,
            width=4,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=2, ipady=2)

        ttk.Label(img_row_flash, text="giây | Nghỉ lặp:").pack(side=tk.LEFT, padx=(2, 3))
        self.var_img_flash_cooldown = tk.StringVar(
            value=str(self.config.get("image_flash_cooldown_min", 10))
        )
        tk.Entry(
            img_row_flash,
            textvariable=self.var_img_flash_cooldown,
            width=4,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=2, ipady=2)
        ttk.Label(img_row_flash, text="phút").pack(side=tk.LEFT, padx=(2, 8))

        tk.Button(
            img_row_flash,
            text="👁 Hiện thử",
            command=self._on_test_image_flash_click,
            bg="#f59e0b",
            fg="#111827",
            relief=tk.FLAT,
            padx=9,
            pady=2,
            cursor="hand2",
            font=("Segoe UI", 8, "bold"),
        ).pack(side=tk.LEFT)

        self.lbl_img_flash_status = tk.Label(
            card_img,
            text="",
            bg="#1b1e2b",
            fg="#ffb800",
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        self.lbl_img_flash_status.pack(fill=tk.X, pady=(1, 0))

        # 5. Event Logs Card (inside Tab 1)
        card_logs = ttk.Frame(tab_video_logs, style="Card.TFrame", padding=12)
        card_logs.pack(fill=tk.BOTH, expand=True, pady=(2, 0))

        log_header = ttk.Frame(card_logs, style="Card.TFrame")
        log_header.pack(fill=tk.X)
        ttk.Label(log_header, text="5. Nhật ký Hoạt động & Lịch sử Tự động Phát lại (events.jsonl)", style="Section.TLabel").pack(side=tk.LEFT)
        tk.Button(
            log_header,
            text="Xóa nhật ký",
            command=self._clear_event_logs,
            bg="#2d3246",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=8,
            font=("Segoe UI", 8),
        ).pack(side=tk.RIGHT)

        self.log_box = scrolledtext.ScrolledText(
            card_logs,
            bg="#0e1017",
            fg="#d0d6e8",
            font=("Consolas", 9),
            relief=tk.FLAT,
            height=6,
        )
        self.log_box.pack(fill=tk.BOTH, expand=True, pady=(6, 0))

        # Tab 2: Auto-Chat Interaction Card
        card_chat = ttk.Frame(tab_chat, style="Card.TFrame", padding=12)
        card_chat.pack(fill=tk.BOTH, expand=True, pady=(6, 0))

        ttk.Label(
            card_chat,
            text="Tương Tác Chat Tự Động (Chào mở màn khi LIVE + Nhắn ngẫu nhiên 2–6 phút + Giả lập gõ chữ người thật)",
            style="Section.TLabel",
        ).pack(anchor=tk.W)

        chat_row1 = ttk.Frame(card_chat, style="Card.TFrame")
        chat_row1.pack(fill=tk.X, pady=(6, 4))

        self.var_chat_enabled = tk.BooleanVar(value=bool(self.config.get("auto_chat_enabled", False)))
        tk.Checkbutton(
            chat_row1,
            text="Bật tương tác Chat tự động khi đang LIVE",
            variable=self.var_chat_enabled,
            bg="#1b1e2b",
            fg="#00e676",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00e676",
            font=("Segoe UI", 10, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 14))

        self.var_chat_greeting_enabled = tk.BooleanVar(value=bool(self.config.get("auto_chat_greeting_enabled", True)))
        tk.Checkbutton(
            chat_row1,
            text="Tự nhắn chào mở màn khi bắt đầu LIVE",
            variable=self.var_chat_greeting_enabled,
            bg="#1b1e2b",
            fg="#e8eaf0",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 14))

        self.var_chat_human_typing = tk.BooleanVar(value=bool(self.config.get("auto_chat_human_typing", True)))
        tk.Checkbutton(
            chat_row1,
            text="Giả lập gõ chữ người thật",
            variable=self.var_chat_human_typing,
            bg="#1b1e2b",
            fg="#00f2ea",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT)

        chat_row2 = ttk.Frame(card_chat, style="Card.TFrame")
        chat_row2.pack(fill=tk.X, pady=4)

        ttk.Label(chat_row2, text="Câu chào mở màn (cách nhau dấu phẩy):").pack(side=tk.LEFT)
        saved_greets = self.config.get("auto_chat_greetings") or ["Hi", "Hello"]
        self.var_chat_greetings = tk.StringVar(value=", ".join(saved_greets))
        tk.Entry(
            chat_row2,
            textvariable=self.var_chat_greetings,
            width=26,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(6, 16), ipady=2)

        ttk.Label(chat_row2, text="Chu kỳ ngẫu nhiên (phút): Từ").pack(side=tk.LEFT)
        min_min_val = round(float(self.config.get("auto_chat_interval_min_sec", 120)) / 60.0, 2)
        max_min_val = round(float(self.config.get("auto_chat_interval_max_sec", 360)) / 60.0, 2)
        min_min_str = str(int(min_min_val)) if float(min_min_val).is_integer() else str(min_min_val)
        max_min_str = str(int(max_min_val)) if float(max_min_val).is_integer() else str(max_min_val)
        self.var_chat_min_min = tk.StringVar(value=min_min_str)
        tk.Entry(
            chat_row2,
            textvariable=self.var_chat_min_min,
            width=5,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=4, ipady=2)

        ttk.Label(chat_row2, text="đến").pack(side=tk.LEFT)
        self.var_chat_max_min = tk.StringVar(value=max_min_str)
        tk.Entry(
            chat_row2,
            textvariable=self.var_chat_max_min,
            width=5,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=4, ipady=2)
        ttk.Label(chat_row2, text="phút").pack(side=tk.LEFT)

        chat_list_header = ttk.Frame(card_chat, style="Card.TFrame")
        chat_list_header.pack(fill=tk.X, pady=(6, 2))
        ttk.Label(
            chat_list_header,
            text="Danh sách Comment ngẫu nhiên (nhập mỗi dòng 1 câu — tự chọn ngẫu nhiên không lặp):",
        ).pack(side=tk.LEFT)
        saved_msgs = self.config.get("auto_chat_messages") or []
        self.lbl_chat_msg_count = tk.Label(
            chat_list_header,
            text=f"Đang có: {len(saved_msgs)} câu",
            bg="#1b1e2b",
            fg="#00f2ea",
            font=("Segoe UI", 9, "bold"),
        )
        self.lbl_chat_msg_count.pack(side=tk.RIGHT)

        self.txt_chat_messages = scrolledtext.ScrolledText(
            card_chat,
            bg="#0e1017",
            fg="#e8eaf0",
            insertbackground="#ffffff",
            font=("Segoe UI", 9),
            relief=tk.FLAT,
            height=6,
        )
        self.txt_chat_messages.pack(fill=tk.BOTH, expand=True, pady=(2, 6))
        if saved_msgs:
            self.txt_chat_messages.insert("1.0", "\n".join(saved_msgs))

        chat_action_row = ttk.Frame(card_chat, style="Card.TFrame")
        chat_action_row.pack(fill=tk.X)

        tk.Button(
            chat_action_row,
            text="💾 Lưu Cấu Hình & Danh Sách Chat",
            command=self._save_config_from_ui,
            bg="#00b0ff",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            chat_action_row,
            text="💬 Gửi Test Chat Ngay",
            command=self._on_send_test_chat_click,
            bg="#7c4dff",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 12))

        self.lbl_chat_status = tk.Label(
            chat_action_row,
            text="💬 Đã gửi: 0 tin | Đang chờ LIVE...",
            bg="#1b1e2b",
            fg="#9ea4b8",
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.lbl_chat_status.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Tab 3: Transparent Live Commenter Marquee Overlay Card
        card_mq = ttk.Frame(tab_marquee, style="Card.TFrame", padding=12)
        card_mq.pack(fill=tk.BOTH, expand=True, pady=(6, 0))

        ttk.Label(
            card_mq,
            text="Chữ Chạy Động Tên Người Bình Luận (Tiếng Anh, Nền Trong Suốt, Lọc Tích Cực & Chặn Toxic)",
            style="Section.TLabel",
        ).pack(anchor=tk.W)

        mq_row1 = ttk.Frame(card_mq, style="Card.TFrame")
        mq_row1.pack(fill=tk.X, pady=(8, 4))

        self.var_marquee_enabled = tk.BooleanVar(value=bool(self.config.get("marquee_enabled", True)))
        tk.Checkbutton(
            mq_row1,
            text="Bật Chữ Chạy LIVE",
            variable=self.var_marquee_enabled,
            bg="#1b1e2b",
            fg="#00e676",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00e676",
            font=("Segoe UI", 10, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 14))

        self.var_marquee_interleave = tk.BooleanVar(
            value=bool(self.config.get("marquee_interleave_positive", True))
        )
        tk.Checkbutton(
            mq_row1,
            text="Xen kẽ ngẫu nhiên bình luận tích cực kèm tên user",
            variable=self.var_marquee_interleave,
            bg="#1b1e2b",
            fg="#ffe066",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#ffe066",
            font=("Segoe UI", 9, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(mq_row1, text="Bộ lọc:").pack(side=tk.LEFT)
        self._mq_filter_label_to_key = {
            "Chặn tiêu cực & toxic (Khuyên dùng)": "block_toxic",
            "Chỉ lấy cmt tích cực rõ ràng": "strict_positive",
        }
        self._mq_filter_key_to_label = {v: k for k, v in self._mq_filter_label_to_key.items()}
        cur_mq_mode = self.config.get("marquee_filter_mode", "block_toxic")
        self.var_marquee_filter_label = tk.StringVar(
            value=self._mq_filter_key_to_label.get(cur_mq_mode, "Chặn tiêu cực & toxic (Khuyên dùng)")
        )
        mq_filter_combo = ttk.Combobox(
            mq_row1,
            textvariable=self.var_marquee_filter_label,
            values=list(self._mq_filter_label_to_key.keys()),
            width=30,
            state="readonly",
        )
        mq_filter_combo.pack(side=tk.LEFT, padx=(6, 0))
        mq_filter_combo.bind("<<ComboboxSelected>>", lambda _e: self._save_config_from_ui())

        mq_row2 = ttk.Frame(card_mq, style="Card.TFrame")
        mq_row2.pack(fill=tk.X, pady=6)
        ttk.Label(mq_row2, text="Link nguồn Browser:").pack(side=tk.LEFT)
        self.var_marquee_url = tk.StringVar(value=self.marquee_server.marquee_url)
        tk.Entry(
            mq_row2,
            textvariable=self.var_marquee_url,
            bg="#262a3b",
            fg="#00f2ea",
            readonlybackground="#262a3b",
            relief=tk.FLAT,
            state="readonly",
            font=("Consolas", 9, "bold"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 8), ipady=3)

        tk.Button(
            mq_row2,
            text="📋 Copy Link",
            command=self._on_copy_marquee_url_click,
            bg="#32374d",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            mq_row2,
            text="➕ Tự thêm vào Scene",
            command=self._on_add_marquee_source_click,
            bg="#00c853",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            mq_row2,
            text="🌐 Xem thử",
            command=lambda: webbrowser.open(self.marquee_server.marquee_url_for(f"p_{self.active_profile_id}")),
            bg="#2d3246",
            fg="#00f2ea",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            mq_row2,
            text="🧹 Gỡ khỏi Scene (Giảm RAM)",
            command=self._on_remove_marquee_source_click,
            bg="#3f2730",
            fg="#ff8a80",
            relief=tk.FLAT,
            padx=9,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT)

        mq_row3 = ttk.Frame(card_mq, style="Card.TFrame")
        mq_row3.pack(fill=tk.X, pady=4)
        ttk.Label(mq_row3, text="Mẫu Welcome ({user}):").pack(side=tk.LEFT)
        self.var_marquee_template = tk.StringVar(
            value=str(self.config.get("marquee_template") or DEFAULT_MARQUEE_TEMPLATE)
        )
        tk.Entry(
            mq_row3,
            textvariable=self.var_marquee_template,
            bg="#262a3b",
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 12), ipady=3)

        ttk.Label(mq_row3, text="Cỡ chữ (px):").pack(side=tk.LEFT)
        self.var_marquee_font_size = tk.StringVar(value=str(self.config.get("marquee_font_size", 26)))
        tk.Entry(
            mq_row3,
            textvariable=self.var_marquee_font_size,
            width=4,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(4, 10), ipady=2)

        ttk.Label(mq_row3, text="Tốc độ:").pack(side=tk.LEFT)
        self.var_marquee_speed_px = tk.StringVar(value=str(self.config.get("marquee_speed_px", 65)))
        tk.Entry(
            mq_row3,
            textvariable=self.var_marquee_speed_px,
            width=4,
            bg="#262a3b",
            fg="#fff",
            insertbackground="#fff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(4, 0), ipady=2)

        mq_row4 = ttk.Frame(card_mq, style="Card.TFrame")
        mq_row4.pack(fill=tk.X, pady=4)
        ttk.Label(mq_row4, text="Câu chờ khi chưa có cmt:").pack(side=tk.LEFT)
        self.var_marquee_idle_text = tk.StringVar(
            value=str(self.config.get("marquee_idle_text") or DEFAULT_MARQUEE_IDLE_TEXT)
        )
        tk.Entry(
            mq_row4,
            textvariable=self.var_marquee_idle_text,
            bg="#262a3b",
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 0), ipady=3)

        mq_row5 = ttk.Frame(card_mq, style="Card.TFrame")
        mq_row5.pack(fill=tk.X, pady=(10, 4))

        tk.Button(
            mq_row5,
            text="💾 Lưu Cấu Hình Chữ Chạy",
            command=self._save_config_from_ui,
            bg="#00b0ff",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            mq_row5,
            text="🧪 Thêm User Test (Xem Chạy Chữ)",
            command=self._on_inject_test_marquee_comments_click,
            bg="#7c4dff",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            mq_row5,
            text="🧹 Xóa DS cmt",
            command=self._on_clear_marquee_comments_click,
            bg="#3a3d4d",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT)

        self.lbl_marquee_status = tk.Label(
            card_mq,
            text="✨ Chữ Chạy LIVE đang sẵn sàng — Bấm '➕ Tự thêm vào Scene' hoặc dán Link vào Add source → Link của TikTok LIVE Studio.",
            bg="#1b1e2b",
            fg="#9ea4b8",
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.lbl_marquee_status.pack(fill=tk.X, pady=(8, 0))

        # Tab 4: Random No-Repeat LIVE Room Title Rotation Card
        card_titles = ttk.Frame(tab_titles, style="Card.TFrame", padding=12)
        card_titles.pack(fill=tk.BOTH, expand=True, pady=(6, 0))

        ttk.Label(
            card_titles,
            text="Tự Đổi Tiêu Đề Phòng LIVE Ngẫu Nhiên (Không lặp mỗi khi mở phòng mới hoặc Auto-Restart)",
            style="Section.TLabel",
        ).pack(anchor=tk.W)

        title_row1 = ttk.Frame(card_titles, style="Card.TFrame")
        title_row1.pack(fill=tk.X, pady=(6, 4))

        self.var_title_rotation_enabled = tk.BooleanVar(
            value=bool(self.config.get("title_rotation_enabled", False))
        )
        tk.Checkbutton(
            title_row1,
            text="Tự động đổi Tiêu đề LIVE ngẫu nhiên mỗi khi mở lại phòng (không lặp)",
            variable=self.var_title_rotation_enabled,
            bg="#1b1e2b",
            fg="#00e676",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#00e676",
            font=("Segoe UI", 10, "bold"),
            command=self._save_config_from_ui,
        ).pack(side=tk.LEFT)

        saved_titles = self.config.get("live_title_pool") or []
        self.lbl_title_count = tk.Label(
            title_row1,
            text=f"Đang có: {len(saved_titles)} tiêu đề",
            bg="#1b1e2b",
            fg="#00f2ea",
            font=("Segoe UI", 9, "bold"),
        )
        self.lbl_title_count.pack(side=tk.RIGHT)

        ttk.Label(
            card_titles,
            text="Danh sách Tiêu đề LIVE (nhập mỗi dòng 1 tiêu đề — tối đa 60 ký tự/dòng):",
        ).pack(anchor=tk.W, pady=(4, 2))

        self.txt_live_titles = scrolledtext.ScrolledText(
            card_titles,
            bg="#0e1017",
            fg="#e8eaf0",
            insertbackground="#ffffff",
            font=("Segoe UI", 9),
            relief=tk.FLAT,
            height=6,
        )
        self.txt_live_titles.pack(fill=tk.BOTH, expand=True, pady=(2, 6))
        if saved_titles:
            self.txt_live_titles.insert("1.0", "\n".join(saved_titles))

        title_action_row = ttk.Frame(card_titles, style="Card.TFrame")
        title_action_row.pack(fill=tk.X)

        tk.Button(
            title_action_row,
            text="💾 Lưu Danh Sách Tiêu Đề",
            command=self._save_config_from_ui,
            bg="#00b0ff",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            title_action_row,
            text="🎲 Đổi Tiêu Đề Ngay",
            command=self._on_switch_title_now_click,
            bg="#7c4dff",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 12))

        self.lbl_title_status = tk.Label(
            title_action_row,
            text="📝 Chưa chọn tiêu đề — Nhập danh sách rồi bấm '🎲 Đổi Tiêu Đề Ngay'",
            bg="#1b1e2b",
            fg="#9ea4b8",
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.lbl_title_status.pack(side=tk.LEFT, fill=tk.X, expand=True)

    def _choose_custom_dir(self):
        chosen = filedialog.askdirectory(title="Chọn thư mục cài đặt TikTok LIVE Studio")
        if not chosen:
            return
        self.config["custom_install_dir"] = chosen
        self._save_config_from_ui()
        self.studio_info = discover_tiktok_studio_paths(extra_search_roots=[Path(chosen)])
        self.path_var.set(str(self.studio_info.get("install_dir") or chosen))
        self._refresh_hook_status_ui()

    def _refresh_hook_status_ui(self):
        extra_roots = [Path(self.config["custom_install_dir"])] if self.config.get("custom_install_dir") else None
        self.studio_info = discover_tiktok_studio_paths(extra_search_roots=extra_roots)
        preloads = self.studio_info.get("preload_files") or []
        ver = self.studio_info.get("current_version") or "?"
        if not preloads:
            self.hook_status_label.configure(
                text="❌ Chưa tìm thấy file preload của TikTok LIVE Studio (Hãy bấm Chọn thư mục...)",
                fg="#ff3b5c",
            )
            return

        hooked = [p for p in preloads if check_hook_status(p)]
        up_to_date = [p for p in preloads if is_hook_up_to_date(p, HOOK_JS_PATH)]
        if len(up_to_date) == len(preloads):
            self.hook_status_label.configure(
                text=f"✅ ĐÃ KÍCH HOẠT HOOK (Phiên bản {ver} | {len(up_to_date)}/{len(preloads)} bản)",
                fg="#00e676",
            )
        elif hooked:
            self.hook_status_label.configure(
                text=f"⚠️ Hook bản cũ ({len(up_to_date)}/{len(preloads)} bản mới nhất) -> Hãy bấm 'Kích hoạt / Cập nhật Hook'",
                fg="#ffb800",
            )
        else:
            self.hook_status_label.configure(
                text=f"⚠️ CHƯA KÍCH HOẠT HOOK (Phiên bản {ver}) -> Hãy bấm 'Kích hoạt / Cập nhật Hook'",
                fg="#ffb800",
            )

    def _is_active_profile_running(self) -> bool:
        try:
            if hasattr(self, "multi_profile_ctrl"):
                orig_run, running_ids = self.multi_profile_ctrl.manager.get_running_status_snapshot()
                if self.active_profile_id == 0:
                    return bool(orig_run)
                return self.active_profile_id in running_ids
        except Exception:
            pass
        return is_tiktok_studio_running()

    def _on_install_hook_click(self):
        self._save_config_from_ui()
        preloads = self.studio_info.get("preload_files") or []
        if not preloads:
            messagebox.showerror("Lỗi", "Không tìm thấy thư mục cài đặt TikTok LIVE Studio!")
            return

        needs_admin = False
        errors = []
        for pr in preloads:
            res = install_hook_to_preload(pr, HOOK_JS_PATH, self.ipc_dir)
            if not res.get("success"):
                if res.get("needs_admin"):
                    needs_admin = True
                errors.append(res.get("error", "Lỗi không xác định"))

        if needs_admin:
            if messagebox.askyesno(
                "Yêu cầu quyền Administrator (UAC)",
                "Thư mục C:\\Program Files yêu cầu quyền Administrator để gắn Hook.\nBạn có muốn cấp quyền Admin ngay bây giờ không?",
            ):
                run_elevated_hook_action(Path(__file__).resolve(), "install", preloads)
                time.sleep(1.5)
                self._refresh_hook_status_ui()
            return

        if errors:
            messagebox.showerror("Lỗi gắn Hook", "\n".join(errors))
            return

        append_event_log(self.ipc_dir, "HOOK_INSTALL", f"Đã kích hoạt Hook thành công vào {len(preloads)} phiên bản.", {})
        self._refresh_hook_status_ui()

        if self._is_active_profile_running():
            if messagebox.askyesno(
                f"Khởi động lại {self.active_profile_label}",
                f"Đã gắn Hook thành công (dùng chung cho mọi Profile)!\n\n"
                f"'{self.active_profile_label}' đang mở sẵn nên cần khởi động lại 1 lần để nạp Hook mới.\n"
                f"Bạn có muốn khởi động lại RIÊNG '{self.active_profile_label}' ngay không?\n"
                f"(Không ảnh hưởng các Studio khác đang phát LIVE)",
            ):
                self._perform_restart_studio()
        else:
            messagebox.showinfo(
                "Thành công",
                f"Đã kích hoạt Hook thành công (dùng chung cho tất cả Studio)!\n\n"
                f"Hãy bấm nút '▶ Mở' ở thẻ '{self.active_profile_label}' bên cột trái để mở Studio này.",
            )

    def _on_uninstall_hook_click(self):
        preloads = self.studio_info.get("preload_files") or []
        if not preloads:
            return
        needs_admin = False
        for pr in preloads:
            res = uninstall_hook_from_preload(pr)
            if not res.get("success") and res.get("needs_admin"):
                needs_admin = True
        if needs_admin:
            run_elevated_hook_action(Path(__file__).resolve(), "uninstall", preloads)
            time.sleep(1.5)
        append_event_log(self.ipc_dir, "HOOK_UNINSTALL", "Đã gỡ Hook và khôi phục file gốc.", {})
        self._refresh_hook_status_ui()
        messagebox.showinfo("Đã khôi phục gốc", "Đã gỡ Hook và khôi phục nguyên trạng TikTok LIVE Studio.")

    def _perform_restart_studio(self):
        # When a cloned Profile (#1, #2...) is selected, restart ONLY that Profile — NEVER kill Studio Gốc!
        if self.active_profile_id > 0 and hasattr(self, "multi_profile_ctrl"):
            pid = self.active_profile_id
            label = self.active_profile_label
            ipc_dir = self.ipc_dir

            def _worker():
                self.multi_profile_ctrl.manager.stop_profile(pid)
                time.sleep(0.8)
                ok, msg = self.multi_profile_ctrl.manager.launch_profile(pid)
                append_event_log(ipc_dir, "STUDIO_RESTART", f"Khởi động lại riêng '{label}': {msg}", {})
                if not ok:
                    try:
                        self.root.after(0, lambda m=msg: messagebox.showwarning("Không thể mở Profile", m))
                    except Exception:
                        pass

            threading.Thread(target=_worker, daemon=True).start()
            return

        exe = self.studio_info.get("exe_path")
        res = restart_tiktok_studio(exe)
        if res.get("success"):
            append_event_log(self.ipc_dir, "STUDIO_RESTART", "Đã khởi động lại TikTok LIVE Studio Gốc.", {})
        elif res.get("needs_admin"):
            run_elevated_hook_action(
                Path(__file__).resolve(),
                "restart",
                self.studio_info.get("preload_files") or [],
                exe_path=exe,
            )
            append_event_log(self.ipc_dir, "STUDIO_RESTART", "Đã gửi lệnh khởi động lại TikTok LIVE Studio Gốc với quyền Admin (UAC).", {})
        else:
            messagebox.showerror("Lỗi khởi động lại", res.get("error", "Không thể khởi động lại TikTok LIVE Studio."))

    def _on_restart_studio_click(self):
        if messagebox.askyesno(
            "Xác nhận khởi động lại",
            f"Bạn có muốn đóng và mở lại RIÊNG '{self.active_profile_label}' ngay không?\n"
            f"(Các Studio/Profile khác đang chạy sẽ KHÔNG bị ảnh hưởng)",
        ):
            self._perform_restart_studio()

    def _on_toggle_live_main_click(self):
        self._save_config_from_ui()
        if self._active_is_live:
            if hasattr(self, "multi_profile_ctrl"):
                self.multi_profile_ctrl._cancel_pending_auto_live(self.active_profile_id)
            self.watcher.issue_command("STOP_LIVE")
            append_event_log(
                self.ipc_dir,
                "USER_STOP_LIVE",
                f"Đã gửi lệnh Dừng LIVE tới '{self.active_profile_label}'.",
                {},
            )
        else:
            if hasattr(self, "multi_profile_ctrl"):
                self.multi_profile_ctrl.start_live_or_launch(self.active_profile_id)
            else:
                self.watcher.issue_command("START_LIVE")
                append_event_log(
                    self.ipc_dir,
                    "USER_START_LIVE",
                    f"Đã gửi lệnh Phát LIVE tới '{self.active_profile_label}'.",
                    {},
                )

    def _on_reset_breaker_click(self):
        self.watcher.issue_command("RESET_BREAKER")

    def _on_toggle_preview_click(self):
        cmd = "SET_PREVIEW_OFF" if self._active_preview_on else "SET_PREVIEW_ON"
        self.watcher.issue_command(cmd)
        msg = (
            "Đã gửi lệnh Tắt Preview (Canvas Preview OFF) để giảm tải GPU/VRAM."
            if cmd == "SET_PREVIEW_OFF"
            else "Đã gửi lệnh Bật lại Preview (Canvas Preview ON)."
        )
        append_event_log(self.ipc_dir, "USER_TOGGLE_PREVIEW", msg, {"cmd": cmd})
        if hasattr(self, "multi_profile_ctrl"):
            self.multi_profile_ctrl.follower_goals.clear_profile(f"p_{self.active_profile_id}")

    def _on_test_restart_click(self):
        self._save_config_from_ui()
        cd = self.config.get("cooldown_min_sec", 30)
        self.watcher.issue_command("TEST_RESTART", {"reason": "Bấm nút Test trên Bảng điều khiển"})
        append_event_log(
            self.ipc_dir,
            "USER_TEST",
            f"Đã gửi lệnh Test: Tắt LIVE ngay -> Nghỉ {cd}s -> Tự động Phát LIVE lại.",
            {},
        )

    def _discover_preloads_for_watcher(self):
        extra_roots = [Path(self.config["custom_install_dir"])] if self.config.get("custom_install_dir") else None
        self.studio_info = discover_tiktok_studio_paths(extra_search_roots=extra_roots)
        return self.studio_info.get("preload_files") or []

    def _toggle_tg_token_visibility(self):
        self._tg_token_visible = not self._tg_token_visible
        self.entry_tg_token.configure(show="" if self._tg_token_visible else "*")

    def _on_test_telegram_click(self):
        self._save_config_from_ui()
        token = self.config.get("telegram_bot_token", "")
        chat_id = self.config.get("telegram_chat_id", "")
        machine = self.config.get("machine_name", "PC-LIVE")

        def _worker():
            res = send_telegram_alert(
                token,
                chat_id,
                machine,
                "KIỂM TRA KẾT NỐI TELEGRAM",
                "Tool Auto-Restart TikTok LIVE Studio đã kết nối Telegram thành công!",
            )

            def _notify():
                if res.get("success"):
                    messagebox.showinfo("Telegram OK", "Đã gửi tin nhắn Test về Telegram thành công!")
                else:
                    messagebox.showerror("Lỗi Telegram", f"Không gửi được: {res.get('error')}")

            self.root.after(0, _notify)

        threading.Thread(target=_worker, daemon=True).start()

    def _choose_video_library_dir(self):
        chosen = filedialog.askdirectory(title="Chọn thư mục Kho Video LIVE")
        if not chosen:
            return
        prev_dir = str(self.var_video_dir.get() or "").strip()
        self.var_video_dir.set(chosen)
        if chosen and not self.var_video_enabled.get():
            self.var_video_enabled.set(True)
        self._save_config_from_ui()
        if chosen.strip().lower() != prev_dir.lower():
            self._auto_load_video_for_current_library()
        self._refresh_video_summary_ui()

    def _auto_load_video_for_current_library(self):
        lib_dir = str(self.config.get("video_library_dir") or "").strip()
        if not lib_dir or not self._is_active_profile_running():
            return
        res = pick_next_video(
            lib_dir,
            self.video_state_path,
            profile_key=f"p_{self.active_profile_id}",
            shared_claims_path=app_data_dir() / "shared_video_claims.json",
        )
        if not res.get("success"):
            return
        self.watcher.issue_command(
            "SWITCH_VIDEO",
            {
                "video_path": res["video_path"],
                "video_name": res["video_name"],
                "source_name": self.config.get("video_source_name", ""),
                "played_count": res["played_count"],
                "total_count": res["total_count"],
                "cycle_reset": res["cycle_reset"],
            },
        )
        append_event_log(
            self.ipc_dir,
            "AUTO_LOAD_VIDEO_FOLDER",
            f"Đã chọn kho mới -> Tự nạp sẵn video vào Scene: {res['video_name']} ({res['played_count']}/{res['total_count']})",
            {},
        )

    def _on_switch_video_now_click(self):
        self._save_config_from_ui()
        lib_dir = self.config.get("video_library_dir", "")
        res = pick_next_video(
            lib_dir,
            self.video_state_path,
            profile_key=f"p_{self.active_profile_id}",
            shared_claims_path=app_data_dir() / "shared_video_claims.json",
        )
        if not res.get("success"):
            messagebox.showwarning("Kho Video", res.get("error", "Không thể chọn video tiếp theo"))
            return
        self.watcher.issue_command(
            "SWITCH_VIDEO",
            {
                "video_path": res["video_path"],
                "video_name": res["video_name"],
                "source_name": self.config.get("video_source_name", ""),
                "played_count": res["played_count"],
                "total_count": res["total_count"],
                "cycle_reset": res["cycle_reset"],
            },
        )
        append_event_log(
            self.ipc_dir,
            "USER_SWITCH_VIDEO",
            f"Đã gửi lệnh đổi sang video: {res['video_name']} ({res['played_count']}/{res['total_count']})",
            {},
        )
        self._refresh_video_summary_ui()

    def _choose_hidden_image_dir(self):
        chosen = filedialog.askdirectory(title="Chọn thư mục Kho Ảnh Ẩn Full Màn Hình")
        if not chosen:
            return
        prev_dir = str(self.var_hidden_image_dir.get() or "").strip()
        self.var_hidden_image_dir.set(chosen)
        if chosen and not self.var_hidden_image_enabled.get():
            self.var_hidden_image_enabled.set(True)
        self._save_config_from_ui()
        if chosen.strip().lower() != prev_dir.lower() and self._is_active_profile_running():
            self._on_apply_hidden_image_now_click()
        else:
            self._refresh_hidden_image_summary_ui()

    def _on_apply_hidden_image_now_click(self):
        self._save_config_from_ui()
        lib_dir = self.config.get("hidden_image_library_dir", "")
        res = pick_next_image(
            lib_dir,
            self.image_state_path,
            profile_key=f"p_{self.active_profile_id}",
            shared_claims_path=app_data_dir() / "shared_image_claims.json",
        )
        if not res.get("success"):
            messagebox.showwarning("Kho Ảnh Ẩn", res.get("error", "Không thể chọn ảnh tiếp theo"))
            return
        self.watcher.issue_command(
            "APPLY_HIDDEN_IMAGE",
            {
                "image_path": res["image_path"],
                "image_name": res["image_name"],
                "source_name": self.config.get("hidden_image_source_name", ""),
                "used_count": res["used_count"],
                "total_count": res["total_count"],
                "cycle_reset": res["cycle_reset"],
            },
        )
        append_event_log(
            self.ipc_dir,
            "USER_APPLY_HIDDEN_IMAGE",
            f"Đã gửi lệnh thêm/đổi Ảnh Ẩn full màn hình: {res['image_name']} ({res['used_count']}/{res['total_count']}) & ẩn (🙈)",
            {},
        )
        self._refresh_hidden_image_summary_ui()

    def _on_test_image_flash_click(self):
        self._save_config_from_ui()
        dur_sec = self.config.get("image_flash_duration_sec", 5)
        self.watcher.issue_command("TEST_IMAGE_FLASH", {"duration_sec": dur_sec})
        append_event_log(
            self.ipc_dir,
            "USER_TEST_IMAGE_FLASH",
            f"Đã gửi lệnh Hiện thử Ảnh full màn hình trong {dur_sec}s rồi tự ẩn lại (🙈).",
            {},
        )

    def _refresh_hidden_image_summary_ui(self):
        if not hasattr(self, "lbl_hidden_image_summary"):
            return
        lib_dir = str(self.config.get("hidden_image_library_dir") or "").strip()
        if not lib_dir:
            self.lbl_hidden_image_summary.configure(
                text="🖼️ Kho ảnh ẩn: Chưa chọn thư mục (Bấm 'Chọn ảnh...' để chọn thư mục chứa ảnh)",
                fg="#9ea4b8",
            )
            return
        summary = get_image_library_summary(lib_dir, self.image_state_path)
        if not summary.get("valid_dir"):
            self.lbl_hidden_image_summary.configure(text=f"❌ Thư mục ảnh không tồn tại: {lib_dir}", fg="#ff3b5c")
            return
        total = summary["total_count"]
        used = summary["used_count"]
        cur = summary["current_image_name"] or "Chưa thêm"
        if total == 0:
            self.lbl_hidden_image_summary.configure(
                text="⚠️ Thư mục chưa có file ảnh hợp lệ (.png, .jpg, .jpeg, .webp, .bmp, .gif)",
                fg="#ffb800",
            )
        else:
            self.lbl_hidden_image_summary.configure(
                text=f"🖼️ Kho ảnh: {total} ảnh | Đã dùng vòng này: {used}/{total} | Đang gắn (ẩn): {cur}",
                fg="#00e676" if self.config.get("hidden_image_enabled") else "#d0d6e8",
            )

    def _refresh_video_summary_ui(self, state: dict | None = None):
        lib_dir = self.config.get("video_library_dir", "").strip()
        if not lib_dir:
            self.lbl_video_summary.configure(
                text="🎬 Kho video: Chưa chọn thư mục (Bấm 'Chọn kho...' để chọn thư mục chứa các video LIVE)",
                fg="#9ea4b8",
            )
            return
        summary = get_library_summary(lib_dir, self.video_state_path)
        if not summary.get("valid_dir"):
            self.lbl_video_summary.configure(text=f"❌ Thư mục kho không tồn tại: {lib_dir}", fg="#ff3b5c")
            return
        total = summary["total_count"]
        played = summary["played_count"]
        cur_name = (state or {}).get("current_video_name") or summary["current_video_name"] or "Chưa đổi"
        err_msg = (state or {}).get("last_video_switch_error") or ""
        if total == 0:
            self.lbl_video_summary.configure(
                text="⚠️ Thư mục kho chưa có file video nào (.mp4, .mkv, .mov, .webm, .flv, .avi)",
                fg="#ffb800",
            )
        elif err_msg:
            self.lbl_video_summary.configure(
                text=f"🎬 Kho: {total} video | Vòng này: {played}/{total} | ⚠️ {err_msg}",
                fg="#ffb800",
            )
        else:
            self.lbl_video_summary.configure(
                text=f"🎬 Kho: {total} video | Đã phát vòng này: {played}/{total} | Đang dùng: {cur_name}",
                fg="#00e676" if self.config.get("video_rotation_enabled") else "#d0d6e8",
            )

    def _on_send_test_chat_click(self):
        self._save_config_from_ui()
        self.watcher.issue_command("SEND_TEST_CHAT", {"text": ""})
        append_event_log(
            self.ipc_dir,
            "USER_TEST_CHAT",
            "Đã gửi lệnh Test Chat (giả lập gõ chữ và gửi 1 câu ngẫu nhiên vào khung Chat LIVE).",
            {},
        )

    def _save_config_from_ui(self):
        try:
            cd_min = max(5, int(self.var_cooldown_min.get().strip()))
        except ValueError:
            cd_min = 30
        try:
            cd_max = max(cd_min, int(self.var_cooldown_max.get().strip()))
        except ValueError:
            cd_max = cd_min + 10
        try:
            max_hr = max(0, int(self.var_max_hour.get().strip()))
        except ValueError:
            max_hr = 5

        try:
            vid_periodic_min = max(1, int(self.var_video_periodic_min.get().strip()))
        except ValueError:
            vid_periodic_min = 40
        try:
            img_flash_threshold = max(1, int(self.var_img_flash_threshold.get().strip()))
        except ValueError:
            img_flash_threshold = 50
        try:
            raw_dur = float(self.var_img_flash_duration.get().strip())
            img_flash_duration = max(0.5, min(300.0, raw_dur))
            if img_flash_duration.is_integer():
                img_flash_duration = int(img_flash_duration)
        except ValueError:
            img_flash_duration = 5
        try:
            img_flash_cooldown = max(0, int(self.var_img_flash_cooldown.get().strip()))
        except ValueError:
            img_flash_cooldown = 10
        try:
            sched_min = max(5, int(self.var_sched_restart_min.get().strip()))
        except ValueError:
            sched_min = 30
        try:
            sched_max = max(sched_min, int(self.var_sched_restart_max.get().strip()))
        except ValueError:
            sched_max = max(sched_min, 40)
        follower_goal_target = sanitize_follower_target(self.var_follower_goal_target.get(), default=1000)
        self.var_follower_goal_target.set(str(follower_goal_target))
        try:
            ram_wd_limit = max(800, min(16000, int(self.var_ram_watchdog_limit_mb.get().strip())))
        except ValueError:
            ram_wd_limit = 2500
        self.var_ram_watchdog_limit_mb.set(str(ram_wd_limit))
        try:
            batch_stagger_sec = max(3, min(120, int(self.var_batch_start_stagger_sec.get().strip())))
        except ValueError:
            batch_stagger_sec = 15
        self.var_batch_start_stagger_sec.set(str(batch_stagger_sec))

        greetings = parse_greeting_list(self.var_chat_greetings.get())
        chat_messages = parse_comment_lines(self.txt_chat_messages.get("1.0", tk.END))
        live_titles = parse_title_lines(self.txt_live_titles.get("1.0", tk.END))
        chat_min_sec, chat_max_sec = sanitize_chat_intervals(
            self.var_chat_min_min.get(),
            self.var_chat_max_min.get(),
        )
        try:
            mq_font = max(16, min(54, int(self.var_marquee_font_size.get().strip())))
        except ValueError:
            mq_font = 26
        try:
            mq_speed = max(30, min(260, int(self.var_marquee_speed_px.get().strip())))
        except ValueError:
            mq_speed = 65
        mq_mode = self._mq_filter_label_to_key.get(self.var_marquee_filter_label.get(), "block_toxic")

        self.config.update(
            {
                "enabled": bool(self.var_enabled.get()),
                "cooldown_min_sec": cd_min,
                "cooldown_max_sec": cd_max,
                "use_jitter": bool(self.var_use_jitter.get()),
                "max_restarts_per_hour": max_hr,
                "filter_mode": self.var_filter_mode.get(),
                "auto_rehook": bool(self.var_auto_rehook.get()),
                "disable_allow_gifts_before_live": bool(self.var_disable_allow_gifts.get()),
                "enable_auto_post_before_live": bool(self.var_enable_auto_post.get()),
                "auto_disable_preview_on_live": bool(self.var_auto_disable_preview.get()),
                "optimize_media_hw_decode": bool(self.var_optimize_hw_decode.get()),
                "auto_minimize_on_live": bool(self.var_auto_minimize_on_live.get()),
                "ram_watchdog_enabled": bool(self.var_ram_watchdog_enabled.get()),
                "ram_watchdog_limit_mb": ram_wd_limit,
                "batch_start_stagger_sec": batch_stagger_sec,
                "scheduled_restart_enabled": bool(self.var_sched_restart_enabled.get()),
                "scheduled_restart_min_min": sched_min,
                "scheduled_restart_max_min": sched_max,
                "follower_goal_enabled": bool(self.var_follower_goal_enabled.get()),
                "follower_goal_target": follower_goal_target,
                "machine_name": self.var_machine.get().strip() or "PC-LIVE",
                "telegram_bot_token": self.var_tg_token.get().strip(),
                "telegram_chat_id": self.var_tg_chat.get().strip(),
                "video_rotation_enabled": bool(self.var_video_enabled.get()),
                "video_library_dir": self.var_video_dir.get().strip(),
                "video_source_name": self.var_video_source_name.get().strip(),
                "video_periodic_switch_enabled": bool(self.var_video_periodic_enabled.get()),
                "video_periodic_interval_min": vid_periodic_min,
                "video_switch_on_end_enabled": bool(self.var_video_switch_on_end.get()),
                "hidden_image_enabled": bool(self.var_hidden_image_enabled.get()),
                "hidden_image_library_dir": self.var_hidden_image_dir.get().strip(),
                "hidden_image_source_name": self.var_hidden_image_source_name.get().strip(),
                "image_flash_on_viewers_enabled": bool(self.var_img_flash_enabled.get()),
                "image_flash_viewer_threshold": img_flash_threshold,
                "image_flash_duration_sec": img_flash_duration,
                "image_flash_cooldown_min": img_flash_cooldown,
                "auto_chat_enabled": bool(self.var_chat_enabled.get()),
                "auto_chat_greeting_enabled": bool(self.var_chat_greeting_enabled.get()),
                "auto_chat_greetings": greetings,
                "auto_chat_interval_min_sec": chat_min_sec,
                "auto_chat_interval_max_sec": chat_max_sec,
                "auto_chat_messages": chat_messages,
                "auto_chat_human_typing": bool(self.var_chat_human_typing.get()),
                "marquee_enabled": bool(self.var_marquee_enabled.get()),
                "marquee_filter_mode": mq_mode,
                "marquee_template": self.var_marquee_template.get().strip() or DEFAULT_MARQUEE_TEMPLATE,
                "marquee_idle_text": self.var_marquee_idle_text.get().strip() or DEFAULT_MARQUEE_IDLE_TEXT,
                "marquee_font_size": mq_font,
                "marquee_speed_px": mq_speed,
                "marquee_interleave_positive": bool(self.var_marquee_interleave.get()),
                "title_rotation_enabled": bool(self.var_title_rotation_enabled.get()),
                "live_title_pool": live_titles,
            }
        )
        atomic_write_json(self.config_path, self.config)
        self.lbl_chat_msg_count.configure(text=f"Đang có: {len(chat_messages)} câu")
        self.lbl_title_count.configure(text=f"Đang có: {len(live_titles)} tiêu đề")
        self._refresh_video_summary_ui()
        self._refresh_hidden_image_summary_ui()
        self._refresh_title_summary_ui()
        if hasattr(self, "multi_profile_ctrl"):
            self.multi_profile_ctrl.follower_goals.clear_profile(f"p_{self.active_profile_id}")
            self.multi_profile_ctrl.refresh_video_badges()

    def _on_switch_title_now_click(self):
        self._save_config_from_ui()
        pool = self.config.get("live_title_pool") or []
        res = pick_next_title(
            pool,
            self.title_state_path,
            profile_key=f"p_{self.active_profile_id}",
            shared_claims_path=app_data_dir() / "shared_title_claims.json",
        )
        if not res.get("success"):
            messagebox.showwarning("Tiêu Đề LIVE", res.get("error", "Không thể chọn tiêu đề tiếp theo"))
            return
        self.watcher.issue_command(
            "SWITCH_TITLE",
            {
                "title": res["title"],
                "played_count": res["played_count"],
                "total_count": res["total_count"],
                "cycle_reset": res["cycle_reset"],
            },
        )
        append_event_log(
            self.ipc_dir,
            "USER_SWITCH_TITLE",
            f"Đã gửi lệnh đổi Tiêu đề LIVE sang: \"{res['title']}\" ({res['played_count']}/{res['total_count']})",
            {},
        )
        self._refresh_title_summary_ui()

    def _refresh_title_summary_ui(self, state: dict | None = None):
        pool = self.config.get("live_title_pool") or []
        if not pool:
            self.lbl_title_status.configure(
                text="📝 Danh sách trống — Nhập mỗi dòng 1 tiêu đề rồi bấm Lưu.",
                fg="#9ea4b8",
            )
            return
        summary = get_title_summary(pool, self.title_state_path)
        cur = (state or {}).get("current_live_title") or summary.get("current_title") or "Chưa đổi"
        short_cur = (cur[:36] + "…") if len(cur) > 36 else cur
        self.lbl_title_status.configure(
            text=f"📝 Vòng này: {summary['played_count']}/{summary['total_count']} | Đang dùng: \"{short_cur}\"",
            fg="#00e676" if self.config.get("title_rotation_enabled") else "#d0d6e8",
        )

    def _on_copy_marquee_url_click(self):
        url = self.marquee_server.marquee_url_for(f"p_{self.active_profile_id}")
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.root.update()
        except Exception:
            pass
        self.lbl_marquee_status.configure(
            text=f"📋 Đã copy link: {url} — Dán vào Add source → Link trong TikTok LIVE Studio!",
            fg="#00e676",
        )

    def _on_add_marquee_source_click(self):
        self._save_config_from_ui()
        url = self.marquee_server.marquee_url_for(f"p_{self.active_profile_id}")
        self.watcher.issue_command("ADD_MARQUEE_SOURCE", {"url": url})
        append_event_log(
            self.ipc_dir,
            "USER_ADD_MARQUEE",
            f"Đã gửi lệnh tự động thêm nguồn Link 'Live Marquee' ({url}) vào Scene TikTok LIVE Studio.",
            {},
        )
        self.lbl_marquee_status.configure(
            text="➕ Đã gửi lệnh thêm nguồn 'Live Marquee' vào Scene! Kiểm tra cửa sổ TikTok LIVE Studio để kéo vị trí.",
            fg="#00f2ea",
        )

    def _on_remove_marquee_source_click(self):
        self.watcher.issue_command("REMOVE_MARQUEE_SOURCE")
        append_event_log(
            self.ipc_dir,
            "USER_REMOVE_MARQUEE",
            "Đã gửi lệnh gỡ nguồn Browser 'Live Marquee' khỏi Scene để giải phóng ~100–150MB RAM.",
            {},
        )
        self.lbl_marquee_status.configure(
            text="🧹 Đã gửi lệnh gỡ 'Live Marquee' khỏi Scene (giải phóng tiến trình Chromium thừa)!",
            fg="#ffe066",
        )

    def _on_inject_test_marquee_comments_click(self):
        self._save_config_from_ui()
        now_ms = int(time.time() * 1000)
        sample_doc = {
            "anchor_user_id": "",
            "updated_ts": now_ms,
            "comments": [
                {"id": f"t1_{now_ms}", "user_id": "test_1", "nickname": "Alex_US", "content": "Hello from California!", "ts": now_ms},
                {"id": f"t2_{now_ms}", "user_id": "test_2", "nickname": "Maya_Star", "content": "Awesome video! Love this LIVE 🔥❤️", "ts": now_ms + 1},
                {"id": f"t3_{now_ms}", "user_id": "test_3", "nickname": "Liam99", "content": "So cool and funny haha 👏", "ts": now_ms + 2},
                {"id": f"t4_{now_ms}", "user_id": "test_4", "nickname": "TrollBot", "content": "fake recorded loop report", "ts": now_ms + 3},
            ],
        }
        atomic_write_json(self.ipc_dir / "live_comments.json", sample_doc)
        self.lbl_marquee_status.configure(
            text="🧪 Đã nạp 4 cmt mẫu (3 hợp lệ + 1 toxic bị chặn) -> Bấm '🌐 Xem thử' hoặc nhìn màn hình LIVE Studio!",
            fg="#ffe066",
        )

    def _on_clear_marquee_comments_click(self):
        atomic_write_json(self.ipc_dir / "live_comments.json", {"anchor_user_id": "", "updated_ts": int(time.time() * 1000), "comments": []})
        self.lbl_marquee_status.configure(
            text="🧹 Đã xóa danh sách bình luận chạy chữ (chuyển về câu chào mặc định).",
            fg="#9ea4b8",
        )

    def _switch_active_profile(self, p_id: int, label: str, ipc_dir: Path, logs_dir: Path):
        self.active_profile_id = int(p_id)
        self.active_profile_label = str(label)
        self.ipc_dir = Path(ipc_dir)
        self.ipc_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.ipc_dir / "config.json"
        self.video_state_path = self.ipc_dir / "video_state.json"
        self.image_state_path = self.ipc_dir / "image_state.json"
        self.title_state_path = self.ipc_dir / "title_state.json"
        self.watcher = LogWatcher(
            ipc_dir=self.ipc_dir,
            logs_dir=Path(logs_dir),
            hook_js_path=HOOK_JS_PATH,
            discover_fn=self._discover_preloads_for_watcher,
            rescan_interval_sec=30.0,
            async_alerts=True,
            profile_label=label,
        )
        cfg = default_config()
        saved = safe_read_json(self.config_path, default=None)
        if saved:
            cfg.update(saved)
        self.config = cfg
        try:
            self.lbl_active_profile.configure(text=f"  [Đang cấu hình: {label}]")
            if hasattr(self, "lbl_right_profile"):
                self.lbl_right_profile.configure(text=f"⚙ CẤU HÌNH RIÊNG: {label}")
            if hasattr(self, "btn_edit_profile_proxy"):
                if int(p_id) > 0:
                    self.btn_edit_profile_proxy.pack(side=tk.RIGHT, padx=(0, 6))
                else:
                    self.btn_edit_profile_proxy.pack_forget()
            self.var_enabled.set(bool(cfg.get("enabled", True)))
            self.var_cooldown_min.set(str(cfg.get("cooldown_min_sec", 30)))
            self.var_cooldown_max.set(str(cfg.get("cooldown_max_sec", 40)))
            self.var_use_jitter.set(bool(cfg.get("use_jitter", False)))
            self.var_max_hour.set(str(cfg.get("max_restarts_per_hour", 5)))
            self.var_filter_mode.set(str(cfg.get("filter_mode", "strict_restriction")))
            self.var_auto_rehook.set(bool(cfg.get("auto_rehook", True)))
            self.var_disable_allow_gifts.set(bool(cfg.get("disable_allow_gifts_before_live", True)))
            self.var_enable_auto_post.set(bool(cfg.get("enable_auto_post_before_live", True)))
            self.var_auto_disable_preview.set(bool(cfg.get("auto_disable_preview_on_live", False)))
            self.var_optimize_hw_decode.set(bool(cfg.get("optimize_media_hw_decode", True)))
            self.var_auto_minimize_on_live.set(bool(cfg.get("auto_minimize_on_live", False)))
            self.var_ram_watchdog_enabled.set(bool(cfg.get("ram_watchdog_enabled", False)))
            self.var_ram_watchdog_limit_mb.set(str(cfg.get("ram_watchdog_limit_mb", 2500)))
            self.var_batch_start_stagger_sec.set(str(cfg.get("batch_start_stagger_sec", 15)))
            self.var_sched_restart_enabled.set(bool(cfg.get("scheduled_restart_enabled", False)))
            self.var_sched_restart_min.set(str(cfg.get("scheduled_restart_min_min", 30)))
            self.var_sched_restart_max.set(str(cfg.get("scheduled_restart_max_min", 40)))
            self.var_follower_goal_enabled.set(bool(cfg.get("follower_goal_enabled", False)))
            self.var_follower_goal_target.set(
                str(sanitize_follower_target(cfg.get("follower_goal_target", 1000), default=1000))
            )
            self.var_machine.set(str(cfg.get("machine_name", "PC-LIVE")))
            self.var_tg_token.set(str(cfg.get("telegram_bot_token", "")))
            self.var_tg_chat.set(str(cfg.get("telegram_chat_id", "")))
            # Video Library per-profile fields
            self.var_video_enabled.set(bool(cfg.get("video_rotation_enabled", False)))
            self.var_video_source_name.set(str(cfg.get("video_source_name", "")))
            self.var_video_dir.set(str(cfg.get("video_library_dir", "")))
            self.var_video_periodic_enabled.set(bool(cfg.get("video_periodic_switch_enabled", False)))
            self.var_video_periodic_min.set(str(cfg.get("video_periodic_interval_min", 40)))
            self.var_video_switch_on_end.set(bool(cfg.get("video_switch_on_end_enabled", True)))
            self.var_hidden_image_enabled.set(bool(cfg.get("hidden_image_enabled", False)))
            self.var_hidden_image_dir.set(str(cfg.get("hidden_image_library_dir", "")))
            self.var_hidden_image_source_name.set(str(cfg.get("hidden_image_source_name", "")))
            self.var_img_flash_enabled.set(bool(cfg.get("image_flash_on_viewers_enabled", False)))
            self.var_img_flash_threshold.set(str(cfg.get("image_flash_viewer_threshold", 50)))
            self.var_img_flash_duration.set(str(cfg.get("image_flash_duration_sec", 5)))
            self.var_img_flash_cooldown.set(str(cfg.get("image_flash_cooldown_min", 10)))
            # Auto-Chat per-profile fields
            self.var_chat_enabled.set(bool(cfg.get("auto_chat_enabled", False)))
            self.var_chat_greeting_enabled.set(bool(cfg.get("auto_chat_greeting_enabled", True)))
            self.var_chat_human_typing.set(bool(cfg.get("auto_chat_human_typing", True)))
            self.var_chat_greetings.set(", ".join(cfg.get("auto_chat_greetings") or ["Hi", "Hello"]))
            self.var_chat_min_min.set(str(max(0.5, round(int(cfg.get("auto_chat_interval_min_sec", 120)) / 60, 1))))
            self.var_chat_max_min.set(str(max(0.5, round(int(cfg.get("auto_chat_interval_max_sec", 360)) / 60, 1))))
            self.txt_chat_messages.delete("1.0", tk.END)
            if cfg.get("auto_chat_messages"):
                self.txt_chat_messages.insert("1.0", "\n".join(cfg["auto_chat_messages"]))
            self.lbl_chat_msg_count.configure(text=f"Đang có: {len(cfg.get('auto_chat_messages') or [])} câu")
            # Title Rotation per-profile fields
            self.var_title_rotation_enabled.set(bool(cfg.get("title_rotation_enabled", False)))
            self.txt_live_titles.delete("1.0", tk.END)
            if cfg.get("live_title_pool"):
                self.txt_live_titles.insert("1.0", "\n".join(cfg["live_title_pool"]))
            self.lbl_title_count.configure(text=f"Đang có: {len(cfg.get('live_title_pool') or [])} tiêu đề")
            # Marquee per-profile fields
            self.var_marquee_enabled.set(bool(cfg.get("marquee_enabled", True)))
            self.var_marquee_interleave.set(bool(cfg.get("marquee_interleave_positive", True)))
            mq_mode = str(cfg.get("marquee_filter_mode", "block_toxic"))
            self.var_marquee_filter_label.set(
                self._mq_filter_key_to_label.get(mq_mode, "Chặn tiêu cực & toxic (Khuyên dùng)")
            )
            self.var_marquee_template.set(str(cfg.get("marquee_template", DEFAULT_MARQUEE_TEMPLATE)))
            self.var_marquee_idle_text.set(str(cfg.get("marquee_idle_text", DEFAULT_MARQUEE_IDLE_TEXT)))
            self.var_marquee_font_size.set(str(cfg.get("marquee_font_size", 26)))
            self.var_marquee_speed_px.set(str(cfg.get("marquee_speed_px", 65)))
            if hasattr(self, "var_marquee_url") and self.marquee_server:
                self.var_marquee_url.set(self.marquee_server.marquee_url_for(f"p_{p_id}"))
        except Exception:
            pass
        self._last_event_sig = None
        self._last_proc_check_ts = 0.0
        self._refresh_video_summary_ui()
        self._refresh_hidden_image_summary_ui()
        self._refresh_title_summary_ui()

    def _on_edit_active_profile_click(self):
        if self.active_profile_id <= 0 or not hasattr(self, "multi_profile_ctrl"):
            messagebox.showinfo(
                "Studio Gốc (Mặc định)",
                "Studio Gốc dùng trực tiếp mạng máy thật (không gắn Proxy).\n"
                "Hãy chọn hoặc tạo Profile (#1, #2...) ở cột trái để gắn & sửa Proxy riêng!",
            )
            return
        self.multi_profile_ctrl._edit_profile(self.active_profile_id)

    def _apply_config_to_all_profiles(self):
        self._save_config_from_ui()
        if not hasattr(self, "multi_profile_ctrl"):
            return
        self.multi_profile_ctrl._open_sync_config_dialog()

    def _on_close_window(self):
        try:
            if hasattr(self, "multi_profile_ctrl"):
                self.multi_profile_ctrl.shutdown()
        except Exception:
            pass
        try:
            self.marquee_server.stop()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def _clear_event_logs(self):
        ev_file = self.ipc_dir / "events.jsonl"
        try:
            if ev_file.exists():
                ev_file.write_text("", encoding="utf-8")
            self.log_box.delete("1.0", tk.END)
            self._last_event_sig = None
        except OSError:
            pass

    def _reset_update_button(self):
        ver = self.local_version_info.get("version", "2.3.0")
        if self._latest_update_info and self._latest_update_info.get("update_available"):
            rver = self._latest_update_info.get("remote_version", "")
            self.btn_update.configure(
                text=f"⬆️ Cập nhật v{rver}!",
                bg="#ff9100",
                fg="#12141c",
                state=tk.NORMAL,
            )
        else:
            self.btn_update.configure(
                text=f"⬆️ Kiểm tra Update (v{ver})",
                bg="#2d3246",
                fg="#00f2ea",
                state=tk.NORMAL,
            )

    def _check_update_background(self):
        if self._update_busy:
            return

        def _worker():
            res = check_for_update(BASE_DIR, timeout=8)
            if res.get("update_available"):
                def _on_found():
                    self._latest_update_info = res
                    if not self._update_busy:
                        self._reset_update_button()
                try:
                    self.root.after(0, _on_found)
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_check_update_click(self):
        if self._update_busy:
            return
        if self._latest_update_info and self._latest_update_info.get("update_available"):
            self._prompt_and_apply_update(self._latest_update_info)
            return

        self._update_busy = True
        self.btn_update.configure(text="⏳ Đang kiểm tra...", state=tk.DISABLED)

        def _worker():
            res = check_for_update(BASE_DIR, timeout=10)

            def _finish():
                self._update_busy = False
                status = res.get("status")
                if status == "update_available":
                    self._latest_update_info = res
                    self._reset_update_button()
                    self._prompt_and_apply_update(res)
                elif status == "up_to_date":
                    self._latest_update_info = None
                    self._reset_update_button()
                    messagebox.showinfo(
                        "Đã là bản mới nhất",
                        f"Bạn đang dùng phiên bản mới nhất (v{res.get('local_version')}).",
                    )
                elif status == "unconfigured":
                    self._reset_update_button()
                    messagebox.showinfo(
                        "Chưa cấu hình nguồn Update (GitHub)",
                        "Để bật tự động Update cho mọi máy:\n\n"
                        "1. Tạo 1 repository Public trên GitHub và đẩy code tool lên.\n"
                        "2. Mở file version.json trong thư mục tool và điền:\n"
                        '   "github_repo": "ten-github/ten-repo"\n'
                        "3. Khi cần ra bản mới, tăng số \"version\" trong version.json rồi push lên GitHub.\n"
                        "   Máy bạn bè bấm nút Update là tự tải & cài bản mới ngay!",
                    )
                else:
                    self._reset_update_button()
                    messagebox.showerror(
                        "Lỗi kiểm tra Update",
                        res.get("error") or "Không thể kiểm tra cập nhật lúc này.",
                    )

            try:
                self.root.after(0, _finish)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _prompt_and_apply_update(self, info: dict):
        local_v = info.get("local_version", self.local_version_info.get("version", ""))
        remote_v = info.get("remote_version", "")
        changelog = info.get("changelog", "") or "Cải thiện độ ổn định và tính năng mới."
        confirm = messagebox.askyesno(
            f"Có bản cập nhật mới v{remote_v}",
            f"Phiên bản hiện tại: v{local_v}\n"
            f"Phiên bản mới nhất: v{remote_v}\n\n"
            f"Nội dung cập nhật:\n{changelog}\n\n"
            "Toàn bộ cấu hình, kho video và câu chat của bạn sẽ được GIỮ NGUYÊN 100%.\n"
            "Bạn có muốn tải và cập nhật ngay bây giờ không?",
        )
        if not confirm:
            return

        self._update_busy = True
        self.btn_update.configure(text="⏳ Đang tải bản mới...", state=tk.DISABLED)

        def _worker():
            res = download_and_apply_update(BASE_DIR, info.get("zip_url", ""), timeout=30)

            def _done():
                self._update_busy = False
                if not res.get("success"):
                    self._reset_update_button()
                    messagebox.showerror(
                        "Cập nhật thất bại",
                        res.get("error") or "Không thể áp dụng bản cập nhật.",
                    )
                    return

                new_v = res.get("new_version", remote_v)
                append_event_log(
                    self.ipc_dir,
                    "UPDATE",
                    f"Đã cập nhật Tool từ v{local_v} lên v{new_v} ({len(res.get('updated_files') or [])} file).",
                )
                hook_note = (
                    "\n\n⚠️ Lưu ý: Bản cập nhật có thay đổi file Hook.\n"
                    "Sau khi Tool tự mở lại, hãy bấm nút '✅ Kích hoạt / Cập nhật Hook' "
                    "rồi khởi động lại TikTok LIVE Studio để áp dụng Hook mới."
                    if res.get("hook_changed")
                    else ""
                )
                messagebox.showinfo(
                    "Cập nhật thành công!",
                    f"Đã cập nhật thành công lên v{new_v}!{hook_note}\n\nTool sẽ tự khởi động lại ngay bây giờ.",
                )
                self._restart_self_after_update()

            try:
                self.root.after(0, _done)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _restart_self_after_update(self):
        try:
            subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve())],
                cwd=str(BASE_DIR),
                close_fds=True,
            )
        except Exception as exc:
            messagebox.showwarning(
                "Tự mở lại thất bại",
                f"Đã cập nhật xong nhưng không tự mở lại được ({exc}).\nHãy chạy lại Chay_Tool_Auto_Restart.bat.",
            )
            self._reset_update_button()
            return
        try:
            self.root.destroy()
        except Exception:
            os._exit(0)

    def _on_publish_update_click(self):
        if self._update_busy:
            return
        if not is_git_repo_dir(BASE_DIR):
            messagebox.showwarning("Không hỗ trợ", "Chức năng này chỉ dành cho máy chủ phát triển có kho Git.")
            return

        self.local_version_info = read_local_version(BASE_DIR)
        cur_ver = self.local_version_info.get("version", "2.3.0")
        repo = self.local_version_info.get("github_repo", "")
        branch = self.local_version_info.get("branch", "main")
        suggested_ver = bump_patch_version(cur_ver)

        dlg = tk.Toplevel(self.root)
        dlg.title("🚀 Đẩy Bản Cập Nhật Mới Lên GitHub")
        dlg.geometry("520x350")
        dlg.resizable(False, False)
        dlg.configure(bg="#1b1e2b")
        dlg.transient(self.root)
        dlg.grab_set()

        tk.Label(
            dlg,
            text="🚀 ĐẨY BẢN CẬP NHẬT MỚI LÊN GITHUB",
            bg="#1b1e2b",
            fg="#00f2ea",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor=tk.W, padx=16, pady=(14, 4))

        tk.Label(
            dlg,
            text=f"Kho GitHub: {repo or '(Chưa cấu hình)'} (nhánh: {branch})  |  Bản hiện tại: v{cur_ver}",
            bg="#1b1e2b",
            fg="#9ea4b8",
            font=("Segoe UI", 9),
        ).pack(anchor=tk.W, padx=16, pady=(0, 10))

        ver_row = tk.Frame(dlg, bg="#1b1e2b")
        ver_row.pack(fill=tk.X, padx=16, pady=(0, 8))
        tk.Label(
            ver_row,
            text="Phiên bản mới (X.Y.Z):",
            bg="#1b1e2b",
            fg="#e8eaf0",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT)
        var_new_ver = tk.StringVar(value=suggested_ver)
        tk.Entry(
            ver_row,
            textvariable=var_new_ver,
            width=14,
            bg="#262a3b",
            fg="#00e676",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 10, "bold"),
        ).pack(side=tk.LEFT, padx=(10, 0), ipady=3)

        tk.Label(
            dlg,
            text="Nội dung thay đổi (Changelog hiển thị cho bạn bè khi cập nhật):",
            bg="#1b1e2b",
            fg="#e8eaf0",
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor=tk.W, padx=16, pady=(4, 4))

        txt_changelog = tk.Text(
            dlg,
            height=5,
            bg="#262a3b",
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 9),
            wrap=tk.WORD,
        )
        txt_changelog.pack(fill=tk.X, padx=16, pady=(0, 8))
        txt_changelog.insert("1.0", f"v{suggested_ver}: Cập nhật tính năng & sửa lỗi mới nhất.")

        var_rebuild_zip = tk.BooleanVar(value=True)
        tk.Checkbutton(
            dlg,
            text="Tự động đóng gói lại file ZIP mới trong thư mục dist\\",
            variable=var_rebuild_zip,
            bg="#1b1e2b",
            fg="#e8eaf0",
            selectcolor="#262a3b",
            activebackground="#1b1e2b",
            activeforeground="#ffffff",
            font=("Segoe UI", 9),
        ).pack(anchor=tk.W, padx=16, pady=(0, 8))

        lbl_status = tk.Label(
            dlg,
            text="Sau khi đẩy thành công, máy bạn bè chỉ cần bấm Update là tự tải bản mới!",
            bg="#1b1e2b",
            fg="#9ea4b8",
            font=("Segoe UI", 8),
        )
        lbl_status.pack(anchor=tk.W, padx=16, pady=(0, 10))

        btn_row = tk.Frame(dlg, bg="#1b1e2b")
        btn_row.pack(fill=tk.X, padx=16, pady=(0, 12))

        def _start_publish():
            new_v = var_new_ver.get().strip()
            notes = txt_changelog.get("1.0", tk.END).strip()
            rebuild = bool(var_rebuild_zip.get())
            self._update_busy = True
            btn_go.configure(text="⏳ Đang commit & đẩy lên GitHub...", state=tk.DISABLED)
            btn_cancel.configure(state=tk.DISABLED)
            lbl_status.configure(text="Đang thực hiện git add / commit / push origin...", fg="#ffb800")

            def _worker():
                res = publish_update_to_github(BASE_DIR, new_v, notes, rebuild_zip=rebuild)

                def _done():
                    self._update_busy = False
                    if not res.get("success"):
                        btn_go.configure(text="🚀 Xác nhận Đẩy lên GitHub", state=tk.NORMAL)
                        btn_cancel.configure(state=tk.NORMAL)
                        lbl_status.configure(text="Đẩy bản mới thất bại. Xem chi tiết thông báo lỗi.", fg="#ff3b5c")
                        messagebox.showerror("Đẩy Update thất bại", res.get("error") or "Không thể đẩy lên GitHub.", parent=dlg)
                        return

                    nv = res.get("new_version", new_v)
                    self.local_version_info = read_local_version(BASE_DIR)
                    self._latest_update_info = None
                    self.root.title(f"TikTok LIVE Studio - Auto Restart, Kho Video & Tương Tác Chat (v{nv} Multi-VM)")
                    self._reset_update_button()
                    append_event_log(
                        self.ipc_dir,
                        "PUBLISH_UPDATE",
                        f"Đã đẩy bản mới v{nv} lên GitHub ({res.get('commit_hash', '')}).",
                    )
                    zip_note = f"\nFile ZIP mới: {res.get('zip_path')}" if res.get("zip_path") else ""
                    dlg.destroy()
                    messagebox.showinfo(
                        "Đẩy bản mới thành công!",
                        f"Đã đẩy phiên bản v{nv} (commit {res.get('commit_hash', '')}) lên GitHub thành công!{zip_note}\n\n"
                        "Máy bạn bè mở Tool hoặc bấm nút '⬆️ Kiểm tra Update' sẽ tự nhận và cập nhật ngay!",
                    )

                try:
                    self.root.after(0, _done)
                except Exception:
                    pass

            threading.Thread(target=_worker, daemon=True).start()

        btn_go = tk.Button(
            btn_row,
            text="🚀 Xác nhận Đẩy lên GitHub",
            command=_start_publish,
            bg="#00c853",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=14,
            pady=6,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )
        btn_go.pack(side=tk.RIGHT)

        btn_cancel = tk.Button(
            btn_row,
            text="Hủy",
            command=dlg.destroy,
            bg="#3a3d4d",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=14,
            pady=6,
            cursor="hand2",
            font=("Segoe UI", 9),
        )
        btn_cancel.pack(side=tk.RIGHT, padx=(0, 8))

    def _poll_loop(self):
        try:
            # MultiProfileTabController already polls LogWatcher & Auto-Rehook for all profiles on a background thread.
            state = safe_read_json(self.ipc_dir / "state.json", default={})
            status = state.get("status", "IDLE")
            label_text, color = STATUS_LABELS_VI.get(status, (f"Trạng thái: {status}", "#00f2ea"))
            reason = state.get("last_violation_reason", "")
            if status in ("WAITING_COOLDOWN", "STOPPING"):
                rem = state.get("countdown_remaining", 0)
                label_text = f"⏳ ĐANG NGHỈ CHỜ PHÁT LẠI: Còn {rem} giây... ({reason})"
            elif status in ("PAUSED_BREAKER", "PAUSED_FATAL", "PAUSED_GOAL") and reason:
                label_text = f"{label_text} — {reason}"

            self.state_banner.configure(text=label_text, fg=color)
            self._active_is_live = status == "LIVE" or bool(state.get("is_live"))
            if hasattr(self, "btn_toggle_live_main"):
                is_pending_launch = (
                    hasattr(self, "multi_profile_ctrl")
                    and self.active_profile_id in self.multi_profile_ctrl._pending_auto_live
                )
                if is_pending_launch:
                    self.btn_toggle_live_main.configure(text="⏳ Đang mở Studio...", bg="#fb8c00")
                elif self._active_is_live:
                    self.btn_toggle_live_main.configure(text="⏹ Dừng LIVE", bg="#b91c1c")
                else:
                    self.btn_toggle_live_main.configure(text="🔴 Phát LIVE", bg="#fe2c55")
            prev_on = state.get("canvas_preview_on")
            if isinstance(prev_on, bool):
                self._active_preview_on = prev_on
            if hasattr(self, "btn_toggle_preview"):
                if self._active_preview_on:
                    self.btn_toggle_preview.configure(text="⚡ Tắt Preview", bg="#2d3246", fg="#ffe066")
                else:
                    self.btn_toggle_preview.configure(text="👁 Bật Preview", bg="#065f46", fg="#ffffff")
            self.lbl_countdown.configure(text=f"⏱ Đếm ngược: {state.get('countdown_remaining', 0)}s")
            self.lbl_restarts.configure(
                text=f"🔁 Tổng lần phát lại: {state.get('restart_count_total', 0)} (Trong 1h qua: {state.get('restarts_last_hour', 0)})"
            )
            if hasattr(self, "lbl_live_viewers"):
                ls_main = state.get("live_stats") if isinstance(state.get("live_stats"), dict) else {}
                v_raw = ls_main.get("viewers")
                p_raw = ls_main.get("peak_viewers")
                if self._active_is_live and v_raw is not None and not isinstance(v_raw, bool):
                    try:
                        v_num = max(0, int(v_raw))
                        peak_part = ""
                        if p_raw is not None and not isinstance(p_raw, bool):
                            p_num = max(v_num, int(p_raw))
                            if p_num > 0:
                                peak_part = f" (Đỉnh: {p_num:,})"
                        self.lbl_live_viewers.configure(
                            text=f"👁 Đang xem: {v_num:,}{peak_part}",
                            fg="#00f2ea",
                        )
                    except (TypeError, ValueError):
                        self.lbl_live_viewers.configure(text="👁 Đang xem: --", fg="#9ea4b8")
                else:
                    self.lbl_live_viewers.configure(text="👁 Đang xem: --", fg="#9ea4b8")

            last_ts = state.get("last_updated_ts", 0)
            age_sec = (time.time() * 1000 - last_ts) / 1000.0 if last_ts else 9999
            if age_sec < 6:
                self.lbl_heartbeat.configure(text="💓 Tín hiệu Hook: ĐANG KẾT NỐI TỐT", fg="#00e676")
            else:
                now_sec = time.time()
                if now_sec - self._last_proc_check_ts >= 5.0:
                    self._last_proc_check_ts = now_sec
                    self._last_studio_running = self._is_active_profile_running()
                if self._last_studio_running:
                    self.lbl_heartbeat.configure(
                        text=f"⚠️ {self.active_profile_label} đang mở nhưng chưa nạp Hook (Hãy bấm Khởi động lại App)",
                        fg="#ffb800",
                    )
                else:
                    self.lbl_heartbeat.configure(
                        text=f"⚪ {self.active_profile_label} đang tắt — Bấm '▶ Mở' bên cột trái để mở",
                        fg="#9ea4b8",
                    )

            now_vid_ts = time.time()
            if now_vid_ts - self._last_sys_health_ts >= 3.0 and hasattr(self, "lbl_sys_health"):
                self._last_sys_health_ts = now_vid_ts
                hs = self.sys_monitor.sample()
                self.lbl_sys_health.configure(text=hs["text"], fg=hs["color"])
            if now_vid_ts - self._last_video_summary_ts >= 3.0:
                self._last_video_summary_ts = now_vid_ts
                self._refresh_video_summary_ui(state)
                self._refresh_hidden_image_summary_ui()
                self._refresh_title_summary_ui(state)

            if hasattr(self, "lbl_img_flash_status"):
                fl_showing = bool(state.get("image_flash_showing"))
                fl_cnt = int(state.get("image_flash_count") or 0)
                fl_cd_until = int(state.get("image_flash_cooldown_until_ts") or 0)
                now_ms = int(time.time() * 1000)
                if fl_showing:
                    self.lbl_img_flash_status.configure(
                        text=f"✨ Đang HIỆN ảnh trên màn hình LIVE... (Đã bật: {fl_cnt} lần)",
                        fg="#00e676",
                    )
                elif fl_cd_until > now_ms:
                    rem_s = max(0, (fl_cd_until - now_ms) // 1000)
                    fm, fs = divmod(rem_s, 60)
                    self.lbl_img_flash_status.configure(
                        text=f"⏳ Đang nghỉ chống trùng ảnh: còn {fm}p {fs:02d}s | Đã bật: {fl_cnt} lần",
                        fg="#ffb800",
                    )
                elif self.config.get("image_flash_on_viewers_enabled"):
                    thr = self.config.get("image_flash_viewer_threshold", 50)
                    dur_s = self.config.get("image_flash_duration_sec", 5)
                    self.lbl_img_flash_status.configure(
                        text=f"👁 Đang canh mốc ≥ {thr} mắt xem -> Hiện ảnh {dur_s}s | Đã bật: {fl_cnt} lần",
                        fg="#00f2ea",
                    )
                else:
                    self.lbl_img_flash_status.configure(text="", fg="#9ea4b8")

            next_vid_ts = state.get("next_video_switch_at_ts", 0) or 0
            if next_vid_ts > 0 and status == "LIVE":
                rem_vid = max(0, int((next_vid_ts - time.time() * 1000) / 1000))
                mins_r, secs_r = divmod(rem_vid, 60)
                self.lbl_video_next_switch.configure(text=f"⏱ Đổi video kế tiếp: {mins_r}p {secs_r:02d}s", fg="#ffb800")
            elif self.config.get("video_periodic_switch_enabled"):
                self.lbl_video_next_switch.configure(text="⏱ Đang chờ lên LIVE để đếm chu kỳ đổi video...", fg="#9ea4b8")
            else:
                self.lbl_video_next_switch.configure(text="", fg="#9ea4b8")

            next_sched_ts = state.get("next_scheduled_restart_at_ts", 0) or 0
            if next_sched_ts > 0 and status == "LIVE":
                rem_sched = max(0, int((next_sched_ts - time.time() * 1000) / 1000))
                sm, ss = divmod(rem_sched, 60)
                self.lbl_scheduled_restart.configure(text=f"⏱ Chủ động phát lại sau: {sm}p {ss:02d}s", fg="#ffb800")
            elif self.config.get("scheduled_restart_enabled"):
                self.lbl_scheduled_restart.configure(text="⏱ Đang chờ lên LIVE...", fg="#9ea4b8")
            else:
                self.lbl_scheduled_restart.configure(text="", fg="#9ea4b8")

            # Update Follower Goal progress label
            if self.config.get("follower_goal_enabled"):
                tgt_f = sanitize_follower_target(self.config.get("follower_goal_target", 1000), default=1000)
                cur_f = (
                    self.multi_profile_ctrl.get_follower_count(self.active_profile_id)
                    if hasattr(self, "multi_profile_ctrl")
                    else None
                )
                if cur_f is None and isinstance(state.get("channel_info"), dict):
                    raw_fc = state["channel_info"].get("follower_count")
                    if raw_fc is not None:
                        try:
                            cur_f = int(raw_fc)
                        except (TypeError, ValueError):
                            cur_f = None
                if status == "PAUSED_GOAL":
                    self.lbl_follower_goal_status.configure(
                        text=f"✅ Đã đạt mục tiêu {tgt_f:,} follow!",
                        fg="#00e676",
                    )
                elif cur_f is not None:
                    self.lbl_follower_goal_status.configure(
                        text=f"🎯 Hiện tại: {cur_f:,} / {tgt_f:,}",
                        fg="#00e676" if cur_f >= tgt_f else "#00f2ea",
                    )
                else:
                    self.lbl_follower_goal_status.configure(
                        text=f"🎯 Mục tiêu: {tgt_f:,} (đang đọc số follow...)",
                        fg="#9ea4b8",
                    )
            else:
                self.lbl_follower_goal_status.configure(text="", fg="#9ea4b8")

            # Update Auto-Chat live status
            chat_cnt = state.get("chat_sent_count", 0)
            last_chat = state.get("last_chat_text", "")
            chat_err = state.get("last_chat_error", "")
            next_at = state.get("next_chat_at_ts", 0) or 0
            rem_chat = max(0, int((next_at - time.time() * 1000) / 1000)) if next_at else 0
            if chat_err:
                self.lbl_chat_status.configure(
                    text=f"💬 Đã gửi: {chat_cnt} tin | ⚠️ {chat_err}",
                    fg="#ffb800",
                )
            elif rem_chat > 0:
                short_last = (last_chat[:26] + "…") if len(last_chat) > 26 else (last_chat or "Chưa gửi")
                self.lbl_chat_status.configure(
                    text=f"💬 Đã gửi: {chat_cnt} tin | Gần nhất: \"{short_last}\" | Lượt tới: ~{rem_chat}s",
                    fg="#00e676",
                )
            else:
                self.lbl_chat_status.configure(
                    text=f"💬 Đã gửi: {chat_cnt} tin | {'Đang chờ lên LIVE...' if self.config.get('auto_chat_enabled') else 'Đang tắt'}",
                    fg="#9ea4b8",
                )

            # Update Live Marquee stats
            mq_payload = self.marquee_server.get_current_payload(f"p_{self.active_profile_id}")
            mq_stats = mq_payload.get("stats") or {}
            if mq_stats.get("total_raw", 0) > 0:
                self.lbl_marquee_status.configure(
                    text=(
                        f"✨ Chữ Chạy LIVE: {mq_stats.get('safe_count', 0)} người hợp lệ | "
                        f"🌟 {mq_stats.get('positive_count', 0)} cmt tích cực | "
                        f"🛡️ Đã chặn {mq_stats.get('blocked_count', 0)} toxic/spam"
                    ),
                    fg="#00e676",
                )

            events = read_recent_events(self.ipc_dir, limit=120)
            ev_sig = compute_events_signature(events)
            if ev_sig != self._last_event_sig:
                self._last_event_sig = ev_sig
                self.log_box.delete("1.0", tk.END)
                for ev in events:
                    line = f"[{ev.get('time_str', '')}] [{ev.get('type', 'INFO')}] {ev.get('message', '')}\n"
                    self.log_box.insert(tk.END, line)
                self.log_box.see(tk.END)
        except Exception:
            pass

        self.root.after(1000, self._poll_loop)


def main():
    parser = argparse.ArgumentParser(description="TikTok LIVE Studio Auto-Restart Tool")
    parser.add_argument("--elevated-action", choices=["install", "uninstall", "restart"], help="Internal UAC elevated hook action")
    parser.add_argument("--preloads", type=str, default="", help="Pipe-separated preload paths")
    parser.add_argument("--exe-path", type=str, default="", help="Path to TikTok LIVE Studio Launcher/exe")
    parser.add_argument("--install-now", action="store_true", help="Install hook immediately via CLI")
    args = parser.parse_args()

    if args.elevated_action:
        ipc_dir = get_ipc_dir()
        if args.elevated_action in ("install", "uninstall") and args.preloads:
            for raw_p in args.preloads.split("|"):
                if not raw_p.strip():
                    continue
                p = Path(raw_p.strip())
                if not p.exists():
                    continue
                if args.elevated_action == "install":
                    install_hook_to_preload(p, HOOK_JS_PATH, ipc_dir)
                else:
                    uninstall_hook_from_preload(p)
        elif args.elevated_action == "restart":
            exe_target = Path(args.exe_path) if args.exe_path else discover_tiktok_studio_paths().get("exe_path")
            restart_tiktok_studio(exe_target)
        return

    if args.install_now:
        ipc_dir = get_ipc_dir()
        cfg_path = ipc_dir / "config.json"
        if not cfg_path.exists():
            atomic_write_json(cfg_path, default_config())
        info = discover_tiktok_studio_paths()
        for pr in info.get("preload_files") or []:
            res = install_hook_to_preload(pr, HOOK_JS_PATH, ipc_dir)
            print("Install result:", res)
        return

    enable_windows_dpi_awareness()
    root = tk.Tk()
    TikTokAutoRestartApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
