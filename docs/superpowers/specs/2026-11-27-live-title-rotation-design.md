# Design Spec: Random No-Repeat LIVE Room Title Rotation

## Goal
Automatically rotate the TikTok LIVE Studio room title from a user-managed list of titles before every new LIVE session (both Auto-Restart after restrictions and Pre-emptive Safe Scheduled Restart), plus a 1-click manual "🎲 Đổi Tiêu Đề Ngay" button for instant testing.

## Architecture
1. **Python Module (`core/title_rotation.py`):**
   - `parse_title_lines(raw_text: str, max_len: int = 60) -> list[str]`: cleans, trims, truncates overly long lines, deduplicates while preserving order.
   - `pick_next_title(titles: list[str], state_path: Path, rng=None) -> dict`: Shuffle-Bag non-repeating selector persisted to `%APPDATA%\TikTok LIVE Studio\auto_restart\title_state.json`, avoiding back-to-back repeats across cycle boundaries.
   - `get_title_summary(titles: list[str], state_path: Path) -> dict`.
2. **Config (`core/manager_core.py`):**
   - `title_rotation_enabled`: `False`
   - `live_title_pool`: `[]`
3. **Hook (`hook/auto_restart_hook.js`):**
   - Core helper `pickNextLiveTitle(titles, usedList, lastUsed, randomFn)`.
   - `AutoRestartEngine` calls `rotateTitleFn()` during `WAITING_COOLDOWN` (for both violation & scheduled restarts) when `title_rotation_enabled` is true.
   - Main World helper `applyLiveRoomTitle(nextTitle, meta)` calls `await svc.room.updateLiveSetting({ title: nextTitle, aiLiveTitle: undefined })`, updates `current_live_title` in `state.json`, and logs `TITLE_SWITCHED`.
   - Preload persists `title_state.json` on `REQUEST_NEXT_TITLE` and Main World handles manual `EXEC_COMMAND` `SWITCH_TITLE`.
4. **GUI (`tiktok_auto_restart.py` — Tab 4 `📝 Tiêu Đề LIVE`):**
   - Checkbox `Tự đổi Tiêu đề LIVE ngẫu nhiên mỗi khi mở lại phòng (không lặp)`
   - Multi-line `ScrolledText` (`self.txt_live_titles`), count label, buttons `💾 Lưu Danh Sách Tiêu Đề` & `🎲 Đổi Tiêu Đề Ngay`, and live status label showing current title & cycle progress.
