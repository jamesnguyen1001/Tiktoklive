"""Windows enumeration, grid tiling, floating overlay hiding, and Toast toggle for TikTok LIVE Studio.

Zero third-party dependencies (uses Win32 API via ctypes + winreg).
"""

from __future__ import annotations

import ctypes
import math
import os
from ctypes import wintypes
from dataclasses import dataclass

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore[assignment]


@dataclass
class WinInfo:
    hwnd: int
    pid: int
    exe: str
    title: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


def _exe_name(pid: int) -> str:
    if os.name != "nt" or pid <= 0:
        return ""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    except Exception:
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _is_studio_exe(exe_lower: str) -> bool:
    return "tiktok live studio" in exe_lower or "tiktok_live_studio" in exe_lower


def tiktok_windows(min_size: int = 200) -> list[WinInfo]:
    """List visible top-level TikTok LIVE Studio windows."""
    if os.name != "nt":
        return []
    user32 = ctypes.windll.user32
    found: list[WinInfo] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        if (rect.right - rect.left) < min_size or (rect.bottom - rect.top) < min_size:
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = _exe_name(pid.value)
        if not _is_studio_exe(exe):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        title_buf = ctypes.create_unicode_buffer(length + 1)
        if length > 0:
            user32.GetWindowTextW(hwnd, title_buf, length + 1)
        found.append(
            WinInfo(
                hwnd=int(hwnd),
                pid=int(pid.value),
                exe=exe,
                title=title_buf.value,
                left=int(rect.left),
                top=int(rect.top),
                right=int(rect.right),
                bottom=int(rect.bottom),
            )
        )
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    found.sort(key=lambda x: (x.pid, x.hwnd))
    return found


def tile_studio_windows() -> tuple[int, str]:
    """Arrange all visible TikTok LIVE Studio windows into a neat grid on the primary work area."""
    if os.name != "nt":
        return 0, "Chỉ hỗ trợ trên Windows."
    wins = tiktok_windows()
    if not wins:
        return 0, "Không tìm thấy cửa sổ TikTok LIVE Studio nào đang hiển thị."

    user32 = ctypes.windll.user32
    work = wintypes.RECT()
    SPI_GETWORKAREA = 0x0030
    if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(work), 0):
        wa_left, wa_top, wa_w, wa_h = work.left, work.top, work.right - work.left, work.bottom - work.top
    else:
        wa_left, wa_top = 0, 0
        wa_w = user32.GetSystemMetrics(0)
        wa_h = user32.GetSystemMetrics(1)

    n = len(wins)
    cols = math.ceil(math.sqrt(n))
    rows = math.ceil(n / cols)
    cell_w = max(320, wa_w // cols)
    cell_h = max(240, wa_h // rows)

    SW_RESTORE = 9
    SWP_NOZORDER = 0x0004
    SWP_SHOWWINDOW = 0x0040
    for idx, w in enumerate(wins):
        r, c = divmod(idx, cols)
        x = wa_left + c * cell_w
        y = wa_top + r * cell_h
        user32.ShowWindow(w.hwnd, SW_RESTORE)
        user32.SetWindowPos(w.hwnd, 0, x, y, cell_w, cell_h, SWP_NOZORDER | SWP_SHOWWINDOW)
    return n, f"Đã xếp {n} cửa sổ TikTok LIVE Studio theo lưới {cols}x{rows}."


def minimize_studio_windows(pids: set[int] | None = None) -> int:
    """Minimize visible TikTok LIVE Studio windows (all, or restricted to specific PIDs)."""
    if os.name != "nt":
        return 0
    wins = tiktok_windows()
    if not wins:
        return 0
    user32 = ctypes.windll.user32
    SW_MINIMIZE = 6
    target_pids = {int(x) for x in pids} if pids is not None else None
    count = 0
    for w in wins:
        if target_pids is not None and w.pid not in target_pids:
            continue
        try:
            user32.ShowWindow(w.hwnd, SW_MINIMIZE)
            count += 1
        except Exception:
            pass
    return count


_hidden_overlay_hwnds: set[int] = set()


def hide_floating_overlays() -> int:
    """Hide TikTok LIVE Studio always-on-top narrow floating overlay windows (e.g. liveChatFloat)."""
    if os.name != "nt":
        return 0
    user32 = ctypes.windll.user32
    GWL_EXSTYLE = -20
    WS_EX_TOPMOST = 0x00000008
    SW_HIDE = 0
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    count = 0

    def _cb(hwnd: int, _lparam: int) -> bool:
        nonlocal count
        if not user32.IsWindowVisible(hwnd):
            return True
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if not (ex_style & WS_EX_TOPMOST):
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w <= 0 or h <= 0 or w >= 560:
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not _is_studio_exe(_exe_name(pid.value)):
            return True
        # Never hide strike/violation/appeal notification popups (only hide floating chat/data overlays)
        t_len = user32.GetWindowTextLengthW(hwnd)
        if t_len > 0:
            t_buf = ctypes.create_unicode_buffer(t_len + 1)
            user32.GetWindowTextW(hwnd, t_buf, t_len + 1)
            tl = t_buf.value.lower()
            if any(k in tl for k in ("notice", "notification", "violation", "warning", "appeal", "restrict", "health", "alert")):
                return True
        user32.ShowWindow(hwnd, SW_HIDE)
        _hidden_overlay_hwnds.add(int(hwnd))
        count += 1
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return count


def restore_hidden_overlays() -> int:
    """Restore any overlay windows previously hidden by hide_floating_overlays()."""
    if os.name != "nt":
        return 0
    user32 = ctypes.windll.user32
    SW_SHOW = 5
    count = 0
    for hwnd in list(_hidden_overlay_hwnds):
        if user32.IsWindow(hwnd):
            user32.ShowWindow(hwnd, SW_SHOW)
            count += 1
        _hidden_overlay_hwnds.discard(hwnd)
    return count


def set_studio_windows_notifications(enabled: bool) -> bool:
    """Enable or disable Windows Toast Notifications for TikTok LIVE Studio via HKCU."""
    if os.name != "nt" or winreg is None:
        return False
    base_key = r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings"
    targets = ["com.tiktok.livestudio.desktop"]
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base_key) as root:
            sub_count, _, _ = winreg.QueryInfoKey(root)
            for i in range(sub_count):
                name = winreg.EnumKey(root, i)
                nl = name.lower()
                if "tiktok" in nl and "studio" in nl and name not in targets:
                    targets.append(name)
    except OSError:
        pass

    ok = False
    val = 1 if enabled else 0
    for name in targets:
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, f"{base_key}\\{name}") as k:
                winreg.SetValueEx(k, "Enabled", 0, winreg.REG_DWORD, val)
                ok = True
        except Exception:
            pass
    return ok
