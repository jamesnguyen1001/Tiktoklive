# Module 2: Auto-Chat Interaction & Hybrid Human Typing Implementation Plan

> **For agentic workers:** Execute task-by-task with strict TDD (RED -> GREEN -> REFACTOR) and fresh verification before completion.

**Goal:** Automatically greet viewers (`Hi` / `Hello` or custom greetings) on LIVE start and send non-repeating random comments from a user-defined list every 2–6 minutes (configurable) with realistic Hybrid Human Typing (char-by-char DOM typing when chat input is visible, or human typing delay + authenticated `/webcast/room/chat/` API when minimized/float).

**Architecture:** `core/chat_config.py` handles greeting/comment list parsing and interval sanitization for the Desktop GUI. `hook/auto_restart_hook.js` houses `AutoChatEngine` (exported for Node.js tests), `resolveStudioRequestClient()` via `webpackChunk_ttfe_tiktok_live_studio`, `typeAndSubmitViaDom()`, and `sendViaRoomChatApi()`, wired cleanly to `AutoRestartEngine` live transitions so all timers and typing abort immediately when LIVE ends. `tiktok_auto_restart.py` upgrades the lower panel into a clean 2-Tab `ttk.Notebook` (`Kho Video & Nhật Ký` + `Tương Tác Chat Tự Động`).

**Tech Stack:** Python 3 standard library (`tkinter`, `ttk.Notebook`), Node.js / Electron Preload + Main World JS.

## Global Constraints
- Zero third-party Python dependencies.
- Never extract TikTok cookies/tokens outside TikTok LIVE Studio.
- Never block or interfere with Auto-Restart or Video Rotation.
- Immediately abort all chat timers and in-flight typing whenever status leaves `LIVE`.

---

### Task 1: Python Chat Config Helpers & Defaults
**Files:**
- Create: `core/chat_config.py`
- Modify: `core/manager_core.py` (`default_config`)
- Test: `tests/test_chat_config.py`

- [ ] **Step 1:** Write failing tests in `tests/test_chat_config.py` for `parse_greeting_list`, `parse_comment_lines`, `sanitize_chat_intervals`, and new `default_config()` keys.
- [ ] **Step 2:** Run `python -m unittest tests.test_chat_config -v` and confirm RED.
- [ ] **Step 3:** Implement `core/chat_config.py` and extend `default_config()` in `core/manager_core.py`.
- [ ] **Step 4:** Run `python -m unittest tests.test_chat_config -v` and confirm GREEN.

---

### Task 2: Hook `AutoChatEngine` & Hybrid Human Typing (`hook/auto_restart_hook.js`)
**Files:**
- Modify: `hook/auto_restart_hook.js`
- Test: `tests/test_hook_logic.py`

- [ ] **Step 1:** Add failing JS tests in `tests/test_hook_logic.py` for `computeHumanTypingDelayMs`, `pickNextChatMessage`, and `AutoChatEngine` (greeting on LIVE start, periodic random comments without immediate repeat, abort on LIVE stop, manual test send).
- [ ] **Step 2:** Run `python -m unittest tests.test_hook_logic -v` and confirm RED.
- [ ] **Step 3:** Implement pure helpers + `AutoChatEngine` + Main World `resolveStudioRequestClient`, `findVisibleChatInput`, `typeAndSubmitViaDom`, `sendViaRoomChatApi`, `SEND_TEST_CHAT` command, and state snapshot fields in `hook/auto_restart_hook.js`.
- [ ] **Step 4:** Verify `node --check`, Main World syntax check, and `tests/test_hook_logic.py` (GREEN).

---

### Task 3: 2-Tab Desktop GUI (`tiktok_auto_restart.py`)
**Files:**
- Modify: `tiktok_auto_restart.py`
- Test: `tests/test_chat_config.py`

- [ ] **Step 1:** Add failing test checking 2-Tab Notebook and Module 2 chat controls in `tiktok_auto_restart.py`.
- [ ] **Step 2:** Run test and confirm RED.
- [ ] **Step 3:** Refactor bottom area of `tiktok_auto_restart.py` into 2-Tab `ttk.Notebook` (`🎬 Kho Video & Nhật Ký` and `💬 Tương Tác Chat Tự Động`), wire config save/load, `💬 Gửi Test Chat Ngay`, and real-time chat status display.
- [ ] **Step 4:** Run `py_compile` and full `unittest` suite (GREEN).

---

### Task 4: Full Virtual Environment E2E Verification
**Files:**
- Create: `<artifactDir>/scratch/e2e_module2_chat_test.py`

- [ ] **Step 1:** Build isolated virtual E2E test simulating both DOM char-by-char typing AND `/webcast/room/chat/` API fallback (float/minimized mode), greeting on start + after Auto-Restart, random non-repeating comment loop, abort on stop LIVE, and real Tkinter 2-Tab GUI smoke test.
- [ ] **Step 2:** Run full verification gate (`py_compile`, `node --check`, Main World check, ALL unit tests, Module 2 E2E suite).
