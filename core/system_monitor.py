"""Zero-dependency, zero-subprocess Windows CPU & RAM health monitor using ctypes."""

from __future__ import annotations

import ctypes
import os
from typing import Any


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def _filetime_to_int(ft: _FILETIME) -> int:
    return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)


def format_system_health_badge(
    cpu_pct: float,
    ram_used_gb: float,
    ram_total_gb: float,
    ram_pct: float,
) -> tuple[str, str]:
    """Format CPU & RAM metrics into a compact (label_text, color_hex) tuple."""
    cpu_i = max(0, min(100, int(round(float(cpu_pct)))))
    ram_i = max(0, min(100, int(round(float(ram_pct)))))
    used = max(0.0, float(ram_used_gb))
    total = max(0.0, float(ram_total_gb))

    if cpu_i >= 90 or ram_i >= 90:
        return (
            f"🔥 QUÁ TẢI: CPU {cpu_i}% • RAM {used:.1f}/{total:.1f} GB ({ram_i}%)",
            "#ff3b5c",
        )
    if cpu_i >= 75 or ram_i >= 80:
        return (
            f"⚠️ CPU {cpu_i}% • RAM {used:.1f}/{total:.1f} GB ({ram_i}%)",
            "#ffb800",
        )
    return (
        f"💻 CPU {cpu_i}% • RAM {used:.1f}/{total:.1f} GB ({ram_i}%)",
        "#00e676",
    )


class SystemHealthMonitor:
    """Samples system-wide CPU % and physical RAM usage directly via Win32 Kernel32."""

    def __init__(self) -> None:
        self._prev_idle: int | None = None
        self._prev_kernel: int | None = None
        self._prev_user: int | None = None
        self._last_cpu_pct: float = 0.0

    def _read_cpu_pct(self) -> float:
        if os.name != "nt":
            return 0.0
        try:
            idle_ft = _FILETIME()
            kernel_ft = _FILETIME()
            user_ft = _FILETIME()
            ok = ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle_ft),
                ctypes.byref(kernel_ft),
                ctypes.byref(user_ft),
            )
            if not ok:
                return self._last_cpu_pct
            idle = _filetime_to_int(idle_ft)
            kernel = _filetime_to_int(kernel_ft)
            user = _filetime_to_int(user_ft)
            if self._prev_idle is None or self._prev_kernel is None or self._prev_user is None:
                self._prev_idle = idle
                self._prev_kernel = kernel
                self._prev_user = user
                return self._last_cpu_pct

            d_idle = idle - self._prev_idle
            d_kernel = kernel - self._prev_kernel
            d_user = user - self._prev_user
            self._prev_idle = idle
            self._prev_kernel = kernel
            self._prev_user = user

            total = d_kernel + d_user
            if total <= 0:
                return self._last_cpu_pct
            busy = max(0, total - d_idle)
            self._last_cpu_pct = max(0.0, min(100.0, (busy * 100.0) / total))
            return self._last_cpu_pct
        except Exception:
            return self._last_cpu_pct

    def _read_ram(self) -> tuple[float, float, float]:
        if os.name != "nt":
            return 0.0, 0.0, 0.0
        try:
            mem = _MEMORYSTATUSEX()
            mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                return 0.0, 0.0, 0.0
            total_gb = mem.ullTotalPhys / (1024.0 ** 3)
            used_gb = max(0.0, (mem.ullTotalPhys - mem.ullAvailPhys) / (1024.0 ** 3))
            pct = float(mem.dwMemoryLoad) if mem.dwMemoryLoad else ((used_gb / total_gb * 100.0) if total_gb > 0 else 0.0)
            return used_gb, total_gb, max(0.0, min(100.0, pct))
        except Exception:
            return 0.0, 0.0, 0.0

    def sample(self) -> dict[str, Any]:
        cpu_pct = self._read_cpu_pct()
        ram_used, ram_total, ram_pct = self._read_ram()
        text, color = format_system_health_badge(cpu_pct, ram_used, ram_total, ram_pct)
        return {
            "cpu_pct": round(cpu_pct, 1),
            "ram_used_gb": round(ram_used, 2),
            "ram_total_gb": round(ram_total, 2),
            "ram_pct": round(ram_pct, 1),
            "text": text,
            "color": color,
        }
