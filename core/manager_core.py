import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import winreg
except ImportError:
    winreg = None

HOOK_MARKER_START = "/* === TIKTOK_AUTO_RESTART_HOOK_START === */"
HOOK_MARKER_END = "/* === TIKTOK_AUTO_RESTART_HOOK_END === */"
HOOK_SIBLING_FILES = ("hook_core.js", "main_world.js")


def default_config() -> dict[str, Any]:
    return {
        "enabled": True,
        "cooldown_min_sec": 30,
        "cooldown_max_sec": 40,
        "use_jitter": False,
        "filter_mode": "strict_restriction",  # "strict_restriction" | "all_warnings"
        "max_restarts_per_hour": 5,
        "min_live_duration_sec": 60,
        "auto_rehook": True,
        "hide_floating_overlay": True,
        "disable_allow_gifts_before_live": True,
        "enable_auto_post_before_live": True,
        "auto_disable_preview_on_live": False,
        "optimize_media_hw_decode": True,
        "batch_start_stagger_sec": 15,
        "auto_minimize_on_live": False,
        "ram_watchdog_enabled": False,
        "ram_watchdog_limit_mb": 2500,
        "telegram_bot_token": "",
        "telegram_chat_id": "",
        "machine_name": os.environ.get("COMPUTERNAME", "PC-LIVE"),
        "custom_install_dir": "",
        "video_rotation_enabled": False,
        "video_library_dir": "",
        "video_source_name": "",
        "video_periodic_switch_enabled": False,
        "video_periodic_interval_min": 40,
        "video_switch_on_end_enabled": True,
        "hidden_image_enabled": False,
        "hidden_image_library_dir": "",
        "hidden_image_source_name": "",
        "image_flash_on_viewers_enabled": False,
        "image_flash_viewer_threshold": 50,
        "image_flash_duration_sec": 5,
        "image_flash_cooldown_min": 10,
        "auto_chat_enabled": False,
        "auto_chat_greeting_enabled": True,
        "auto_chat_greetings": ["Hi", "Hello"],
        "auto_chat_interval_min_sec": 120,
        "auto_chat_interval_max_sec": 360,
        "auto_chat_messages": [],
        "auto_chat_human_typing": True,
        "dom_grace_sec": 20,
        "scheduled_restart_enabled": False,
        "scheduled_restart_min_min": 30,
        "scheduled_restart_max_min": 40,
        "follower_goal_enabled": False,
        "follower_goal_target": 1000,
        "marquee_enabled": True,
        "marquee_port": 18765,
        "marquee_filter_mode": "block_toxic",  # "block_toxic" | "strict_positive"
        "marquee_template": "✨ Welcome {user} for commenting!",
        "marquee_idle_text": "✨ Welcome to the LIVE! Drop a comment to see your name here ✨",
        "marquee_font_size": 26,
        "marquee_speed_px": 65,
        "marquee_interleave_positive": True,
        "title_rotation_enabled": False,
        "live_title_pool": [],
    }


def get_appdata_dir(custom_appdata: str | Path | None = None) -> Path:
    if custom_appdata:
        return Path(custom_appdata)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "TikTok LIVE Studio"
    return Path.home() / "AppData" / "Roaming" / "TikTok LIVE Studio"


def get_ipc_dir(appdata_dir: Path | None = None) -> Path:
    base = appdata_dir or get_appdata_dir()
    ipc = base / "auto_restart"
    ipc.mkdir(parents=True, exist_ok=True)
    return ipc


def atomic_write_json(path: Path, data: dict[str, Any], retries: int = 5) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    last_err = None
    for attempt in range(retries):
        try:
            tmp_path.write_text(payload, encoding="utf-8")
            os.replace(tmp_path, path)
            return
        except OSError as e:
            last_err = e
            time.sleep(0.03 * (attempt + 1))
    try:
        if tmp_path.exists():
            tmp_path.unlink()
    except OSError:
        pass
    if last_err:
        raise last_err


