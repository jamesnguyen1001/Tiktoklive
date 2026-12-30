"""Modal dialogs for Multi-Profile management (Profile, Timer, Config Sync, Follower Stats).

Zero third-party dependencies (pure tkinter/ttk + core/* stdlib modules).
"""

from __future__ import annotations

import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from core.clone_manager import StudioProfile
from core.follower_stats import DailyFollowerTracker, format_follower_delta
from core.proxy_helper import check_proxy_connection
from core.shutdown_timer import format_remaining, parse_when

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


class ProfileDialog(tk.Toplevel):
    """Modal dialog to create or edit a TikTok LIVE Studio profile + proxy + dedicated video folder."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        initial: StudioProfile | None = None,
        initial_video_dir: str = "",
    ) -> None:
        super().__init__(parent)
        self.title(title)
        self.geometry("540x410")
        self.resizable(False, False)
        self.configure(bg=C_BG)
        self.transient(parent)
        self.grab_set()
        self.result: dict[str, str] | None = None

        tk.Label(self, text="Tên Profile:", bg=C_BG, fg=C_TEXT, font=("Segoe UI", 10, "bold")).pack(
            anchor=tk.W, padx=16, pady=(14, 4)
        )
        self.name_var = tk.StringVar(value=initial.name if initial else "")
        tk.Entry(
            self,
            textvariable=self.name_var,
            bg=C_INNER,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 10),
        ).pack(fill=tk.X, padx=16, ipady=5)

        tk.Label(
            self,
            text="Proxy riêng (HTTP / SOCKS5 — dạng ip:port hoặc ip:port:user:pass):",
            bg=C_BG,
            fg=C_TEXT,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor=tk.W, padx=16, pady=(12, 4))

        prow = tk.Frame(self, bg=C_BG)
        prow.pack(fill=tk.X, padx=16)

        init_proxy = (initial.proxy if initial else "").strip()
        init_scheme = "SOCKS5" if init_proxy.lower().startswith("socks") else "HTTP"
        display_proxy = init_proxy.split("://", 1)[1] if "://" in init_proxy else init_proxy

        self.proxy_type_var = tk.StringVar(value=init_scheme)
        ttk.Combobox(
            prow,
            textvariable=self.proxy_type_var,
            values=["HTTP", "SOCKS5"],
            state="readonly",
            width=9,
        ).pack(side=tk.LEFT, padx=(0, 6))

        self.proxy_var = tk.StringVar(value=display_proxy)
        tk.Entry(
            prow,
            textvariable=self.proxy_var,
            bg=C_INNER,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 10),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=5, padx=(0, 6))

        self.btn_test = tk.Button(
            prow,
            text="Test Proxy",
            command=self._test_proxy,
            bg=C_BLUE,
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )
        self.btn_test.pack(side=tk.RIGHT)

        self.lbl_proxy_status = tk.Label(self, text="", bg=C_BG, fg=C_SUB, font=("Segoe UI", 9), anchor=tk.W)
        self.lbl_proxy_status.pack(fill=tk.X, padx=16, pady=(3, 4))

        # Dedicated Video Folder picker right inside ProfileDialog
        tk.Label(
            self,
            text="🎬 Thư mục Kho Video riêng cho Profile này (tùy chọn):",
            bg=C_BG,
            fg=C_SEL,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor=tk.W, padx=16, pady=(6, 4))

        vrow = tk.Frame(self, bg=C_BG)
        vrow.pack(fill=tk.X, padx=16)
        self.video_dir_var = tk.StringVar(value=(initial_video_dir or "").strip())
        tk.Entry(
            vrow,
            textvariable=self.video_dir_var,
            bg=C_INNER,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=5, padx=(0, 6))
        tk.Button(
            vrow,
            text="Chọn thư mục...",
            command=self._choose_video_dir,
            bg=C_BORDER,
            fg=C_TEXT,
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
            font=("Segoe UI", 9),
        ).pack(side=tk.RIGHT)

        tk.Label(self, text="Ghi chú:", bg=C_BG, fg=C_TEXT, font=("Segoe UI", 10, "bold")).pack(
            anchor=tk.W, padx=16, pady=(10, 4)
        )
        self.notes_var = tk.StringVar(value=initial.notes if initial else "")
        tk.Entry(
            self,
            textvariable=self.notes_var,
            bg=C_INNER,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 10),
        ).pack(fill=tk.X, padx=16, ipady=5)

        btn_row = tk.Frame(self, bg=C_BG)
        btn_row.pack(fill=tk.X, padx=16, pady=(16, 12))
        tk.Button(
            btn_row,
            text="💾 Lưu Profile",
            command=self._save,
            bg=C_GREEN,
            fg="#ffffff",
            relief=tk.FLAT,
            padx=16,
            pady=6,
            cursor="hand2",
            font=("Segoe UI", 10, "bold"),
        ).pack(side=tk.RIGHT, padx=(8, 0))
        tk.Button(
            btn_row,
            text="Hủy",
            command=self.destroy,
            bg=C_BORDER,
            fg=C_TEXT,
            relief=tk.FLAT,
            padx=14,
            pady=6,
            cursor="hand2",
            font=("Segoe UI", 10),
        ).pack(side=tk.RIGHT)

    def _choose_video_dir(self) -> None:
        chosen = filedialog.askdirectory(
            parent=self,
            title="Chọn thư mục Kho Video cho Profile này",
            initialdir=self.video_dir_var.get() or None,
        )
        if chosen:
            self.video_dir_var.set(chosen)

    def _build_proxy_string(self) -> str:
        raw = self.proxy_var.get().strip()
        if not raw:
            return ""
        if "://" in raw:
            return raw
        sch = "socks5" if self.proxy_type_var.get() == "SOCKS5" else "http"
        return f"{sch}://{raw}"

    def _test_proxy(self) -> None:
        p = self._build_proxy_string()
        if not p:
            self.lbl_proxy_status.configure(text="Chưa nhập proxy.", fg=C_AMBER)
            return
        self.lbl_proxy_status.configure(text="⏳ Đang kiểm tra proxy...", fg=C_SEL)
        self.btn_test.configure(state=tk.DISABLED)

        def _worker() -> None:
            ok, msg, _canon = check_proxy_connection(p)
            try:
                self.after(0, lambda: self._apply_probe(ok, msg))
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_probe(self, ok: bool, msg: str) -> None:
        self.lbl_proxy_status.configure(text=msg, fg=C_GREEN if ok else C_RED)
        self.btn_test.configure(state=tk.NORMAL)

    def _save(self) -> None:
        self.result = {
            "name": self.name_var.get().strip(),
            "proxy": self._build_proxy_string(),
            "video_dir": self.video_dir_var.get().strip(),
            "notes": self.notes_var.get().strip(),
        }
        self.destroy()


class TimerDialog(tk.Toplevel):
    """Modal dialog to set a per-profile shutdown timer."""

    def __init__(self, parent: tk.Misc, profile_name: str) -> None:
        super().__init__(parent)
        self.title(f"Hẹn giờ tắt — {profile_name}")
        self.geometry("420x190")
        self.resizable(False, False)
        self.configure(bg=C_BG)
        self.transient(parent)
        self.grab_set()
        self.deadline: float | None = None

        tk.Label(
            self,
            text='Nhập thời gian (vd: "90p", "2h", "1h30", hoặc "22:30"):',
            bg=C_BG,
            fg=C_TEXT,
            font=("Segoe UI", 10),
        ).pack(anchor=tk.W, padx=16, pady=(16, 6))

        self.entry_var = tk.StringVar(value="1h30")
        ent = tk.Entry(
            self,
            textvariable=self.entry_var,
            bg=C_INNER,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 11),
        )
        ent.pack(fill=tk.X, padx=16, ipady=6)
        ent.focus_set()

        self.err_lbl = tk.Label(self, text="", bg=C_BG, fg=C_RED, font=("Segoe UI", 9))
        self.err_lbl.pack(anchor=tk.W, padx=16, pady=(4, 4))

        row = tk.Frame(self, bg=C_BG)
        row.pack(fill=tk.X, padx=16, pady=(10, 12))
        tk.Button(
            row,
            text="⏰ Đặt hẹn giờ",
            command=self._ok,
            bg=C_BLUE,
            fg="#ffffff",
            relief=tk.FLAT,
            padx=14,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 10, "bold"),
        ).pack(side=tk.RIGHT, padx=(8, 0))
        tk.Button(
            row,
            text="Hủy",
            command=self.destroy,
            bg=C_BORDER,
            fg=C_TEXT,
            relief=tk.FLAT,
            padx=12,
            pady=5,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

    def _ok(self) -> None:
        dl = parse_when(self.entry_var.get())
        if dl is None:
            self.err_lbl.configure(text='Định dạng chưa hợp lệ. Nhập kiểu "90p", "1h30" hoặc "22:30".')
            return
        self.deadline = dl
        self.destroy()


class SyncConfigDialog(tk.Toplevel):
    """Modal dialog to copy selected config groups from the active profile to other profiles."""

    def __init__(
        self,
        parent: tk.Misc,
        source_label: str,
        target_profiles: list[tuple[int, str]],
    ) -> None:
        super().__init__(parent)
        self.title("📋 Đồng bộ cấu hình sang Profile khác")
        self.geometry("540x480")
        self.resizable(False, False)
        self.configure(bg=C_BG)
        self.transient(parent)
        self.grab_set()
        self.result: dict[str, Any] | None = None

        tk.Label(
            self,
            text=f"Nguồn cấu hình: {source_label}",
            bg=C_BG,
            fg=C_SEL,
            font=("Segoe UI", 10, "bold"),
            anchor=tk.W,
        ).pack(fill=tk.X, padx=16, pady=(14, 4))

        tk.Label(
            self,
            text="Chọn nhóm cài đặt muốn sao chép:",
            bg=C_BG,
            fg=C_TEXT,
            font=("Segoe UI", 9, "bold"),
            anchor=tk.W,
        ).pack(fill=tk.X, padx=16, pady=(4, 4))

        self.var_core = tk.BooleanVar(value=True)
        self.var_chat_titles = tk.BooleanVar(value=True)
        self.var_follower_goal = tk.BooleanVar(value=False)
        self.var_media_dirs = tk.BooleanVar(value=False)

        opts_box = tk.Frame(self, bg=C_CARD, padx=10, pady=8)
        opts_box.pack(fill=tk.X, padx=16, pady=(0, 8))

        for var, txt, fg in (
            (self.var_core, "⚡ Auto-Restart, Tối ưu Hiệu năng, RAM Watchdog, Thu gọn & Mốc mắt xem", C_TEXT),
            (self.var_chat_titles, "💬 Auto-Chat, Tiêu đề LIVE & Chữ Chạy (Marquee)", C_TEXT),
            (self.var_follower_goal, "🎯 Mục tiêu Follow tự dừng LIVE", "#00e676"),
            (self.var_media_dirs, "🎬 Đường dẫn thư mục Kho Video & Kho Ảnh (thường nên để riêng từng acc)", "#ffb800"),
        ):
            tk.Checkbutton(
                opts_box,
                text=txt,
                variable=var,
                bg=C_CARD,
                fg=fg,
                selectcolor=C_INNER,
                activebackground=C_CARD,
                activeforeground=fg,
                font=("Segoe UI", 8, "bold"),
                anchor=tk.W,
                wraplength=475,
                justify=tk.LEFT,
            ).pack(fill=tk.X, pady=2)

        hdr_t = tk.Frame(self, bg=C_BG)
        hdr_t.pack(fill=tk.X, padx=16, pady=(4, 4))
        tk.Label(
            hdr_t,
            text="Chọn các Profile nhận cấu hình:",
            bg=C_BG,
            fg=C_TEXT,
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT)

        self._target_vars: list[tuple[int, tk.BooleanVar]] = []

        def _set_all(val: bool) -> None:
            for _, v in self._target_vars:
                v.set(val)

        tk.Button(
            hdr_t,
            text="Bỏ chọn",
            command=lambda: _set_all(False),
            bg=C_BORDER,
            fg=C_SUB,
            relief=tk.FLAT,
            padx=6,
            pady=1,
            cursor="hand2",
            font=("Segoe UI", 8),
        ).pack(side=tk.RIGHT, padx=(4, 0))
        tk.Button(
            hdr_t,
            text="Chọn hết",
            command=lambda: _set_all(True),
            bg=C_BORDER,
            fg=C_SEL,
            relief=tk.FLAT,
            padx=6,
            pady=1,
            cursor="hand2",
            font=("Segoe UI", 8),
        ).pack(side=tk.RIGHT)

        list_box = tk.Frame(self, bg=C_CARD, padx=10, pady=6)
        list_box.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 6))

        canvas = tk.Canvas(list_box, bg=C_CARD, highlightthickness=0, bd=0, height=130)
        sb = ttk.Scrollbar(list_box, orient=tk.VERTICAL, command=canvas.yview)
        inner = tk.Frame(canvas, bg=C_CARD)
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))

        for pid, lbl in target_profiles:
            v = tk.BooleanVar(value=True)
            self._target_vars.append((pid, v))
            tk.Checkbutton(
                inner,
                text=lbl,
                variable=v,
                bg=C_CARD,
                fg=C_TEXT,
                selectcolor=C_INNER,
                activebackground=C_CARD,
                activeforeground="#ffffff",
                font=("Segoe UI", 9),
                anchor=tk.W,
            ).pack(fill=tk.X, pady=1)

        tk.Label(
            self,
            text="🔒 Proxy riêng và dữ liệu đăng nhập của từng Profile luôn được giữ nguyên.",
            bg=C_BG,
            fg=C_SUB,
            font=("Segoe UI", 8, "italic"),
            anchor=tk.W,
        ).pack(fill=tk.X, padx=16, pady=(0, 6))

        btns = tk.Frame(self, bg=C_BG)
        btns.pack(fill=tk.X, padx=16, pady=(0, 12))
        tk.Button(
            btns,
            text="✅ Áp dụng đồng bộ",
            command=self._ok,
            bg=C_GREEN,
            fg="#ffffff",
            relief=tk.FLAT,
            padx=14,
            pady=6,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.RIGHT, padx=(8, 0))
        tk.Button(
            btns,
            text="Hủy",
            command=self.destroy,
            bg=C_BORDER,
            fg=C_TEXT,
            relief=tk.FLAT,
            padx=12,
            pady=6,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

    def _ok(self) -> None:
        target_ids = [pid for pid, v in self._target_vars if bool(v.get())]
        if not target_ids:
            messagebox.showwarning("Chưa chọn Profile", "Hãy chọn ít nhất 1 Profile đích để đồng bộ.", parent=self)
            return
        self.result = {
            "target_ids": target_ids,
            "include_core": bool(self.var_core.get()),
            "include_chat_titles": bool(self.var_chat_titles.get()),
            "include_follower_goal": bool(self.var_follower_goal.get()),
            "include_media_dirs": bool(self.var_media_dirs.get()),
        }
        self.destroy()


class FollowerStatsDialog(tk.Toplevel):
    """Modal showing daily, yesterday, and 7-day follower gains per account + shift baseline reset."""

    def __init__(
        self,
        parent: tk.Misc,
        tracker: DailyFollowerTracker,
        on_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.tracker = tracker
        self.on_changed = on_changed
        self.title("Thống kê tăng Follow (Hôm nay & 7 ngày)")
        self.configure(bg=C_BG)
        self.resizable(True, True)
        self.geometry("680x440")
        self.minsize(560, 340)
        self.transient(parent)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

        self._row_keys: dict[str, str] = {}
        self._build_ui()
        self.refresh_table()
        self.focus_set()

    def _build_ui(self) -> None:
        hdr = tk.Frame(self, bg=C_CARD, padx=14, pady=10)
        hdr.pack(fill=tk.X)
        tk.Label(
            hdr,
            text="📈 THỐNG KÊ TĂNG FOLLOW THEO TÀI KHOẢN",
            bg=C_CARD,
            fg=C_SEL,
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor=tk.W)
        tk.Label(
            hdr,
            text="Tự chốt mốc đầu ngày (00:00) theo từng @acc, lưu bền khi tắt/mở Tool. Dùng 'Đặt lại mốc' để đo riêng từng ca live.",
            bg=C_CARD,
            fg=C_SUB,
            font=("Segoe UI", 8),
        ).pack(anchor=tk.W, pady=(2, 0))

        # Summary metric strip
        strip = tk.Frame(self, bg=C_BG, padx=14, pady=10)
        strip.pack(fill=tk.X)
        self._sum_labels: dict[str, tk.Label] = {}
        for idx, (k, title, fg_col) in enumerate(
            (
                ("today", "HÔM NAY (TỔNG)", C_GREEN),
                ("yesterday", "HÔM QUA (TỔNG)", C_SEL),
                ("week", "7 NGÀY GẦN NHẤT", "#a78bfa"),
            )
        ):
            card = tk.Frame(strip, bg=C_CARD, padx=12, pady=8, highlightbackground=C_BORDER, highlightthickness=1)
            card.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0 if idx == 0 else 8, 0))
            tk.Label(card, text=title, bg=C_CARD, fg=C_SUB, font=("Segoe UI", 8, "bold")).pack(anchor=tk.W)
            lbl = tk.Label(card, text="+0", bg=C_CARD, fg=fg_col, font=("Segoe UI", 14, "bold"))
            lbl.pack(anchor=tk.W, pady=(2, 0))
            self._sum_labels[k] = lbl

        # Dark Treeview table
        tbl_wrap = tk.Frame(self, bg=C_BG)
        tbl_wrap.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 8))
        tbl_wrap.grid_rowconfigure(0, weight=1)
        tbl_wrap.grid_columnconfigure(0, weight=1)

        style = ttk.Style(self)
        style.configure(
            "FollowerStats.Treeview",
            background=C_CARD,
            foreground=C_TEXT,
            fieldbackground=C_CARD,
            rowheight=28,
            font=("Segoe UI", 9),
            borderwidth=0,
        )
        style.configure(
            "FollowerStats.Treeview.Heading",
            background=C_INNER,
            foreground=C_SEL,
            font=("Segoe UI", 9, "bold"),
            relief="flat",
        )
        style.map(
            "FollowerStats.Treeview",
            background=[("selected", "#1d4ed8")],
            foreground=[("selected", "#ffffff")],
        )

        cols = ("account", "current", "today", "yesterday", "week")
        self.tree = ttk.Treeview(
            tbl_wrap,
            columns=cols,
            show="headings",
            selectmode="browse",
            style="FollowerStats.Treeview",
        )
        self.tree.heading("account", text="Tài khoản / Profile", anchor=tk.W)
        self.tree.heading("current", text="Hiện tại", anchor=tk.E)
        self.tree.heading("today", text="Hôm nay", anchor=tk.E)
        self.tree.heading("yesterday", text="Hôm qua", anchor=tk.E)
        self.tree.heading("week", text="7 ngày", anchor=tk.E)

        self.tree.column("account", width=230, minwidth=150, anchor=tk.W)
        self.tree.column("current", width=95, minwidth=75, anchor=tk.E)
        self.tree.column("today", width=105, minwidth=80, anchor=tk.E)
        self.tree.column("yesterday", width=100, minwidth=80, anchor=tk.E)
        self.tree.column("week", width=105, minwidth=80, anchor=tk.E)

        self.tree.tag_configure("pos", foreground=C_GREEN)
        self.tree.tag_configure("neg", foreground=C_RED)
        self.tree.tag_configure("flat", foreground=C_TEXT)

        vbar = ttk.Scrollbar(tbl_wrap, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vbar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vbar.grid(row=0, column=1, sticky="ns")

        # Action footer
        foot = tk.Frame(self, bg=C_CARD, padx=14, pady=10)
        foot.pack(fill=tk.X)

        def _fbtn(txt: str, cmd: Callable[[], Any], bg: str, fg: str = "#ffffff", side: str = tk.LEFT) -> tk.Button:
            b = tk.Button(
                foot,
                text=txt,
                command=cmd,
                bg=bg,
                fg=fg,
                relief=tk.FLAT,
                padx=10,
                pady=5,
                cursor="hand2",
                font=("Segoe UI", 9, "bold"),
            )
            b.pack(side=side, padx=(0, 6) if side == tk.LEFT else (6, 0))
            return b

        _fbtn("↺ Đặt lại mốc acc chọn", self._reset_selected, C_AMBER)
        _fbtn("↺ Đặt lại mốc tất cả", self._reset_all, C_RED)
        _fbtn("🔄 Làm mới", self.refresh_table, C_BORDER, C_SEL)
        _fbtn("Đóng", self.destroy, C_INNER, C_TEXT, side=tk.RIGHT)

    def refresh_table(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._row_keys.clear()
        rows = self.tracker.get_summary_rows()

        sum_today = 0
        sum_yest = 0
        sum_week = 0
        has_yest = False
        has_week = False

        for r in rows:
            td = r.get("today_delta")
            yd = r.get("yesterday_delta")
            wd = r.get("last_7d_delta")
            if td is not None:
                sum_today += int(td)
            if yd is not None:
                sum_yest += int(yd)
                has_yest = True
            if wd is not None:
                sum_week += int(wd)
                has_week = True

            acct_lbl = r["label"]
            if r.get("profile_name") and r["profile_name"] not in acct_lbl:
                acct_lbl = f"{acct_lbl}  ({r['profile_name']})"

            cur_str = f"{int(r.get('current') or 0):,}"
            td_str = format_follower_delta(td) if td is not None else "—"
            yd_str = format_follower_delta(yd) if yd is not None else "—"
            wd_str = format_follower_delta(wd) if wd is not None else "—"

            tag = "flat"
            if td is not None and td > 0:
                tag = "pos"
            elif td is not None and td < 0:
                tag = "neg"

            iid = self.tree.insert("", tk.END, values=(acct_lbl, cur_str, td_str, yd_str, wd_str), tags=(tag,))
            self._row_keys[iid] = r["key"]

        self._sum_labels["today"].configure(
            text=format_follower_delta(sum_today) or "+0",
            fg=C_RED if sum_today < 0 else C_GREEN,
        )
        self._sum_labels["yesterday"].configure(
            text=format_follower_delta(sum_yest) if has_yest else "—",
        )
        self._sum_labels["week"].configure(
            text=format_follower_delta(sum_week) if has_week else "—",
        )

    def _reset_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Chưa chọn tài khoản", "Hãy bấm chọn 1 dòng tài khoản trong bảng để đặt lại mốc.", parent=self)
            return
        key = self._row_keys.get(sel[0])
        if not key:
            return
        if not messagebox.askyesno(
            "Đặt lại mốc Follow hôm nay?",
            f"Đặt lại mốc tăng hôm nay của '{key}' về +0 (tính lại từ số follow hiện tại cho ca live mới)?\n(Lịch sử các ngày trước vẫn được giữ nguyên.)",
            parent=self,
        ):
            return
        self.tracker.reset_today_baseline(key)
        self.refresh_table()
        if self.on_changed:
            self.on_changed()

    def _reset_all(self) -> None:
        if not messagebox.askyesno(
            "Đặt lại mốc TẤT CẢ tài khoản?",
            "Đặt lại mốc tăng hôm nay của TẤT CẢ tài khoản về +0 (tính lại từ số follow hiện tại cho ca live mới)?\n(Lịch sử các ngày trước vẫn được giữ nguyên.)",
            parent=self,
        ):
            return
        self.tracker.reset_today_baseline(None)
        self.refresh_table()
        if self.on_changed:
            self.on_changed()
