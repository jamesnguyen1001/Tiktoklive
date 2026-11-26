# Module 1: Video Library Rotation Implementation Plan

> **For agentic workers:** Execute task-by-task with strict TDD (RED -> GREEN -> REFACTOR) and fresh verification before completion.

**Goal:** Automatically switch the active TikTok LIVE Studio native Video/Media source to a non-repeating random video from a user-configured folder during each Auto-Restart cooldown, plus provide a manual "Đổi Video Ngay" action.

**Architecture:** Shared Shuffle-Bag state persisted atomically in `%APPDATA%\TikTok LIVE Studio\auto_restart\video_state.json`. Python (`core/video_library.py`) powers the GUI summary and manual switch command, while Electron Preload (`hook/auto_restart_hook.js`) runs the exact same Shuffle-Bag locally so rotation works even if the Python GUI is closed. Main World resolves TikTok LIVE Studio's live `service.source` via `window.service` or `webpackChunk_ttfe_tiktok_live_studio` and calls `service.source.updateSource(id, { payload: { ...oldPayload, file, seek: 0 } })`.

**Tech Stack:** Python 3 standard library (`tkinter`, `pathlib`, `random`, `json`), Node.js / Electron Preload + Main World JS.

## Global Constraints
- Zero third-party Python dependencies (`pip install` not required).
- Must never block `START_STREAM` if video switching fails (fail-safe).
- Must work 100% headless/minimized and only run inside `WIN_MAIN` (`/html/main/`).
- Preserve all existing Auto-Restart v2 behavior, comments, and passing tests.

---

### Task 1: Python Video Library Manager & Config Defaults
**Files:**
- Create: `core/video_library.py`
- Modify: `core/manager_core.py` (`default_config`)
- Test: `tests/test_video_library.py`

- [ ] **Step 1:** Write failing unit tests in `tests/test_video_library.py` for `list_video_files`, `pick_next_video`, `get_library_summary`, and new `default_config()` keys.
- [ ] **Step 2:** Run `python -m unittest tests.test_video_library -v` and confirm RED.
- [ ] **Step 3:** Implement `core/video_library.py` and add `video_rotation_enabled`, `video_library_dir`, `video_source_name` to `default_config()` in `core/manager_core.py`.
- [ ] **Step 4:** Run `python -m unittest tests.test_video_library -v` and confirm GREEN.

---

### Task 2: Electron Hook Video Switching (`hook/auto_restart_hook.js`)
**Files:**
- Modify: `hook/auto_restart_hook.js`
- Test: `tests/test_hook_logic.py`

- [ ] **Step 1:** Add failing JS unit tests in `tests/test_hook_logic.py` for `selectNextVideoFromList`, `findTargetMediaSource`, and `AutoRestartEngine` cooldown video-switch scheduling & cancellation.
- [ ] **Step 2:** Run `python -m unittest tests.test_hook_logic -v` and confirm RED.
- [ ] **Step 3:** Implement `selectNextVideoFromList`, `findTargetMediaSource`, `AutoRestartEngine` switch hook, Preload `REQUEST_NEXT_VIDEO`/`SWITCH_VIDEO` IPC handler, and Main World `resolveStudioService()` + `switchMediaSourceVideo()` in `hook/auto_restart_hook.js`.
- [ ] **Step 4:** Run `python -m unittest tests.test_hook_logic -v` and verify `node --check` + Main World script syntax check (GREEN).

---

### Task 3: Desktop GUI Integration (`tiktok_auto_restart.py`)
**Files:**
- Modify: `tiktok_auto_restart.py`
- Test: `tests/test_video_library.py`

- [ ] **Step 1:** Add failing test verifying GUI source exposes video rotation controls, folder chooser, and manual `SWITCH_VIDEO` command wiring.
- [ ] **Step 2:** Run test and confirm RED.
- [ ] **Step 3:** Add the Video Library card to `tiktok_auto_restart.py`, wire `_choose_video_library_dir`, `_on_switch_video_now_click`, `_save_config_from_ui`, and live summary refresh in `_poll_loop`.
- [ ] **Step 4:** Run `python -m py_compile` and full `unittest` suite (GREEN).

---

### Task 4: Virtual Environment E2E Verification
**Files:**
- Modify: `<artifactDir>/scratch/e2e_virtual_env_test.py`

- [ ] **Step 1:** Extend the virtual Electron harness with `webpackChunk_ttfe_tiktok_live_studio` + `service.source.sceneSource` + `service.source.updateSource` and a 3-video temporary library.
- [ ] **Step 2:** Run full E2E scenarios verifying non-repeating random video switching during Auto-Restart, cycle reset without immediate repeat, manual `SWITCH_VIDEO`, and fail-safe when library is empty.
- [ ] **Step 3:** Run full verification gate (`py_compile`, `node --check`, Main World check, all unit tests, all E2E scenarios).