def safe_read_json(path: Path, default: dict[str, Any] | None = None, retries: int = 5) -> dict[str, Any]:
    path = Path(path)
    fallback = dict(default) if default is not None else {}
    if not path.exists():
        return fallback
    for attempt in range(retries):
        try:
            text = path.read_text(encoding="utf-8")
            if not text.strip():
                time.sleep(0.02)
                continue
            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else fallback
        except (OSError, json.JSONDecodeError):
            time.sleep(0.025 * (attempt + 1))
    return fallback


def append_event_log(
    ipc_dir: Path,
    event_type: str,
    message: str,
    extra: dict[str, Any] | None = None,
    max_lines: int = 400,
) -> dict[str, Any]:
    ipc_dir = Path(ipc_dir)
    ipc_dir.mkdir(parents=True, exist_ok=True)
    events_path = ipc_dir / "events.jsonl"
    record = {
        "ts": int(time.time() * 1000),
        "time_str": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "type": event_type,
        "message": message,
        "extra": extra or {},
    }
    line = json.dumps(record, ensure_ascii=False) + "\n"
    for attempt in range(5):
        try:
            with open(events_path, "a", encoding="utf-8") as f:
                f.write(line)
            break
        except OSError:
            time.sleep(0.02 * (attempt + 1))

    try:
        if events_path.exists() and events_path.stat().st_size > 256 * 1024:
            lines = events_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            if len(lines) > max_lines:
                events_path.write_text("\n".join(lines[-max_lines:]) + "\n", encoding="utf-8")
    except OSError:
        pass
    return record


def read_recent_events(ipc_dir: Path, limit: int = 100) -> list[dict[str, Any]]:
    events_path = Path(ipc_dir) / "events.jsonl"
    if not events_path.exists():
        return []
    try:
        lines = events_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    results = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            results.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return results


def compute_events_signature(events: list[dict[str, Any]]) -> tuple[int, Any, Any, Any]:
    if not events:
        return (0, 0, "", "")
    last = events[-1]
    return (
        len(events),
        last.get("ts", 0),
        last.get("type", ""),
        last.get("message", ""),
    )


def _query_registry_install_dirs() -> list[Path]:
    found: list[Path] = []
    if not winreg:
        return found
    reg_roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Wow6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, subkey_path in reg_roots:
        try:
            with winreg.OpenKey(hive, subkey_path) as key:
                num_subkeys = winreg.QueryInfoKey(key)[0]
                for i in range(num_subkeys):
                    try:
                        sub_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, sub_name) as subkey:
                            disp_name, _ = winreg.QueryValueEx(subkey, "DisplayName")
                            if disp_name and "tiktok live studio" in str(disp_name).lower():
                                for val_name in ("InstallLocation", "DisplayIcon", "UninstallString"):
                                    try:
                                        val, _ = winreg.QueryValueEx(subkey, val_name)
                                        if not val:
                                            continue
                                        cleaned = str(val).strip('"').split(".exe")[0]
                                        if val_name != "InstallLocation":
                                            p = Path(cleaned).parent
                                        else:
                                            p = Path(str(val).strip('"'))
                                        if p.exists() and p not in found:
                                            found.append(p)
                                    except OSError:
                                        continue
                    except OSError:
                        continue
        except OSError:
            continue
    return found


