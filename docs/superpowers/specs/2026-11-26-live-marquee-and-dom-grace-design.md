# Design Spec: Transparent Live Commenter Marquee Overlay + 20s DOM Grace Protection

## Goals
1. **Transparent English Marquee Ticker (`core/marquee_overlay.py`):**
   - Local zero-dependency HTTP server (`127.0.0.1:18765/marquee`) ready for TikTok LIVE Studio's **Link / Browser** source (`background: transparent`).
   - Displays commenters in English: `✨ Welcome @user for commenting!`
   - **2-mode positive comment filter:**
     - `block_toxic` *(default)*: blocks profanity, URLs/spam, toxic usernames, and stream accusations (`fake`, `bot`, `recorded`, `loop`, `scam`, `report`); all safe commenters get Welcome banners.
     - `strict_positive`: only commenters with clearly positive comments pass.
   - **Random Positive Comment Highlight Interleaving:** randomly interleaves explicitly positive comments WITH the commenter's username (`💬 @user: "Awesome video! 🔥"`) between Welcome banners.
   - Always excludes the anchor's own comments (via `anchor_ids`), shows a live clock (`HH:MM:SS`), and falls back to an English call-to-action when no comments have arrived yet.
2. **Live Comment Harvest & 1-Click Scene Source (`hook/auto_restart_hook.js`):**
   - Polls `svc.chatStrategy.getRollingOriginMessage()` every ~2s while LIVE and writes latest viewer `ChatMsg` entries to `%APPDATA%\TikTok LIVE Studio\auto_restart\live_comments.json` via preload IPC (`WRITE_LIVE_COMMENTS`).
   - Handles `ADD_MARQUEE_SOURCE` command to add/update a `browser` source named `Live Marquee` in the current scene.
3. **Anti-False-Trigger 20s DOM Grace Period (`hook/auto_restart_hook.js`):**
   - On transition to `LIVE`, sets `domGraceUntilTs = Date.now() + 20000`.
   - Layer 2 DOM restriction triggers (`{ source: "dom" }`) during the 20s grace window are ignored so stale restriction toasts/modals from the previous session never cause instant cascading restarts.
   - Layer 1 real-time `WebcastPerceptionMessage` / `collectEvent` and manual `TEST_RESTART` are never blocked.
4. **GUI Tab 3 (`✨ Chữ Chạy LIVE`) in `tiktok_auto_restart.py`:**
   - Starts/stops `MarqueeOverlayServer` automatically with the Tool.
   - Exposes enable toggle, Copy Link, `➕ Tự thêm vào Scene`, Browser Preview, `🧪 Test Chạy Chữ`, filter mode selector, template/font-size/speed controls, and live counter.
