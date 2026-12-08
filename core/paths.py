"""Multi-profile path utilities, Windows long-path deletion, and auto-resolving Studio version."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import time
from pathlib import Path
from typing import Any

APP_DATA_FOLDER_NAME = "TikTokLiveMultiManager"


def _roaming_root(custom_appdata: str | Path | None = None) -> Path:
    if custom_appdata is not None:
        return Path(custom_appdata)
    env_appdata = os.environ.get("APPDATA")
    if env_appdata:
        return Path(env_appdata)
    return Path.home() / "AppData" / "Roaming"


def app_data_dir(custom_appdata: str | Path | None = None) -> Path:
    d = _roaming_root(custom_appdata) / APP_DATA_FOLDER_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def profiles_root_dir(custom_appdata: str | Path | None = None) -> Path:
    d = app_data_dir(custom_appdata) / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_studio_data_dir(custom_appdata: str | Path | None = None) -> Path:
    return _roaming_root(custom_appdata) / "TikTok LIVE Studio"


def long_path(path: str | Path) -> str:
    """Prefix with \\\\?\\ on Windows so paths > 260 chars can be deleted cleanly."""
    abs_p = os.path.abspath(str(path))
    if os.name != "nt":
        return abs_p
    if abs_p.startswith("\\\\?\\"):
        return abs_p
    if abs_p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_p[2:]
    return "\\\\?\\" + abs_p


def force_remove(path: str | Path, tries: int = 4, wait: float = 0.2) -> bool:
    """Robustly remove a file or directory tree (handles read-only & >260 char paths)."""
    target = Path(path)
    if not target.exists():
        return True

    def _on_rm_error(func: Any, p: str, _exc_info: Any) -> None:
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass

    lp = long_path(target)
    for attempt in range(max(1, tries)):
        try:
            if os.path.isdir(lp):
                shutil.rmtree(lp, onerror=_on_rm_error)
            elif os.path.exists(lp):
                os.chmod(lp, stat.S_IWRITE)
                os.remove(lp)
            if not target.exists():
                return True
        except OSError:
            if attempt < tries - 1:
                time.sleep(wait)
    return not target.exists()


def _safe_read_json(path: Path) -> dict[str, Any]:
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _version_sort_key(name: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", name)]
    return tuple(nums) if nums else (0,)


def resolve_current_studio_exe(
    install_dir: str | Path | None,
    fallback_exe: str | Path | None = None,
) -> tuple[Path | None, str | None]:
    """Always resolve the latest installed TikTok LIVE Studio.exe (handles auto-updates)."""
    if install_dir:
        root = Path(install_dir)
        if root.is_file():
            root = root.parent
        if root.exists():
            # 1. Check launcher_config.json cur_path first
            cfg = _safe_read_json(root / "launcher_config.json")
            cur_ver = str(cfg.get("cur_path") or "").strip()
            if cur_ver:
                cand = root / cur_ver / "TikTok LIVE Studio.exe"
                if cand.is_file():
                    return cand, cur_ver

            # 2. Check versioned subdirectories sorted by highest version
            try:
                subdirs = [d for d in root.iterdir() if d.is_dir()]
            except OSError:
                subdirs = []
            subdirs.sort(key=lambda d: _version_sort_key(d.name), reverse=True)
            for d in subdirs:
                cand = d / "TikTok LIVE Studio.exe"
                if cand.is_file():
                    return cand, d.name

            # 3. Direct exe inside root
            direct = root / "TikTok LIVE Studio.exe"
            if direct.is_file():
                return direct, None

    if fallback_exe:
        fb = Path(fallback_exe)
        if fb.is_file():
            return fb, fb.parent.name if re.search(r"\d+\.\d+", fb.parent.name) else None

    return None, None