def _scan_preload_files_in_root(root: Path) -> tuple[list[Path], str | None, Path | None]:
    root = Path(root)
    preloads: list[Path] = []
    cur_ver: str | None = None
    exe_path: Path | None = None

    if not root.exists():
        return preloads, cur_ver, exe_path

    # Check if root itself is a version folder or resources/app folder
    direct_preload = root / "resources" / "app" / "electron" / "preload" / "servicePreload.js"
    if direct_preload.exists():
        preloads.append(direct_preload)
        cur_ver = root.name
        cand_exe = root / "TikTok LIVE Studio.exe"
        if cand_exe.exists():
            exe_path = cand_exe

    launcher_cfg = root / "launcher_config.json"
    if launcher_cfg.exists():
        cfg_data = safe_read_json(launcher_cfg)
        if cfg_data.get("cur_path"):
            cur_ver = str(cfg_data["cur_path"])

    launcher_exe = root / "TikTok LIVE Studio Launcher.exe"
    if launcher_exe.exists():
        exe_path = launcher_exe

    try:
        for child in sorted(root.iterdir(), reverse=True):
            if not child.is_dir():
                continue
            cand = child / "resources" / "app" / "electron" / "preload" / "servicePreload.js"
            if cand.exists() and cand not in preloads:
                preloads.append(cand)
                if not cur_ver:
                    cur_ver = child.name
                if not exe_path:
                    v_exe = child / "TikTok LIVE Studio.exe"
                    if v_exe.exists():
                        exe_path = v_exe
    except OSError:
        pass

    return preloads, cur_ver, exe_path


