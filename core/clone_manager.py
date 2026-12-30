"""Multi-Profile Clone Manager for TikTok LIVE Studio.

Zero third-party dependencies (Python 3 stdlib only).
Handles auto-resolving updated TikTok LIVE Studio versions, cloning per-profile EXEs,
single-pass process status snapshots, staggered launching, and clean shutdown/wipe.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from core.fleet_ops import aggregate_studio_processes
from core.manager_core import discover_tiktok_studio_paths
from core.paths import (
    app_data_dir,
    default_studio_data_dir,
    force_remove,
    profiles_root_dir,
    resolve_current_studio_exe,
)
from core.proxy_helper import (
    ensure_chromium_proxy_arg,
    parse_proxy,
    stop_all_proxy_forwarders,
    stop_proxy_forwarder,
)

BASE_DEBUG_PORT = 9333
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def _norm(p: str | Path) -> str:
    if not p:
        return ""
    return os.path.normcase(os.path.abspath(str(p)))


def _port_free(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", int(port)))
            return True
    except OSError:
        return False


def _is_studio_proc_name(name: str) -> bool:
    nl = (name or "").lower()
    return (
        "tiktok live studio" in nl
        or "tiktok_live_studio" in nl
        or "tiktoklivestudio" in nl
    )


def ensure_isolated_appdata_bridge(profile_dir: Path, user_data_dir: Path) -> Path | None:
    """Create <profile_dir>/appdata_bridge/TikTok LIVE Studio junction -> <user_data_dir>.

    Ensures any Node/JS helper reading process.env.APPDATA stays inside the clone's own user_data.
    Uses NTFS Directory Junction (mklink /J) on Windows — requires zero Admin privileges.
    """
    p_dir = Path(profile_dir)
    u_dir = Path(user_data_dir)
    u_dir.mkdir(parents=True, exist_ok=True)
    bridge_root = p_dir / "appdata_bridge"
    bridge_root.mkdir(parents=True, exist_ok=True)
    link_path = bridge_root / "TikTok LIVE Studio"

    want_real = _norm(os.path.realpath(str(u_dir)))
    if link_path.exists() or os.path.lexists(str(link_path)):
        try:
            cur_real = _norm(os.path.realpath(str(link_path)))
            if cur_real == want_real:
                return bridge_root
            # Stale junction/symlink pointing elsewhere: remove ONLY the link entry (never rmtree!)
            os.rmdir(str(link_path))
        except OSError:
            return None

    try:
        if os.name == "nt":
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(u_dir)],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=_CREATE_NO_WINDOW,
            )
            if res.returncode == 0 and link_path.exists():
                return bridge_root
            return None
        os.symlink(str(u_dir), str(link_path), target_is_directory=True)
        return bridge_root
    except OSError:
        return None


def remove_isolated_appdata_bridge(profile_dir: Path) -> None:
    """Safely unlink the junction entry before deleting/wiping a profile directory."""
    bridge_root = Path(profile_dir) / "appdata_bridge"
    link_path = bridge_root / "TikTok LIVE Studio"
    try:
        if os.path.lexists(str(link_path)):
            os.rmdir(str(link_path))
    except OSError:
        pass
    try:
        if bridge_root.exists():
            os.rmdir(str(bridge_root))
    except OSError:
        pass


def is_leaked_update_relaunch_process(name_lower: str, cmdline_lower: str) -> bool:
    """True ONLY for a TikTok LIVE Studio.exe spawned by TikTok's auto-updater
    (--update_relaunch / --update_launch) that dropped --user-data-dir."""
    nl = (name_lower or "").strip().lower()
    cl = (cmdline_lower or "").lower()
    if nl != "tiktok live studio.exe":
        return False
    has_relaunch_flag = ("--update_relaunch" in cl) or ("--update_launch" in cl)
    has_udir = "--user-data-dir" in cl
    return has_relaunch_flag and not has_udir


def kill_leaked_relaunch_processes() -> int:
    """Terminate only stray auto-update relaunch processes that dropped --user-data-dir."""
    return kill_processes(lambda name_l, cmd_l, _exe_l: is_leaked_update_relaunch_process(name_l, cmd_l))


def _list_studio_processes() -> list[dict[str, Any]]:
    """Single-pass query returning [{pid, name, cmdline, exe, working_set_bytes}] for all TikTok LIVE Studio processes."""
    if os.name != "nt":
        return []
    ps_cmd = (
        "Get-CimInstance Win32_Process -Filter \"Name LIKE 'TikTok LIVE Studio%'\" "
        "| Select-Object ProcessId,Name,CommandLine,ExecutablePath,WorkingSetSize | ConvertTo-Json -Compress"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=_CREATE_NO_WINDOW,
        )
        out = (res.stdout or "").strip()
        if not out:
            return []
        parsed = json.loads(out)
        if isinstance(parsed, dict):
            parsed = [parsed]
        items: list[dict[str, Any]] = []
        for row in parsed:
            if not isinstance(row, dict):
                continue
            pid = int(row.get("ProcessId") or 0)
            if pid <= 0:
                continue
            try:
                ws = max(0, int(row.get("WorkingSetSize") or 0))
            except (TypeError, ValueError):
                ws = 0
            items.append(
                {
                    "pid": pid,
                    "name": str(row.get("Name") or ""),
                    "cmdline": str(row.get("CommandLine") or ""),
                    "exe": str(row.get("ExecutablePath") or ""),
                    "working_set_bytes": ws,
                }
            )
        return items
    except Exception:
        return []


def kill_processes(match_fn: Callable[[str, str, str], bool], timeout: float = 3.0) -> int:
    """Terminate all Studio processes matching match_fn(name_lower, cmdline_norm, exe_norm)."""
    procs = _list_studio_processes()
    target_pids: list[int] = []
    for p in procs:
        name_l = p["name"].lower()
        cmd_l = p["cmdline"].lower()
        exe_l = p["exe"].lower()
        if match_fn(name_l, cmd_l, exe_l):
            target_pids.append(p["pid"])

    if not target_pids:
        return 0

    if os.name == "nt":
        cmd = ["taskkill", "/F", "/T"]
        for pid in target_pids:
            cmd.extend(["/PID", str(pid)])
        try:
            r = subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=max(3.0, timeout),
                creationflags=_CREATE_NO_WINDOW,
            )
            if r.returncode != 0:
                # Elevate fallback if target Studio processes are elevated
                args = "/F /T " + " ".join(f"/PID {pid}" for pid in target_pids)
                ctypes.windll.shell32.ShellExecuteW(None, "runas", "taskkill", args, None, 0)
        except Exception:
            pass
    return len(target_pids)


@dataclass
class StudioProfile:
    id: int
    name: str
    proxy: str = ""
    port: int = 0
    auto_restart_enabled: bool = True
    notes: str = ""
    _base_profiles_dir: Path | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.name:
            self.name = f"TikTok LIVE Studio {self.id}"
        if not self.port or self.port <= 0:
            self.port = BASE_DEBUG_PORT + self.id

    @property
    def profile_dir(self) -> Path:
        root = self._base_profiles_dir if self._base_profiles_dir is not None else profiles_root_dir()
        d = root / f"TikTok_Profile_{self.id}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def user_data_dir(self) -> Path:
        d = self.profile_dir / "user_data"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def ipc_dir(self) -> Path:
        d = self.user_data_dir / "auto_restart"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def logs_dir(self) -> Path:
        return self.user_data_dir / "logs"

    @property
    def cloned_exe_name(self) -> str:
        return f"TikTok LIVE Studio TikTok_Profile_{self.id}.exe"

    @property
    def proxy_short(self) -> str:
        parsed = parse_proxy(self.proxy)
        return parsed.display_short if parsed else "Không dùng"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "proxy": self.proxy,
            "port": self.port,
            "auto_restart_enabled": self.auto_restart_enabled,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], base_profiles_dir: Path | None = None) -> "StudioProfile":
        pid = int(data.get("id", 1))
        return cls(
            id=pid,
            name=str(data.get("name") or f"TikTok LIVE Studio {pid}"),
            proxy=str(data.get("proxy") or ""),
            port=int(data.get("port") or (BASE_DEBUG_PORT + pid)),
            auto_restart_enabled=bool(data.get("auto_restart_enabled", True)),
            notes=str(data.get("notes") or ""),
            _base_profiles_dir=base_profiles_dir,
        )


class CloneManager:
    """Manages multiple isolated TikTok LIVE Studio profiles and their running processes."""

    def __init__(
        self,
        config_file: Path | None = None,
        profiles_dir: Path | None = None,
        exe_path: str | Path | None = None,
        install_dir: str | Path | None = None,
        auto_discover: bool = True,
    ) -> None:
        self.config_file = Path(config_file) if config_file else (app_data_dir() / "profiles_config.json")
        self.profiles_dir = Path(profiles_dir) if profiles_dir else profiles_root_dir()
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self.exe_path = str(exe_path) if exe_path else ""
        self.install_dir = str(install_dir) if install_dir else ""
        self.profiles: list[StudioProfile] = []
        self._processes: dict[int, subprocess.Popen[Any]] = {}

        self.load()
        if auto_discover:
            self.refresh_studio_exe()

    def load(self) -> None:
        if self.config_file.exists():
            try:
                data = json.loads(self.config_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    if not self.exe_path:
                        self.exe_path = str(data.get("exe_path") or "")
                    if not self.install_dir:
                        self.install_dir = str(data.get("install_dir") or "")
                    raw_profiles = data.get("profiles") or []
                    self.profiles = [
                        StudioProfile.from_dict(p, base_profiles_dir=self.profiles_dir)
                        for p in raw_profiles
                        if isinstance(p, dict)
                    ]
            except (OSError, json.JSONDecodeError):
                pass
        if not self.profiles:
            self.profiles = [
                StudioProfile(
                    id=1,
                    name="TikTok LIVE Studio 1",
                    _base_profiles_dir=self.profiles_dir,
                )
            ]
            self.save()

    def save(self) -> None:
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "exe_path": self.exe_path,
            "install_dir": self.install_dir,
            "profiles": [p.to_dict() for p in self.profiles],
        }
        tmp = self.config_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.config_file)

    def set_studio_paths(self, install_dir: str | Path | None, exe_path: str | Path | None) -> None:
        if install_dir is not None:
            self.install_dir = str(install_dir)
        if exe_path is not None:
            self.exe_path = str(exe_path)
        self.save()

    def refresh_studio_exe(self) -> Path | None:
        """Auto-resolve latest TikTok LIVE Studio.exe (handles version updates cleanly)."""
        exe, _ver = resolve_current_studio_exe(self.install_dir, self.exe_path)
        if exe is None:
            info = discover_tiktok_studio_paths()
            if info.get("install_dir"):
                self.install_dir = str(info["install_dir"])
            exe, _ver = resolve_current_studio_exe(self.install_dir, info.get("exe_path"))
        if exe is not None:
            changed = str(exe) != self.exe_path
            self.exe_path = str(exe)
            if changed:
                self.save()
            return exe
        return None

    def get_profile(self, p_id: int) -> StudioProfile | None:
        for p in self.profiles:
            if p.id == p_id:
                return p
        return None

    def add_profile(self, name: str = "", proxy: str = "", notes: str = "") -> StudioProfile:
        next_id = max((p.id for p in self.profiles), default=0) + 1
        used_ports = {p.port for p in self.profiles}
        port = BASE_DEBUG_PORT + next_id
        while port in used_ports:
            port += 1
        prof = StudioProfile(
            id=next_id,
            name=(name or "").strip() or f"TikTok LIVE Studio {next_id}",
            proxy=(proxy or "").strip(),
            port=port,
            notes=(notes or "").strip(),
            _base_profiles_dir=self.profiles_dir,
        )
        self.profiles.append(prof)
        self.save()
        return prof

    def update_profile(
        self,
        p_id: int,
        name: str | None = None,
        proxy: str | None = None,
        notes: str | None = None,
        auto_restart_enabled: bool | None = None,
    ) -> StudioProfile | None:
        prof = self.get_profile(p_id)
        if not prof:
            return None
        if name is not None and name.strip():
            prof.name = name.strip()
        if proxy is not None:
            prof.proxy = proxy.strip()
        if notes is not None:
            prof.notes = notes.strip()
        if auto_restart_enabled is not None:
            prof.auto_restart_enabled = bool(auto_restart_enabled)
        self.save()
        return prof

    def _prepare_launch_exe(self, prof: StudioProfile) -> tuple[Path | None, bool]:
        """Create per-profile cloned exe next to TikTok LIVE Studio.exe.

        Returns (exe_path, needs_admin). NEVER falls back to original TikTok LIVE Studio.exe
        on any error, preventing Electron single-instance collision and Studio Gốc session leaks.
        """
        orig = Path(self.exe_path)
        cloned = orig.parent / prof.cloned_exe_name
        try:
            orig_st = orig.stat()
            needs_copy = not cloned.exists()
            if not needs_copy:
                cl_st = cloned.stat()
                needs_copy = (cl_st.st_size != orig_st.st_size) or (cl_st.st_mtime_ns != orig_st.st_mtime_ns)
            if needs_copy:
                shutil.copy2(orig, cloned)
            return cloned, False
        except PermissionError:
            return None, True
        except OSError as exc:
            if getattr(exc, "winerror", None) == 5 or "denied" in str(exc).lower():
                return None, True
            return None, False

    def _ensure_free_port(self, prof: StudioProfile) -> int:
        if _port_free(prof.port):
            return prof.port
        used = {p.port for p in self.profiles if p.id != prof.id}
        cand = max(BASE_DEBUG_PORT + 1, prof.port + 1)
        while cand in used or not _port_free(cand):
            cand += 1
        prof.port = cand
        self.save()
        return cand

    def get_running_status_details(self) -> tuple[bool, set[int], dict[int, float], dict[int, set[int]]]:
        """Single fast pass over OS processes returning (original_running, running_ids, ram_mb_map, pid_map)."""
        tracked_running: set[int] = set()
        for pid_key, proc in list(self._processes.items()):
            if proc.poll() is None:
                tracked_running.add(pid_key)
            else:
                self._processes.pop(pid_key, None)

        orig_running, running_ids, ram_map, pid_map = aggregate_studio_processes(
            _list_studio_processes(),
            self.profiles,
        )
        running_ids.update(tracked_running)
        for pid_key in tracked_running:
            proc = self._processes.get(pid_key)
            if proc is not None and getattr(proc, "pid", None):
                pid_map.setdefault(pid_key, set()).add(int(proc.pid))
        return orig_running, running_ids, ram_map, pid_map

    def get_running_status_snapshot(self) -> tuple[bool, set[int]]:
        """Single fast pass over OS processes returning (original_running, running_profile_ids)."""
        orig_running, running_ids, _, _ = self.get_running_status_details()
        return orig_running, running_ids

    def launch_profile(self, p_id: int) -> tuple[bool, str]:
        prof = self.get_profile(p_id)
        if not prof:
            return False, f"Không tìm thấy Profile #{p_id}."

        exe = self.refresh_studio_exe()
        if exe is None or not exe.exists():
            return False, "Chưa tìm thấy TikTok LIVE Studio.exe. Hãy chọn đúng thư mục cài đặt."

        _, running_ids = self.get_running_status_snapshot()
        if p_id in running_ids:
            return False, f"Profile '{prof.name}' đang chạy."

        launch_exe, needs_admin = self._prepare_launch_exe(prof)
        if needs_admin:
            return (
                False,
                f"Cần quyền Administrator để tạo bản sao Profile '{prof.name}' trong Program Files. "
                "Hãy bấm nút '🛡 Chạy Admin' trên góc phải rồi thử lại.",
            )
        if launch_exe is None:
            return (
                False,
                f"Không thể cập nhật bản sao file chạy của '{prof.name}' (file có thể đang bị khóa bởi tiến trình cũ). "
                "Hãy bấm 'Đóng App' rồi mở lại.",
            )

        port = self._ensure_free_port(prof)
        args = [
            str(launch_exe),
            f"--user-data-dir={prof.user_data_dir}",
            f"--remote-debugging-port={port}",
            f"--tt-profile-name={prof.name}",
        ]
        proxy_arg = ensure_chromium_proxy_arg(prof.id, prof.proxy)
        if proxy_arg:
            args.append(f"--proxy-server={proxy_arg}")

        env = os.environ.copy()
        env["TT_AUTO_RESTART_IPC_DIR"] = str(prof.ipc_dir)
        env["TT_AUTO_RESTART_USER_DATA_DIR"] = str(prof.user_data_dir)
        env["TT_AUTO_RESTART_PROFILE_NAME"] = prof.name
        env["TT_AUTO_RESTART_PROFILE_ID"] = str(prof.id)
        bridge = ensure_isolated_appdata_bridge(prof.profile_dir, prof.user_data_dir)
        if bridge is not None:
            env["APPDATA"] = str(bridge)

        try:
            proc = subprocess.Popen(
                args,
                cwd=str(launch_exe.parent),
                env=env,
                creationflags=_CREATE_NEW_PROCESS_GROUP,
            )
            self._processes[prof.id] = proc
            return True, f"Đã mở '{prof.name}' (port {port})."
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) == 740:
                cmd_args = subprocess.list2cmdline(args[1:])
                rc = ctypes.windll.shell32.ShellExecuteW(
                    None, "runas", str(launch_exe), cmd_args, str(launch_exe.parent), 1
                )
                if int(rc) > 32:
                    return True, f"Đã mở '{prof.name}' với quyền Admin (UAC, port {port})."
                return False, f"Người dùng đã hủy hộp thoại UAC khi mở '{prof.name}'."
            return False, f"Không mở được '{prof.name}': {exc}"

    def launch_profiles_staggered(
        self,
        p_ids: list[int],
        delay_sec: float = 3.5,
        on_progress: Callable[[int, bool, str], None] | None = None,
    ) -> list[tuple[int, bool, str]]:
        """Launch multiple profiles sequentially with a stagger delay to avoid CPU/disk spikes."""
        results: list[tuple[int, bool, str]] = []
        for idx, pid in enumerate(p_ids):
            ok, msg = self.launch_profile(pid)
            results.append((pid, ok, msg))
            if on_progress:
                on_progress(pid, ok, msg)
            if ok and idx < len(p_ids) - 1 and delay_sec > 0:
                time.sleep(delay_sec)
        return results

    def stop_profile(self, p_id: int) -> tuple[bool, str]:
        prof = self.get_profile(p_id)
        if not prof:
            return False, f"Không tìm thấy Profile #{p_id}."

        cloned_l = prof.cloned_exe_name.lower()
        udir_l = _norm(prof.user_data_dir).lower()
        proc = self._processes.pop(p_id, None)
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

        killed = kill_processes(
            lambda name_l, cmd_l, _exe_l: _is_studio_proc_name(name_l)
            and (name_l == cloned_l or (bool(udir_l) and udir_l in cmd_l))
        )
        stop_proxy_forwarder(p_id)
        return True, f"Đã đóng '{prof.name}' ({killed} tiến trình)."

    def stop_all(self) -> int:
        for proc in list(self._processes.values()):
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
        self._processes.clear()
        stop_all_proxy_forwarders()
        return kill_processes(lambda name_l, _cmd_l, _exe_l: _is_studio_proc_name(name_l))

    def wipe_profile_data(self, p_id: int) -> tuple[bool, str]:
        prof = self.get_profile(p_id)
        if not prof:
            return False, f"Không tìm thấy Profile #{p_id}."
        self.stop_profile(p_id)
        time.sleep(0.5)
        remove_isolated_appdata_bridge(prof.profile_dir)
        ok = force_remove(prof.user_data_dir)
        prof.user_data_dir.mkdir(parents=True, exist_ok=True)
        if ok:
            return True, f"Đã xóa sạch dữ liệu đăng nhập của '{prof.name}'."
        return False, f"Không thể xóa hết dữ liệu của '{prof.name}' (có thể file đang bị khóa)."

    def delete_profile(self, p_id: int, remove_data: bool = True) -> tuple[bool, str]:
        prof = self.get_profile(p_id)
        if not prof:
            return False, f"Không tìm thấy Profile #{p_id}."
        self.stop_profile(p_id)
        if self.exe_path:
            cloned = Path(self.exe_path).parent / prof.cloned_exe_name
            try:
                if cloned.exists():
                    cloned.unlink()
            except OSError:
                pass
        if remove_data:
            remove_isolated_appdata_bridge(prof.profile_dir)
            force_remove(prof.profile_dir)
        self.profiles = [p for p in self.profiles if p.id != p_id]
        self.save()
        return True, f"Đã xóa Profile '{prof.name}'."

    def launch_original_studio(self) -> tuple[bool, str]:
        exe = self.refresh_studio_exe()
        if exe is None or not exe.exists():
            return False, "Chưa tìm thấy TikTok LIVE Studio.exe."
        try:
            os.startfile(str(exe))  # type: ignore[attr-defined]
            return True, "Đã mở TikTok LIVE Studio Gốc."
        except Exception as exc:
            return False, f"Không mở được Studio Gốc: {exc}"

    def stop_original_studio(self) -> tuple[bool, str]:
        killed = kill_processes(
            lambda name_l, cmd_l, _exe_l: _is_studio_proc_name(name_l)
            and "tiktok_profile_" not in name_l
            and "tiktok_profile_" not in cmd_l
        )
        return True, f"Đã đóng TikTok LIVE Studio Gốc ({killed} tiến trình)."

    def wipe_default_studio_data(self) -> tuple[bool, str]:
        data_dir = default_studio_data_dir()
        if not data_dir.exists():
            return True, "Studio gốc chưa có dữ liệu — không cần xóa."
        self.stop_original_studio()
        time.sleep(0.5)
        if force_remove(data_dir):
            return True, f"Đã xóa sạch dữ liệu Studio gốc ({data_dir})."
        return False, "Chưa xóa được toàn bộ dữ liệu Studio gốc — hãy đóng hẳn Studio rồi thử lại."
