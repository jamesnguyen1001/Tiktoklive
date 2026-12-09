import random
import time
from pathlib import Path
from typing import Any

from core.manager_core import atomic_write_json, safe_read_json

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"})


def _normalize_path_str(p: Path | str) -> str:
    try:
        return str(Path(p).resolve())
    except OSError:
        return str(Path(p))


def list_image_files(library_dir: Path | str | None) -> list[Path]:
    if not library_dir:
        return []
    root = Path(library_dir)
    if not root.exists() or not root.is_dir():
        return []
    results: list[Path] = []
    try:
        for entry in root.iterdir():
            if not entry.is_file():
                continue
            name = entry.name
            if name.startswith(".") or name.startswith("~"):
                continue
            if entry.suffix.lower() in IMAGE_EXTENSIONS:
                results.append(entry)
    except OSError:
        return []
    results.sort(key=lambda p: p.name.lower())
    return results


def _load_clean_state(library_dir: Path, all_files: list[Path], state_path: Path) -> dict[str, Any]:
    norm_lib = _normalize_path_str(library_dir)
    valid_map = {_normalize_path_str(p): str(p) for p in all_files}
    raw = safe_read_json(state_path, default={})

    if raw.get("library_dir") != norm_lib:
        return {
            "library_dir": norm_lib,
            "played_files": [],
            "current_image": "",
            "last_switched_ts": 0,
        }

    played: list[str] = []
    for item in raw.get("played_files") or []:
        norm_item = _normalize_path_str(item)
        if norm_item in valid_map and norm_item not in played:
            played.append(norm_item)

    cur_raw = raw.get("current_image") or raw.get("current_video") or ""
    norm_cur = _normalize_path_str(cur_raw) if cur_raw else ""
    if norm_cur not in valid_map:
        norm_cur = ""

    return {
        "library_dir": norm_lib,
        "played_files": played,
        "current_image": norm_cur,
        "last_switched_ts": int(raw.get("last_switched_ts") or 0),
    }


def pick_next_image(
    library_dir: Path | str | None,
    state_path: Path,
    rng: random.Random | None = None,
    profile_key: str = "p_0",
    shared_claims_path: Path | None = None,
) -> dict[str, Any]:
    if not library_dir:
        return {"success": False, "error": "Chưa chọn thư mục kho ảnh"}
    lib_path = Path(library_dir)
    if not lib_path.exists() or not lib_path.is_dir():
        return {"success": False, "error": f"Thư mục kho ảnh không tồn tại: {lib_path}"}

    all_files = list_image_files(lib_path)
    if not all_files:
        return {"success": False, "error": f"Thư mục kho không có file ảnh hợp lệ (.png, .jpg, .webp...): {lib_path}"}

    norm_to_path = {_normalize_path_str(p): p for p in all_files}
    all_norms = list(norm_to_path.keys())
    state = _load_clean_state(lib_path, all_files, Path(state_path))

    played = list(state["played_files"])
    remaining = [p for p in all_norms if p not in played]
    cycle_reset = False

    if not remaining:
        cycle_reset = True
        played = []
        if len(all_norms) >= 2 and state["current_image"] in all_norms:
            remaining = [p for p in all_norms if p != state["current_image"]]
        else:
            remaining = list(all_norms)

    claims_doc: dict[str, Any] = {}
    if shared_claims_path is not None:
        claims_doc = safe_read_json(Path(shared_claims_path), default={})
        other_claimed = {
            _normalize_path_str(v)
            for k, v in claims_doc.items()
            if k != profile_key and isinstance(v, str) and v
        }
        unclaimed = [p for p in remaining if p not in other_claimed]
        if unclaimed:
            remaining = unclaimed

    chooser = rng or random
    chosen_norm = chooser.choice(remaining)
    chosen_path = norm_to_path[chosen_norm]
    played.append(chosen_norm)

    new_state = {
        "library_dir": _normalize_path_str(lib_path),
        "played_files": played,
        "current_image": chosen_norm,
        "last_switched_ts": int(time.time() * 1000),
    }
    atomic_write_json(Path(state_path), new_state)

    if shared_claims_path is not None:
        claims_doc[profile_key] = chosen_norm
        atomic_write_json(Path(shared_claims_path), claims_doc)

    return {
        "success": True,
        "image_path": str(chosen_path),
        "image_name": chosen_path.name,
        "used_count": len(played),
        "total_count": len(all_norms),
        "cycle_reset": cycle_reset,
    }


def get_image_library_summary(library_dir: Path | str | None, state_path: Path) -> dict[str, Any]:
    if not library_dir:
        return {
            "total_count": 0,
            "used_count": 0,
            "current_image_name": "",
            "valid_dir": False,
        }
    lib_path = Path(library_dir)
    if not lib_path.exists() or not lib_path.is_dir():
        return {
            "total_count": 0,
            "used_count": 0,
            "current_image_name": "",
            "valid_dir": False,
        }
    all_files = list_image_files(lib_path)
    state = _load_clean_state(lib_path, all_files, Path(state_path))
    cur = Path(state["current_image"]).name if state["current_image"] else ""
    return {
        "total_count": len(all_files),
        "used_count": len(state["played_files"]),
        "current_image_name": cur,
        "valid_dir": True,
    }