def discover_tiktok_studio_paths(
    extra_search_roots: list[Path] | None = None,
    custom_appdata: Path | None = None,
) -> dict[str, Any]:
    appdata_dir = get_appdata_dir(custom_appdata)
    candidates: list[Path] = []

    if extra_search_roots:
        for r in extra_search_roots:
            if r and Path(r) not in candidates:
                candidates.append(Path(r))

    for reg_dir in _query_registry_install_dirs():
        if reg_dir not in candidates:
            candidates.append(reg_dir)

    env_roots = [
        os.environ.get("PROGRAMFILES"),
        os.environ.get("PROGRAMFILES(X86)"),
        os.environ.get("LOCALAPPDATA"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
    ]
    for env_r in env_roots:
        if env_r:
            p = Path(env_r) / "TikTok LIVE Studio"
            if p not in candidates:
                candidates.append(p)

    for drive in ("C:", "D:", "E:", "F:"):
        for sub in ("Program Files\\TikTok LIVE Studio", "TikTok LIVE Studio", "Program Files (x86)\\TikTok LIVE Studio"):
            p = Path(f"{drive}\\{sub}")
            if p not in candidates:
                candidates.append(p)

    all_preloads: list[Path] = []
    chosen_install_dir: Path | None = None
    chosen_version: str | None = None
    chosen_exe: Path | None = None

    for cand in candidates:
        preloads, ver, exe = _scan_preload_files_in_root(cand)
        if preloads:
            if chosen_install_dir is None:
                chosen_install_dir = cand
                chosen_version = ver
                chosen_exe = exe
            for pr in preloads:
                if pr not in all_preloads:
                    all_preloads.append(pr)
            if extra_search_roots and cand in [Path(x) for x in extra_search_roots]:
                break

    return {
        "install_dir": chosen_install_dir,
        "current_version": chosen_version,
        "preload_files": all_preloads,
        "exe_path": chosen_exe,
        "appdata_dir": appdata_dir,
    }


def check_hook_status(preload_path: Path) -> bool:
    preload_path = Path(preload_path)
    if not preload_path.exists():
        return False
    try:
        content = preload_path.read_text(encoding="utf-8", errors="ignore")
        return HOOK_MARKER_START in content and HOOK_MARKER_END in content
    except OSError:
        return False


def strip_existing_hook(content: str) -> str:
    pattern = re.compile(
        re.escape(HOOK_MARKER_START) + r".*?" + re.escape(HOOK_MARKER_END),
        re.DOTALL,
    )
    cleaned = pattern.sub("", content)
    return cleaned.rstrip()


def install_hook_to_preload(
    preload_path: Path,
    hook_js_path: Path,
    ipc_dir: Path | None = None,
) -> dict[str, Any]:
    preload_path = Path(preload_path)
    hook_js_path = Path(hook_js_path)
    if not preload_path.exists():
        return {"success": False, "error": f"Không tìm thấy file preload: {preload_path}", "needs_admin": False}
    if not hook_js_path.exists():
        return {"success": False, "error": f"Không tìm thấy file hook: {hook_js_path}", "needs_admin": False}

    try:
        raw_content = preload_path.read_text(encoding="utf-8")
        clean_original = strip_existing_hook(raw_content)

        bak_path = preload_path.with_name(preload_path.name + ".bak")
        if not bak_path.exists():
            bak_path.write_text(clean_original, encoding="utf-8")

        # Copy auto_restart_hook.js and any sibling hook modules next to servicePreload.js (__dirname)
        target_local_hook = preload_path.parent / "auto_restart_hook.js"
        hook_code = hook_js_path.read_text(encoding="utf-8")
        target_local_hook.write_text(hook_code, encoding="utf-8")
        for sib_name in HOOK_SIBLING_FILES:
            sib_src = hook_js_path.parent / sib_name
            if sib_src.exists() and sib_src.is_file():
                (preload_path.parent / sib_name).write_text(sib_src.read_text(encoding="utf-8"), encoding="utf-8")

        bootstrap_snippet = (
            f"\n{HOOK_MARKER_START}\n"
            f"try{{require(require('path').join(__dirname,'auto_restart_hook.js'));}}"
            f"catch(_e){{console.error('[TikTokAutoRestart] Preload error:',_e);}}\n"
            f"{HOOK_MARKER_END}\n"
        )
        new_content = clean_original + bootstrap_snippet
        preload_path.write_text(new_content, encoding="utf-8")
        return {"success": True, "preload_path": str(preload_path), "needs_admin": False}
    except PermissionError as e:
        return {"success": False, "error": f"Thiếu quyền Administrator (UAC) để ghi vào {preload_path}: {e}", "needs_admin": True}
    except OSError as e:
        needs_admin = getattr(e, "winerror", None) == 5 or "permission" in str(e).lower() or "access is denied" in str(e).lower()
        return {"success": False, "error": str(e), "needs_admin": needs_admin}


def uninstall_hook_from_preload(preload_path: Path) -> dict[str, Any]:
    preload_path = Path(preload_path)
    if not preload_path.exists():
        return {"success": False, "error": f"Không tìm thấy file preload: {preload_path}", "needs_admin": False}

    bak_path = preload_path.with_name(preload_path.name + ".bak")
    local_hook = preload_path.parent / "auto_restart_hook.js"
    try:
        if bak_path.exists():
            original = strip_existing_hook(bak_path.read_text(encoding="utf-8"))
            preload_path.write_text(original, encoding="utf-8")
        else:
            current = preload_path.read_text(encoding="utf-8")
            preload_path.write_text(strip_existing_hook(current), encoding="utf-8")

        for fname in ("auto_restart_hook.js", *HOOK_SIBLING_FILES):
            f_path = preload_path.parent / fname
            if f_path.exists():
                try:
                    f_path.unlink()
                except OSError:
                    pass
        return {"success": True, "preload_path": str(preload_path), "needs_admin": False}
    except PermissionError as e:
        return {"success": False, "error": f"Thiếu quyền Administrator (UAC): {e}", "needs_admin": True}
    except OSError as e:
        needs_admin = getattr(e, "winerror", None) == 5 or "permission" in str(e).lower()
        return {"success": False, "error": str(e), "needs_admin": needs_admin}


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def run_elevated_hook_action(
    script_path: Path,
    action: str,
    preload_paths: list[Path] | None = None,
    exe_path: Path | None = None,
) -> bool:
    """Requests Windows UAC elevation to install/uninstall hook or restart TikTok LIVE Studio."""
    joined = "|".join(str(p) for p in (preload_paths or []))
    params = f'"{script_path}" --elevated-action {action}'
    if joined:
        params += f' --preloads "{joined}"'
    if exe_path:
        params += f' --exe-path "{exe_path}"'
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
        return int(ret) > 32
    except Exception:
        return False


def is_tiktok_studio_running() -> bool:
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq TikTok LIVE Studio.exe", "/NH"],
            text=True,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "TikTok LIVE Studio.exe" in out
    except Exception:
        return False


def restart_tiktok_studio(exe_path: Path | None, dry_run: bool = False) -> dict[str, Any]:
    if dry_run:
        return {
            "success": bool(exe_path and Path(exe_path).exists()),
            "needs_admin": False,
            "exe_path": str(exe_path or ""),
        }
    try:
        if is_tiktok_studio_running():
            proc = subprocess.run(
                ["taskkill", "/F", "/T", "/IM", "TikTok LIVE Studio.exe"],
                capture_output=True,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            combined_out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).lower()
            if "access is denied" in combined_out or (proc.returncode != 0 and is_tiktok_studio_running()):
                return {
                    "success": False,
                    "needs_admin": True,
                    "error": "TikTok LIVE Studio đang chạy với quyền Administrator nên cần cấp quyền Admin (UAC) để khởi động lại.",
                }
            # Wait up to 4 seconds for all child processes to exit
            for _ in range(8):
                if not is_tiktok_studio_running():
                    break
                time.sleep(0.5)

        if exe_path and Path(exe_path).exists():
            os.startfile(str(exe_path))
            return {"success": True, "needs_admin": False}
        return {"success": False, "needs_admin": False, "error": f"Không tìm thấy file chạy: {exe_path}"}
    except PermissionError as e:
        return {"success": False, "needs_admin": True, "error": str(e)}
    except Exception as e:
        return {"success": False, "needs_admin": False, "error": str(e)}


def clear_event_log(ipc_dir: Path) -> bool:
    """Clear events.jsonl for the given profile IPC directory."""
    try:
        ev = Path(ipc_dir) / "events.jsonl"
        ev.parent.mkdir(parents=True, exist_ok=True)
        ev.write_text("", encoding="utf-8")
        return True
    except OSError:
        return False


def get_hook_version(js_path: Path) -> str:
    """Extract HOOK_VERSION string from a hook JS file (e.g. '3.0.0'), or 'legacy' if absent."""
    p = Path(js_path)
    if not p.exists():
        return ""
    try:
        txt = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    m = re.search(r'HOOK_VERSION\s*=\s*["\']([^"\']+)["\']', txt)
    return m.group(1) if m else "legacy"


def is_hook_up_to_date(preload_path: Path, hook_js_path: Path) -> bool:
    """Check whether preload has the hook marker AND its installed hook JS files match hook_js_path."""
    pr = Path(preload_path)
    src = Path(hook_js_path)
    if not check_hook_status(pr) or not src.exists():
        return False
    files_to_check = [(src, pr.parent / "auto_restart_hook.js")]
    for sib_name in HOOK_SIBLING_FILES:
        sib_src = src.parent / sib_name
        if sib_src.exists() and sib_src.is_file():
            files_to_check.append((sib_src, pr.parent / sib_name))
    try:
        for src_file, inst_file in files_to_check:
            if not inst_file.exists():
                return False
            if inst_file.read_text(encoding="utf-8", errors="ignore") != src_file.read_text(
                encoding="utf-8", errors="ignore"
            ):
                return False
        return True
    except OSError:
        return False


def set_studio_disable_hotkeys(user_data_dir: Path, disabled: bool = True) -> bool:
    """Persist StreamSetting.state.disableHotkeys in TTStore/services.json for a Studio profile."""
    svc_path = Path(user_data_dir) / "TTStore" / "services.json"
    if not svc_path.exists():
        return False
    try:
        data = json.loads(svc_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, json.JSONDecodeError):
        return False
    ss = data.setdefault("StreamSetting", {})
    if not isinstance(ss, dict):
        ss = {}
        data["StreamSetting"] = ss
    st = ss.setdefault("state", {})
    if not isinstance(st, dict):
        st = {}
        ss["state"] = st
    st["disableHotkeys"] = bool(disabled)
    try:
        atomic_write_json(svc_path, data)
        return True
    except OSError:
        return False
