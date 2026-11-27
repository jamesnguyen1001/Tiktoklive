# Design Spec: Pre-emptive Random Safe Scheduled Restart (30–40 min)

## Goal
Allow streamers to proactively stop and cleanly restart their TikTok LIVE session at a randomized interval (default **30–40 minutes**, randomized to the second) to reset session duration/room fingerprint before TikTok's non-original content scan threshold, while cycling to a fresh video and keeping pre-LIVE settings applied.

## Architecture & Behavior
1. **Config Keys (`core/manager_core.py`):**
   - `scheduled_restart_enabled`: `False` (opt-in toggle on Section 3)
   - `scheduled_restart_min_min`: `30` (min minutes, floor `>= 5`)
   - `scheduled_restart_max_min`: `40` (max minutes, `>= min`)
2. **Engine (`hook/auto_restart_hook.js` — `AutoRestartEngine`):**
   - Tracks `this.nextScheduledRestartAtTs` (exported in `getStateSnapshot()`) and `this._scheduledRestartTimer`.
   - `computeScheduledRestartDelayMs(randomFn)` picks a random duration in `[min_min * 60000, max_min * 60000]` (with test override `scheduledRestartOverrideMs`).
   - Arms automatically when transitioning into `LIVE` while `scheduled_restart_enabled` is true, or when config toggles enabled/range changes while `LIVE`.
   - When timer fires while `LIVE`:
     - Calls `triggerScheduledRestart(reason)` which:
       - **NEVER** counts toward Circuit Breaker (`restartTimestamps` or `consecutiveShortStreams`).
       - Logs distinct `SCHEDULED_RESTART` event.
       - Transitions `LIVE -> STOPPING -> WAITING_COOLDOWN` (reusing normal cooldown + random jitter + video switch + Allow Gifts off + Auto-post on + `START_STREAM`).
   - Cancels cleanly on manual stop (`IDLE`), `cancelCooldown()`, `triggerRestriction()`, `triggerFatal()`, or config disable.
3. **GUI (`tiktok_auto_restart.py` — Section 3):**
   - Adds a dedicated row in `card_cfg`: checkbox `Tự tắt & phát lại định kỳ an toàn (ngẫu nhiên): Từ [30] đến [40] phút` + live countdown label `self.lbl_scheduled_restart` (`⏱ Chủ động phát lại sau: 34p 18s`).
