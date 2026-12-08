"""Random non-repeating Shuffle-Bag LIVE Room Title rotation helpers.

Zero third-party dependencies (Python 3 stdlib only).
"""

from __future__ import annotations

import random
import re
import time
from pathlib import Path
from typing import Any

from core.manager_core import atomic_write_json, safe_read_json

DEFAULT_MAX_TITLE_LEN = 60


def parse_title_lines(raw_text: str, max_len: int = DEFAULT_MAX_TITLE_LEN) -> list[str]:
    """Parse newline-separated titles, trim, limit length, and deduplicate (case-insensitive)."""
    seen: set[str] = set()
    result: list[str] = []
    limit = max(10, int(max_len or DEFAULT_MAX_TITLE_LEN))
    for line in str(raw_text or "").splitlines():
        cleaned = re.sub(r"\s+", " ", line).strip()
        if not cleaned:
            continue
        if len(cleaned) > limit:
            cleaned = cleaned[:limit].rstrip()
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def pick_next_title(
    titles: list[str],
    state_path: Path,
    rng: random.Random | None = None,
    profile_key: str = "p_0",
    shared_claims_path: Path | None = None,
) -> dict[str, Any]:
    """Pick the next non-repeating title using a Shuffle-Bag persisted to state_path."""
    clean_pool = [t.strip() for t in (titles or []) if isinstance(t, str) and t.strip()]
    if not clean_pool:
        return {"success": False, "error": "Danh sách Tiêu đề LIVE đang trống. Hãy nhập ít nhất 1 tiêu đề!"}

    valid_set = set(clean_pool)
    prev = safe_read_json(Path(state_path), default={})
    used_raw = prev.get("used_titles") if isinstance(prev.get("used_titles"), list) else []
    used: list[str] = []
    for item in used_raw:
        if item in valid_set and item not in used:
            used.append(item)

    last_current = prev.get("current_title") if prev.get("current_title") in valid_set else ""
    remaining = [t for t in clean_pool if t not in used]
    cycle_reset = False

    if not remaining:
        cycle_reset = True
        used = []
        if len(clean_pool) >= 2 and last_current:
            remaining = [t for t in clean_pool if t != last_current]
        else:
            remaining = list(clean_pool)

    claims_doc: dict[str, Any] = {}
    if shared_claims_path is not None:
        claims_doc = safe_read_json(Path(shared_claims_path), default={})
        other_claimed = {
            v for k, v in claims_doc.items() if k != profile_key and isinstance(v, str) and v
        }
        unclaimed = [t for t in remaining if t not in other_claimed]
        if unclaimed:
            remaining = unclaimed

    chooser = rng if rng is not None else random
    chosen = chooser.choice(remaining)
    used.append(chosen)

    next_state = {
        "used_titles": used,
        "current_title": chosen,
        "last_switched_ts": int(time.time() * 1000),
    }
    atomic_write_json(Path(state_path), next_state)

    if shared_claims_path is not None:
        claims_doc[profile_key] = chosen
        atomic_write_json(Path(shared_claims_path), claims_doc)

    return {
        "success": True,
        "title": chosen,
        "played_count": len(used),
        "total_count": len(clean_pool),
        "cycle_reset": cycle_reset,
    }


def get_title_summary(titles: list[str], state_path: Path) -> dict[str, Any]:
    """Return current title cycle summary without mutating state."""
    clean_pool = [t.strip() for t in (titles or []) if isinstance(t, str) and t.strip()]
    valid_set = set(clean_pool)
    prev = safe_read_json(Path(state_path), default={})
    used_raw = prev.get("used_titles") if isinstance(prev.get("used_titles"), list) else []
    used = [t for t in used_raw if t in valid_set]
    cur = prev.get("current_title") if prev.get("current_title") in valid_set else ""
    return {
        "total_count": len(clean_pool),
        "played_count": len(used),
        "current_title": cur,
    }
