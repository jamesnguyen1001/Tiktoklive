import subprocess
import unittest
from pathlib import Path


class TestHookLogic(unittest.TestCase):
    def test_classifier_and_state_machine_in_js(self):
        script = r"""
        const hook = require('./hook/auto_restart_hook.js');

        // 1. Recovery scene 21 -> IGNORE
        const r1 = hook.classifyPerceptionPayload({
            punishInfo: { punishTypeId: 70, punishReason: 'unoriginal' },
            dialog: { scene: 21, title: { defaultPattern: 'Phiên LIVE đã được khôi phục' } }
        }, 'strict_restriction');
        if (r1.category !== 'IGNORE') throw new Error('Expected IGNORE for scene 21, got ' + JSON.stringify(r1));

        // 2. Unoriginal content / Viewer limit (PunishTypeId 70 or 3) -> RESTART
        const r2 = hook.classifyPerceptionPayload({
            punishInfo: { punishTypeId: 70, punishType: 'viewer_limit', punishReason: 'unoriginal_content' },
            dialog: { scene: 1, title: { defaultPattern: 'Phiên LIVE đã bị hạn chế hiển thị' } }
        }, 'strict_restriction');
        if (r2.category !== 'RESTART') throw new Error('Expected RESTART for viewer limit, got ' + JSON.stringify(r2));

        // 3. Captcha or Room Ban -> FATAL
        const r3 = hook.classifyPerceptionPayload({
            punishInfo: { punishTypeId: 1, punishReason: 'captcha' },
            dialog: { scene: 0 }
        }, 'strict_restriction');
        if (r3.category !== 'FATAL') throw new Error('Expected FATAL for captcha, got ' + JSON.stringify(r3));

        // 4. DOM Text classification
        const d1 = hook.classifyDomText('Phiên LIVE của bạn không đủ điều kiện để được đề xuất và bị hạn chế trong kết quả tìm kiếm do phiên LIVE chứa nội dung sao chép hoặc không phải nguyên tác.', 'strict_restriction');
        if (d1.category !== 'RESTART') throw new Error('Expected RESTART for unoriginal Vietnamese text, got ' + JSON.stringify(d1));

        const d2 = hook.classifyDomText('Khả năng hiển thị phiên LIVE của bạn đã được khôi phục sau khi thời gian hạn chế kết thúc.', 'strict_restriction');
        if (d2.category !== 'IGNORE') throw new Error('Expected IGNORE for restored Vietnamese text, got ' + JSON.stringify(d2));

        // 5. State Machine & Circuit Breaker test
        let stoppedCount = 0;
        let startedCount = 0;
        const engine = new hook.AutoRestartEngine({
            config: {
                enabled: true,
                cooldown_min_sec: 30,
                cooldown_max_sec: 30,
                use_jitter: false,
                filter_mode: 'strict_restriction',
                max_restarts_per_hour: 2,
                min_live_duration_sec: 60
            },
            isLiveFn: () => engine._mockLive,
            stopLiveFn: () => { stoppedCount++; engine._mockLive = false; },
            startLiveFn: () => { startedCount++; engine._mockLive = true; },
            onStateChange: () => {}
        });

        engine._mockLive = true;
        engine.syncLiveStatus(true);
        if (engine.state !== 'LIVE') throw new Error('Expected state LIVE, got ' + engine.state);

        // User manual stop -> should go to IDLE, NOT WAITING_COOLDOWN
        engine._mockLive = false;
        engine.syncLiveStatus(false);
        if (engine.state !== 'IDLE') throw new Error('Manual stop should transition LIVE -> IDLE, got ' + engine.state);

        // Go live again, then trigger restriction #1
        engine._mockLive = true;
        engine.syncLiveStatus(true);
        engine.liveStartedAt = Date.now() - 120000; // lived 2 mins
        engine.triggerRestriction('Unoriginal content #1', false);
        if (engine.state !== 'WAITING_COOLDOWN' && engine.state !== 'STOPPING') {
            throw new Error('Expected STOPPING/WAITING_COOLDOWN after restriction, got ' + engine.state);
        }
        if (engine.countdownRemaining !== 30) throw new Error('Expected 30s countdown, got ' + engine.countdownRemaining);

        // Trigger restriction #2 and #3 to trip Circuit Breaker (max_restarts_per_hour = 2)
        engine.restartTimestamps = [Date.now() - 10000, Date.now() - 5000];
        engine.lastTriggerTs = 0; // simulate next session after 5s debounce window
        engine.state = 'LIVE';
        engine._mockLive = true;
        engine.triggerRestriction('Unoriginal content #3', false);
        if (engine.state !== 'PAUSED_BREAKER') throw new Error('Expected PAUSED_BREAKER, got ' + engine.state);
        engine.cancelCooldown(); // cleanup any running interval so node exits cleanly

        // 6. Non-main window guard check
        if (typeof hook.isMainStudioWindow !== 'function') {
            throw new Error('Expected isMainStudioWindow helper to be exported');
        }
        if (hook.isMainStudioWindow(['--windowInjectedParams={"winName":"serviceWindow"}'], 'file:///index.html') !== false) {
            throw new Error('Expected serviceWindow to be rejected by isMainStudioWindow');
        }
        if (hook.isMainStudioWindow(['--windowInjectedParams={"winName":"main"}'], 'file:///index.html') !== true) {
            throw new Error('Expected main window to be accepted by isMainStudioWindow');
        }

        // 7. Single-trigger PubSub check: performStartLive / performStopLive must NEVER publish both MAIN_PROCESS and WIN_POPUP
        const hookSource = require('./hook/auto_restart_hook.js').readFullHookSource();
        if (hookSource.includes('WIN_POPUP.START_STREAM') || hookSource.includes('WIN_POPUP.STOP_STREAM')) {
            throw new Error('Hook must not publish both MAIN_PROCESS and WIN_POPUP stream events (causes duplicate Go LIVE calls)');
        }

        console.log('ALL_JS_TESTS_PASSED');
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn("ALL_JS_TESTS_PASSED", res.stdout, f"JS test failed: {res.stderr}\n{res.stdout}")

    def test_p0_zero_circuit_breaker_and_nr_token_and_ignored_ts(self):
        script = r"""
        const hook = require('./hook/auto_restart_hook.js');

        // P0-1: max_restarts_per_hour === 0 must disable circuit breaker (not fallback to 5)
        const engine0 = new hook.AutoRestartEngine({
            config: {
                enabled: true,
                cooldown_min_sec: 10,
                cooldown_max_sec: 10,
                use_jitter: false,
                filter_mode: 'strict_restriction',
                max_restarts_per_hour: 0,
                min_live_duration_sec: 60
            },
            isLiveFn: () => true,
            stopLiveFn: () => {},
            startLiveFn: () => {},
            onStateChange: () => {}
        });
        engine0.state = 'LIVE';
        engine0.liveStartedAt = Date.now() - 5000;
        engine0.consecutiveShortStreams = 5;
        engine0.restartTimestamps = Array.from({ length: 10 }, () => Date.now() - 1000);
        const triggered = engine0.triggerRestriction('Restriction when breaker disabled', false);
        if (!triggered || engine0.state === 'PAUSED_BREAKER') {
            throw new Error('Expected max_restarts_per_hour=0 to disable breaker, got state=' + engine0.state);
        }
        engine0.cancelCooldown();

        // P0-2: "nr" matching must NOT false-positive on substrings like "unrelated" or "unresponsive"
        const fp1 = hook.classifyPerceptionPayload({
            punishInfo: { punishTypeId: 99, punishType: 'unrelated_notice', punishReason: 'unresponsive_widget' },
            dialog: { scene: 1 }
        }, 'strict_restriction');
        if (fp1.category !== 'IGNORE') {
            throw new Error('Expected IGNORE for unrelated/unresponsive containing "nr" substring, got ' + JSON.stringify(fp1));
        }
        // Genuine "nr" tokens must still trigger RESTART
        const tp1 = hook.classifyPerceptionPayload({
            punishInfo: { punishTypeId: 99, punishType: 'nr', punishReason: '' },
            dialog: { scene: 1 }
        }, 'strict_restriction');
        if (tp1.category !== 'RESTART') {
            throw new Error('Expected RESTART for exact punishType "nr", got ' + JSON.stringify(tp1));
        }
        const tp2 = hook.classifyPerceptionPayload({
            punishInfo: { punishTypeId: 99, punishType: '', punishReason: 'punish_nr_content' },
            dialog: { scene: 1 }
        }, 'strict_restriction');
        if (tp2.category !== 'RESTART') {
            throw new Error('Expected RESTART for delimited token "punish_nr_content", got ' + JSON.stringify(tp2));
        }

        // P0-3: AutoRestartEngine records last_ignored_perception_ts in state snapshot for Layer 3 coordination
        if (typeof engine0.recordIgnoredPerception !== 'function') {
            throw new Error('Expected engine.recordIgnoredPerception method to exist');
        }
        engine0.recordIgnoredPerception('scene_restored_or_appeal_success:21');
        const snap = engine0.getStateSnapshot();
        if (!snap.last_ignored_perception_ts || snap.last_ignored_perception_ts <= 0) {
            throw new Error('Expected last_ignored_perception_ts > 0 in snapshot, got ' + JSON.stringify(snap));
        }

        console.log('P0_JS_TESTS_PASSED');
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn("P0_JS_TESTS_PASSED", res.stdout, f"P0 JS test failed: {res.stderr}\n{res.stdout}")

    def test_p1_throttled_observer_and_config_dedup(self):
        script = r"""
        const fs = require('fs');
        const hook = require('./hook/auto_restart_hook.js');

        // P1-1: createThrottledRunner coalesces rapid bursts
        if (typeof hook.createThrottledRunner !== 'function') {
            throw new Error('Expected createThrottledRunner helper to be exported');
        }
        let calls = 0;
        const runner = hook.createThrottledRunner(() => { calls++; }, 40);
        for (let i = 0; i < 10; i++) runner.trigger();
        if (calls > 1) {
            throw new Error('Expected rapid triggers to be throttled immediately, got calls=' + calls);
        }

        setTimeout(() => {
            if (calls < 1 || calls > 2) {
                throw new Error('Expected 1-2 throttled calls after window, got calls=' + calls);
            }
            runner.cancel();

            // P1-2: updateConfig skips redundant _emitState when config values are unchanged
            let emitCount = 0;
            const engine = new hook.AutoRestartEngine({
                config: { enabled: true, cooldown_min_sec: 30 },
                onStateChange: () => { emitCount++; }
            });
            engine.updateConfig({ enabled: true, cooldown_min_sec: 30 });
            if (emitCount !== 0) {
                throw new Error('Expected 0 state emissions for identical config, got ' + emitCount);
            }
            engine.updateConfig({ enabled: false, cooldown_min_sec: 30 });
            if (emitCount !== 1) {
                throw new Error('Expected 1 state emission when config changes, got ' + emitCount);
            }

            // P1-3: Hook source uses mtimeMs check for config polling and prefers textContent over innerText
            const src = require('./hook/auto_restart_hook.js').readFullHookSource();
            if (!src.includes('mtimeMs')) {
                throw new Error('Expected preload config poller to check file mtimeMs before posting SYNC_CONFIG');
            }
            if (!src.includes('node.textContent || node.innerText')) {
                throw new Error('Expected scanDomForViolations to prefer node.textContent over node.innerText');
            }

            console.log('P1_JS_TESTS_PASSED');
        }, 80);
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn("P1_JS_TESTS_PASSED", res.stdout, f"P1 JS test failed: {res.stderr}\n{res.stdout}")

    def test_p2_cancel_clears_action_timers_and_resets_retry_count(self):
        script = r"""
        const fs = require('fs');
        const hook = require('./hook/auto_restart_hook.js');

        let cancelActionsCalled = 0;
        const engine = new hook.AutoRestartEngine({
            config: { enabled: true, cooldown_min_sec: 10 },
            isLiveFn: () => false,
            stopLiveFn: () => {},
            startLiveFn: () => {},
            cancelActionsFn: () => { cancelActionsCalled++; },
            onStateChange: () => {}
        });
        engine.startRetryCount = 2;
        engine.cancelCooldown();
        if (engine.startRetryCount !== 0) {
            throw new Error('Expected cancelCooldown to reset startRetryCount to 0, got ' + engine.startRetryCount);
        }
        if (cancelActionsCalled < 1) {
            throw new Error('Expected cancelCooldown to invoke cancelActionsFn to clear fallback timers');
        }

        // Verify Main World tracks & clears fallback timers
        const src = require('./hook/auto_restart_hook.js').readFullHookSource();
        if (!src.includes('clearActionFallbackTimers')) {
            throw new Error('Expected Main World script to track and clear fallback action timers');
        }

        // Verify GUI has token masking and combobox auto-save
        const guiSrc = fs.readFileSync('./tiktok_auto_restart.py', 'utf8');
        if (!guiSrc.includes('show="*"')) {
            throw new Error('Expected Telegram Bot Token Entry to mask characters with show="*"');
        }
        if (!guiSrc.includes('<<ComboboxSelected>>')) {
            throw new Error('Expected filter_mode Combobox to bind <<ComboboxSelected>> for auto-save');
        }

        console.log('P2_JS_TESTS_PASSED');
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn("P2_JS_TESTS_PASSED", res.stdout, f"P2 JS test failed: {res.stderr}\n{res.stdout}")

    def test_strict_main_window_whitelist_rejects_all_secondary_html_windows(self):
        script = r"""
        const hook = require('./hook/auto_restart_hook.js');
        const emptyArgv = ['--windowInjectedParams={}'];

        // Real main window URL MUST be accepted
        const mainUrl = 'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.40.2/resources/app/html/main/index.html';
        if (hook.isMainStudioWindow(emptyArgv, mainUrl) !== true) {
            throw new Error('Expected html/main/index.html to be accepted');
        }

        // All secondary HTML windows in TikTok LIVE Studio 1.40.2 MUST be rejected
        const secondaryUrls = [
            'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.40.2/resources/app/html/preview/index.html',
            'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.40.2/resources/app/html/previewNew/index.html',
            'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.40.2/resources/app/html/notification/index.html',
            'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.40.2/resources/app/html/vibePanelFloat/index.html',
            'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.40.2/resources/app/html/anchorTask/index.html',
            'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.40.2/resources/app/html/general/index.html',
            'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.40.2/resources/app/html/mainTransition/index.html',
            'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.40.2/resources/app/html/serviceWindow/index.html',
            'about:blank'
        ];
        for (const u of secondaryUrls) {
            if (hook.isMainStudioWindow(emptyArgv, u) !== false) {
                throw new Error('Expected secondary window URL to be rejected: ' + u);
            }
        }

        console.log('MAIN_WINDOW_WHITELIST_PASSED');
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn("MAIN_WINDOW_WHITELIST_PASSED", res.stdout, f"Whitelist test failed: {res.stderr}\n{res.stdout}")

    def test_video_rotation_helpers_and_engine_hook(self):
        script = r"""
        const hook = require('./hook/auto_restart_hook.js');

        // 1. selectNextVideoFromList: shuffle-bag without repeat + cycle reset avoids last video
        if (typeof hook.selectNextVideoFromList !== 'function') {
            throw new Error('Expected selectNextVideoFromList to be exported');
        }
        const files = ['D:\\Kho\\v1.mp4', 'D:\\Kho\\v2.mp4', 'D:\\Kho\\v3.mp4'];
        let st = { library_dir: 'D:\\Kho', played_files: [], current_video: '' };
        const picked = [];
        let seq = 0;
        const detRand = () => { seq += 1; return ((seq * 0.37) % 1); };
        for (let i = 0; i < 3; i++) {
            const r = hook.selectNextVideoFromList(files, st, detRand);
            if (!r.success) throw new Error('Expected success on pick ' + i);
            picked.push(r.video_path);
            st = r.next_state;
        }
        if (new Set(picked).size !== 3) {
            throw new Error('Expected 3 distinct videos in cycle 1, got ' + JSON.stringify(picked));
        }
        const r4 = hook.selectNextVideoFromList(files, st, detRand);
        if (!r4.success || !r4.cycle_reset || r4.video_path === picked[2]) {
            throw new Error('Expected cycle reset avoiding last video, got ' + JSON.stringify(r4));
        }

        // 2. findTargetMediaSource
        if (typeof hook.findTargetMediaSource !== 'function') {
            throw new Error('Expected findTargetMediaSource to be exported');
        }
        const scenes = {
            scene_1: {
                data: {
                    img1: { id: 'img1', name: 'Image', type: 'image', visible: true, payload: { file: 'C:\\overlay.png' } },
                    cam1: { id: 'cam1', name: 'Camera', type: 'camera', visible: true, payload: { visible: true } },
                    vid1: { id: 'vid1', name: 'Video Nen', type: 'media', visible: false, payload: { visible: false, file: 'D:\\a.mp4' } },
                    vid2: { id: 'vid2', name: 'Video Chinh', type: 'media', visible: true, payload: { visible: true, file: 'D:\\b.mp4' } }
                }
            }
        };
        const autoTarget = hook.findTargetMediaSource(scenes, 'scene_1', '');
        if (!autoTarget || autoTarget.id !== 'vid2') {
            throw new Error('Expected visible media source vid2 (MUST ignore Image source with payload.file), got ' + JSON.stringify(autoTarget));
        }
        const namedTarget = hook.findTargetMediaSource(scenes, 'scene_1', 'video nen');
        if (!namedTarget || namedTarget.id !== 'vid1') {
            throw new Error('Expected case-insensitive named match vid1, got ' + JSON.stringify(namedTarget));
        }

        // 3. AutoRestartEngine schedules requestSwitchVideoFn during cooldown when enabled and cancels cleanly
        let switchCalls = 0;
        const engine = new hook.AutoRestartEngine({
            config: { enabled: true, cooldown_min_sec: 5, video_rotation_enabled: true },
            isLiveFn: () => true,
            stopLiveFn: () => {},
            startLiveFn: () => {},
            requestSwitchVideoFn: () => { switchCalls++; },
            videoSwitchDelayMs: 30,
            onStateChange: () => {}
        });
        engine.state = 'LIVE';
        engine.liveStartedAt = Date.now() - 120000;
        engine.triggerRestriction('Test video switch', true);
        setTimeout(() => {
            if (switchCalls !== 1) {
                throw new Error('Expected requestSwitchVideoFn to run once during cooldown, got ' + switchCalls);
            }
            engine.setVideoSwitchResult('v2.mp4', '');
            const snap = engine.getStateSnapshot();
            if (snap.current_video_name !== 'v2.mp4') {
                throw new Error('Expected current_video_name=v2.mp4 in snapshot, got ' + JSON.stringify(snap));
            }
            engine.cancelCooldown();
            console.log('VIDEO_ROTATION_JS_PASSED');
        }, 80);
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn("VIDEO_ROTATION_JS_PASSED", res.stdout, f"Video rotation JS test failed: {res.stderr}\n{res.stdout}")

    def test_module2_auto_chat_engine_and_human_typing(self):
        script = r"""
        const hook = require('./hook/auto_restart_hook.js');

        // 1. computeHumanTypingDelayMs scales with text length & clamps to [600, 7000]
        if (typeof hook.computeHumanTypingDelayMs !== 'function') {
            throw new Error('Expected computeHumanTypingDelayMs to be exported');
        }
        const shortDelay = hook.computeHumanTypingDelayMs('Hi', () => 0.5);
        const longDelay = hook.computeHumanTypingDelayMs('Chào cả nhà, thả tim và follow kênh giúp mình với nhé!', () => 0.5);
        const hugeDelay = hook.computeHumanTypingDelayMs('x'.repeat(500), () => 0.9);
        if (!(shortDelay >= 600 && longDelay > shortDelay && hugeDelay <= 7000)) {
            throw new Error(`Invalid typing delays: short=${shortDelay}, long=${longDelay}, huge=${hugeDelay}`);
        }

        // 2. pickNextChatMessage shuffle-bag without immediate repeat
        if (typeof hook.pickNextChatMessage !== 'function') {
            throw new Error('Expected pickNextChatMessage to be exported');
        }
        const msgs = ['Cau 1', 'Cau 2', 'Cau 3'];
        let used = [];
        let last = '';
        const picked = [];
        let seq = 0;
        const detRand = () => { seq++; return (seq * 0.41) % 1; };
        for (let i = 0; i < 3; i++) {
            const r = hook.pickNextChatMessage(msgs, used, last, detRand);
            picked.push(r.text);
            used = r.nextUsed;
            last = r.text;
        }
        if (new Set(picked).size !== 3) {
            throw new Error('Expected 3 distinct messages in cycle 1, got ' + JSON.stringify(picked));
        }
        const r4 = hook.pickNextChatMessage(msgs, used, last, detRand);
        if (r4.text === picked[2]) {
            throw new Error('Cycle 2 must not immediately repeat last message of cycle 1');
        }

        // 3. AutoChatEngine: greets on LIVE start, schedules periodic comments, aborts on stop
        if (typeof hook.AutoChatEngine !== 'function') {
            throw new Error('Expected AutoChatEngine to be exported');
        }
        const sentLog = [];
        const chatEngine = new hook.AutoChatEngine({
            config: {
                auto_chat_enabled: true,
                auto_chat_greeting_enabled: true,
                auto_chat_greetings: ['Hi', 'Hello'],
                auto_chat_interval_min_sec: 120,
                auto_chat_interval_max_sec: 360,
                auto_chat_messages: ['Thả tim giúp mình nha', 'Follow kênh nhé'],
                auto_chat_human_typing: true
            },
            greetingDelayOverrideMs: 25,
            periodicDelayOverrideMs: 40,
            sendChatFn: async (text, meta) => {
                sentLog.push({ text, kind: meta.kind, aborted: meta.abortSignal.aborted });
                return { success: true };
            }
        });

        chatEngine.onLiveStateChange(true);
        setTimeout(() => {
            if (sentLog.length < 2) {
                throw new Error('Expected greeting + at least 1 periodic comment, got ' + JSON.stringify(sentLog));
            }
            if (sentLog[0].kind !== 'greeting' || !['Hi', 'Hello'].includes(sentLog[0].text)) {
                throw new Error('Expected first message to be Hi/Hello greeting, got ' + JSON.stringify(sentLog[0]));
            }
            if (sentLog[1].kind !== 'periodic') {
                throw new Error('Expected second message to be periodic comment, got ' + JSON.stringify(sentLog[1]));
            }
            const countBeforeStop = sentLog.length;
            chatEngine.onLiveStateChange(false);
            const snapAfterStop = chatEngine.getSnapshot();
            if (snapAfterStop.next_chat_at_ts !== 0) {
                throw new Error('Expected next_chat_at_ts === 0 after LIVE stops');
            }
            setTimeout(() => {
                if (sentLog.length !== countBeforeStop) {
                    throw new Error('Expected NO messages sent after LIVE stopped');
                }
                console.log('AUTO_CHAT_JS_PASSED');
            }, 90);
        }, 120);
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn("AUTO_CHAT_JS_PASSED", res.stdout, f"AutoChat JS test failed: {res.stderr}\n{res.stdout}")

    def test_periodic_40min_live_video_switch_without_stopping_live(self):
        script = r"""
        const hook = require('./hook/auto_restart_hook.js');

        let switchCalls = 0;
        let stopCalls = 0;
        const engine = new hook.AutoRestartEngine({
            config: {
                enabled: true,
                video_rotation_enabled: false,
                video_periodic_switch_enabled: true,
                video_periodic_interval_min: 40
            },
            isLiveFn: () => engine._mockLive,
            stopLiveFn: () => { stopCalls++; },
            startLiveFn: () => {},
            requestSwitchVideoFn: () => { switchCalls++; },
            periodicVideoIntervalOverrideMs: 45,
            onStateChange: () => {}
        });

        engine._mockLive = true;
        engine.syncLiveStatus(true);
        const snapLive = engine.getStateSnapshot();
        if (!snapLive.next_video_switch_at_ts || snapLive.next_video_switch_at_ts <= 0) {
            throw new Error('Expected next_video_switch_at_ts > 0 while LIVE with periodic switch enabled');
        }

        setTimeout(() => {
            if (switchCalls < 2) {
                throw new Error('Expected at least 2 periodic video switches while LIVE, got ' + switchCalls);
            }
            if (stopCalls !== 0) {
                throw new Error('Periodic video switch must NOT stop LIVE, got stopCalls=' + stopCalls);
            }
            if (engine.state !== 'LIVE') {
                throw new Error('Expected engine to remain LIVE, got ' + engine.state);
            }

            // Stopping LIVE must cancel periodic switch timer immediately
            const countBeforeStop = switchCalls;
            engine._mockLive = false;
            engine.syncLiveStatus(false);
            if (engine.getStateSnapshot().next_video_switch_at_ts !== 0) {
                throw new Error('Expected next_video_switch_at_ts === 0 after LIVE stops');
            }
            setTimeout(() => {
                if (switchCalls !== countBeforeStop) {
                    throw new Error('Expected no periodic video switches after LIVE stops');
                }
                console.log('PERIODIC_VIDEO_SWITCH_PASSED');
            }, 90);
        }, 125);
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn("PERIODIC_VIDEO_SWITCH_PASSED", res.stdout, f"Periodic video switch JS test failed: {res.stderr}\n{res.stdout}")

    def test_disable_allow_gifts_before_start_live_and_in_idle(self):
        script = r"""
        const fs = require('fs');
        const hook = require('./hook/auto_restart_hook.js');

        const events = [];
        const engine = new hook.AutoRestartEngine({
            config: {
                enabled: true,
                cooldown_min_sec: 5,
                disable_allow_gifts_before_live: true
            },
            isLiveFn: () => false,
            stopLiveFn: () => { events.push('STOP'); },
            startLiveFn: () => { events.push('START'); },
            disableAllowGiftsFn: () => { events.push('DISABLE_GIFTS'); },
            onStateChange: () => {}
        });

        // 1. Directly execute start live -> MUST call disableAllowGiftsFn BEFORE startLiveFn!
        engine._executeStartLive(true);
        engine.cancelCooldown();
        const dIdx = events.indexOf('DISABLE_GIFTS');
        const sIdx = events.indexOf('START');
        if (dIdx === -1 || sIdx === -1 || dIdx > sIdx) {
            throw new Error('Expected DISABLE_GIFTS before START, got ' + JSON.stringify(events));
        }

        // 2. When disabled in config -> must NOT call disableAllowGiftsFn
        const eventsOff = [];
        const engineOff = new hook.AutoRestartEngine({
            config: {
                enabled: true,
                disable_allow_gifts_before_live: false
            },
            isLiveFn: () => false,
            startLiveFn: () => { eventsOff.push('START'); },
            disableAllowGiftsFn: () => { eventsOff.push('DISABLE_GIFTS'); },
            onStateChange: () => {}
        });
        engineOff._executeStartLive(true);
        engineOff.cancelCooldown();
        if (eventsOff.includes('DISABLE_GIFTS')) {
            throw new Error('Expected DISABLE_GIFTS not called when disabled, got ' + JSON.stringify(eventsOff));
        }

        // 3. Verify Main World uses service.room.updateGiftAuth(2)
        const src = require('./hook/auto_restart_hook.js').readFullHookSource();
        if (!src.includes('updateGiftAuth(2)')) {
            throw new Error('Expected hook Main World to call updateGiftAuth(2)');
        }

        // 4. Verify enableAutoPostFn runs before START when enabled and skips when disabled
        const evAutoPost = [];
        const engAP = new hook.AutoRestartEngine({
            config: { enabled: true, enable_auto_post_before_live: true },
            isLiveFn: () => false,
            startLiveFn: () => { evAutoPost.push('START'); },
            enableAutoPostFn: () => { evAutoPost.push('ENABLE_AUTO_POST'); },
            onStateChange: () => {}
        });
        engAP._executeStartLive(true);
        engAP.cancelCooldown();
        if (evAutoPost.indexOf('ENABLE_AUTO_POST') === -1 || evAutoPost.indexOf('ENABLE_AUTO_POST') > evAutoPost.indexOf('START')) {
            throw new Error('Expected ENABLE_AUTO_POST before START, got ' + JSON.stringify(evAutoPost));
        }

        const evAutoPostOff = [];
        const engAPOff = new hook.AutoRestartEngine({
            config: { enabled: true, enable_auto_post_before_live: false },
            isLiveFn: () => false,
            startLiveFn: () => { evAutoPostOff.push('START'); },
            enableAutoPostFn: () => { evAutoPostOff.push('ENABLE_AUTO_POST'); },
            onStateChange: () => {}
        });
        engAPOff._executeStartLive(true);
        engAPOff.cancelCooldown();
        if (evAutoPostOff.includes('ENABLE_AUTO_POST')) {
            throw new Error('Expected ENABLE_AUTO_POST skipped when disabled, got ' + JSON.stringify(evAutoPostOff));
        }

        if (!src.includes('updateAutoPost(true)')) {
            throw new Error('Expected hook Main World to call updateAutoPost(true)');
        }

        console.log('DISABLE_ALLOW_GIFTS_JS_PASSED');
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn("DISABLE_ALLOW_GIFTS_JS_PASSED", res.stdout, f"Allow Gifts JS test failed: {res.stderr}\n{res.stdout}")

    def test_video_switch_uses_replace_source_and_chat_echoes_to_studio_im(self):
        script = r"""
        const fs = require('fs');
        const src = require('./hook/auto_restart_hook.js').readFullHookSource();

        // 1. Video switch MUST call svc.source.replaceSource(..., { recordHistory: false }) because
        //    TikTok LIVE Studio's MediaVisual.update() ignores payload.file and only replaceSource() reloads MediaSDK.
        if (!src.includes('svc.source.replaceSource')) {
            throw new Error('Expected switchMediaSourceVideo to call svc.source.replaceSource');
        }
        if (!src.includes('recordHistory: false')) {
            throw new Error('Expected replaceSource to pass { recordHistory: false } options object');
        }

        // 2. After /webcast/room/chat/ returns status_code === 0, hook MUST dispatch svc.im.sendChatMessage
        //    so the comment appears in TikTok LIVE Studio Chat panel and liveChatFloat window!
        if (!src.includes('svc.im.sendChatMessage')) {
            throw new Error('Expected sendLiveChatMessage to echo sent comment to svc.im.sendChatMessage');
        }
        if (!src.includes('WebcastChatMessage')) {
            throw new Error('Expected local ChatMsg payload to include WebcastChatMessage method');
        }

        console.log('VIDEO_REPLACE_AND_CHAT_IM_PASSED');
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn(
            "VIDEO_REPLACE_AND_CHAT_IM_PASSED",
            res.stdout,
            f"Regression test failed: {res.stderr}\n{res.stdout}",
        )

    def test_dom_grace_period_blocks_stale_dom_triggers_and_hook_harvests_live_comments(self):
        script = r"""
        const fs = require('fs');
        const hook = require('./hook/auto_restart_hook.js');

        let stops = 0;
        const engine = new hook.AutoRestartEngine({
            config: { enabled: true, cooldown_min_sec: 5, dom_grace_sec: 20 },
            isLiveFn: () => true,
            stopLiveFn: () => { stops++; },
            startLiveFn: () => {},
            domGraceOverrideMs: 80,
            onStateChange: () => {}
        });

        // Transition into LIVE -> starts 20s (80ms in test) DOM grace window
        engine.syncLiveStatus(true);

        // 1. Stale DOM violation right after going LIVE MUST be ignored
        const domBlocked = engine.triggerRestriction('restriction_text:reproduced content', false, { source: 'dom' });
        if (domBlocked !== false || stops !== 0 || engine.state !== 'LIVE') {
            throw new Error(`Expected DOM trigger to be ignored during grace window, got ret=${domBlocked}, stops=${stops}, state=${engine.state}`);
        }

        // 2. Real-time Layer 1 perception trigger MUST NOT be blocked by DOM grace
        const engineL1 = new hook.AutoRestartEngine({
            config: { enabled: true, cooldown_min_sec: 5, dom_grace_sec: 20 },
            isLiveFn: () => true,
            stopLiveFn: () => {},
            startLiveFn: () => {},
            domGraceOverrideMs: 5000,
            onStateChange: () => {}
        });
        engineL1.syncLiveStatus(true);
        const l1Allowed = engineL1.triggerRestriction('punishTypeId_3_room_nr', false, { source: 'perception' });
        engineL1.cancelCooldown();
        if (l1Allowed !== true) {
            throw new Error('Expected Layer 1 perception trigger to work immediately even during DOM grace');
        }

        // 3. After DOM grace window expires, DOM trigger works normally
        setTimeout(() => {
            const domAfter = engine.triggerRestriction('restriction_text:reproduced content', false, { source: 'dom' });
            engine.cancelCooldown();
            if (domAfter !== true || stops !== 1) {
                throw new Error(`Expected DOM trigger to fire after grace window, got ret=${domAfter}, stops=${stops}`);
            }

            // 4. Verify Main World harvests live comments & supports ADD_MARQUEE_SOURCE
            const src = require('./hook/auto_restart_hook.js').readFullHookSource();
            if (!src.includes('getRollingOriginMessage')) {
                throw new Error('Expected hook to harvest live comments via getRollingOriginMessage');
            }
            if (!src.includes('WRITE_LIVE_COMMENTS')) {
                throw new Error('Expected hook preload IPC to persist live_comments.json via WRITE_LIVE_COMMENTS');
            }
            if (!src.includes('ADD_MARQUEE_SOURCE')) {
                throw new Error('Expected hook to handle ADD_MARQUEE_SOURCE command');
            }
            console.log('DOM_GRACE_AND_MARQUEE_HOOK_PASSED');
        }, 120);
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn(
            "DOM_GRACE_AND_MARQUEE_HOOK_PASSED",
            res.stdout,
            f"DOM grace & marquee hook test failed: {res.stderr}\n{res.stdout}",
        )

    def test_stale_modal_dismissal_and_dedup_prevents_3x_circuit_breaker(self):
        script = r"""
        const hook = require('./hook/auto_restart_hook.js');

        if (typeof hook.dismissBlockingDialogsInDoc !== 'function') {
            throw new Error('Expected dismissBlockingDialogsInDoc to be exported');
        }
        if (typeof hook.createDomViolationScanner !== 'function') {
            throw new Error('Expected createDomViolationScanner to be exported');
        }

        // 1. Mock TikTok LIVE Studio modal (lowercase modal class + role="dialog") with Appeal & OK buttons
        let appealClicks = 0;
        let okClicks = 0;
        const appealBtn = {
            textContent: 'Appeal',
            innerText: '', // Simulate minimized window where innerText can be empty!
            click() { appealClicks++; }
        };
        const okBtn = {
            textContent: 'OK',
            innerText: '',
            click() { okClicks++; }
        };
        const staleModalNode = {
            textContent: 'LIVE visibility restricted. Your LIVE is not eligible for recommendation due to reproduced content.',
            innerText: '',
            querySelectorAll(sel) {
                if (sel.includes('button')) return [appealBtn, okBtn];
                return [];
            }
        };
        const mockDoc = {
            querySelectorAll(sel) {
                if (sel.includes('dialog') || sel.includes('modal') || sel.includes('Modal') || sel.includes('Dialog')) {
                    return [staleModalNode];
                }
                return [];
            }
        };

        const clicked = hook.dismissBlockingDialogsInDoc(mockDoc);
        if (clicked !== 1 || okClicks !== 1 || appealClicks !== 0) {
            throw new Error(`Expected ONLY OK button clicked once (not Appeal), got clicked=${clicked}, ok=${okClicks}, appeal=${appealClicks}`);
        }

        // 2. Stale DOM node that stays mounted MUST NOT re-trigger on subsequent scans or after markExistingAsStale
        const triggers = [];
        const scanner = hook.createDomViolationScanner(
            (txt) => hook.classifyDomText(txt, 'strict_restriction'),
            (r) => triggers.push('FATAL:' + r),
            (r) => triggers.push('RESTART:' + r)
        );

        // First scan catches a fresh modal once
        scanner.scan(mockDoc);
        // Second and third scans on the EXACT same still-open modal MUST NOT re-trigger!
        scanner.scan(mockDoc);
        scanner.scan(mockDoc);
        if (triggers.length !== 1) {
            throw new Error(`Expected stale modal to trigger at most ONCE, got ${triggers.length}: ${JSON.stringify(triggers)}`);
        }

        // A brand-new modal node created before LIVE starts, marked stale on LIVE start, MUST NOT trigger at all!
        const preExistingModal = {
            textContent: 'Your LIVE has been restricted due to reproduced content.',
            innerText: ''
        };
        const docWithPreExisting = {
            querySelectorAll() { return [preExistingModal]; }
        };
        const triggers2 = [];
        const scanner2 = hook.createDomViolationScanner(
            (txt) => hook.classifyDomText(txt, 'strict_restriction'),
            (r) => triggers2.push('FATAL:' + r),
            (r) => triggers2.push('RESTART:' + r)
        );
        scanner2.markExistingAsStale(docWithPreExisting);
        scanner2.scan(docWithPreExisting);
        if (triggers2.length !== 0) {
            throw new Error(`Expected pre-existing stale modal marked on LIVE start to be ignored, got ${JSON.stringify(triggers2)}`);
        }

        console.log('STALE_MODAL_DEDUP_AND_DISMISS_PASSED');
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn(
            "STALE_MODAL_DEDUP_AND_DISMISS_PASSED",
            res.stdout,
            f"Stale modal dedup/dismiss test failed: {res.stderr}\n{res.stdout}",
        )

    def test_scheduled_safe_restart_30_40_min_random_and_bypasses_circuit_breaker(self):
        script = r"""
        const hook = require('./hook/auto_restart_hook.js');

        let stops = 0;
        let starts = 0;
        let videoSwitches = 0;
        const events = [];
        const engine = new hook.AutoRestartEngine({
            config: {
                enabled: true,
                cooldown_min_sec: 1,
                max_restarts_per_hour: 1, // Tight breaker: MUST NOT trip on planned scheduled restarts!
                video_rotation_enabled: true,
                scheduled_restart_enabled: true,
                scheduled_restart_min_min: 30,
                scheduled_restart_max_min: 40
            },
            isLiveFn: () => engine._mockLive,
            stopLiveFn: () => { stops++; engine._mockLive = false; },
            startLiveFn: () => { starts++; engine._mockLive = true; engine.syncLiveStatus(true); },
            requestSwitchVideoFn: () => { videoSwitches++; },
            videoSwitchDelayMs: 15,
            scheduledRestartOverrideMs: 55,
            onStateChange: () => {},
            onLogEvent: (t, m) => { events.push({ t, m }); }
        });

        // 1. Verify real random interval calculation falls strictly inside [30m, 40m]
        const engRange = new hook.AutoRestartEngine({
            config: { scheduled_restart_enabled: true, scheduled_restart_min_min: 30, scheduled_restart_max_min: 40 }
        });
        const msLow = engRange._computeScheduledRestartDelayMs(() => 0.0);
        const msMid = engRange._computeScheduledRestartDelayMs(() => 0.5);
        const msHigh = engRange._computeScheduledRestartDelayMs(() => 0.9999);
        if (msLow !== 30 * 60 * 1000 || msMid < 34 * 60 * 1000 || msMid > 36 * 60 * 1000 || msHigh > 40 * 60 * 1000 || msHigh < 39 * 60 * 1000) {
            throw new Error(`Invalid scheduled delay range: low=${msLow}, mid=${msMid}, high=${msHigh}`);
        }

        // 2. Enter LIVE -> next_scheduled_restart_at_ts must be armed
        engine._mockLive = true;
        engine.syncLiveStatus(true);
        const snapLive = engine.getStateSnapshot();
        if (!snapLive.next_scheduled_restart_at_ts || snapLive.next_scheduled_restart_at_ts <= 0) {
            throw new Error('Expected next_scheduled_restart_at_ts > 0 when LIVE with scheduled_restart_enabled');
        }

        // 3. Wait for scheduled restart to trigger stop -> cooldown -> video switch -> without tripping breaker!
        setTimeout(() => {
            if (stops !== 1) {
                throw new Error('Expected 1 planned stop from scheduled restart, got ' + stops);
            }
            if (engine.state === 'PAUSED_BREAKER' || engine.state === 'PAUSED_FATAL') {
                throw new Error('Scheduled restart MUST NOT trip circuit breaker, got ' + engine.state);
            }
            if (!events.some((e) => e.t === 'SCHEDULED_RESTART')) {
                throw new Error('Expected SCHEDULED_RESTART log event, got ' + JSON.stringify(events));
            }
            const snapCd = engine.getStateSnapshot();
            if (snapCd.restarts_last_hour !== 0) {
                throw new Error('Scheduled restart must NOT consume violation circuit breaker quota, got restarts_last_hour=' + snapCd.restarts_last_hour);
            }
            engine.cancelCooldown();

            // 4. Manual stop clears scheduled timer cleanly
            engine._mockLive = true;
            engine.syncLiveStatus(true);
            engine._mockLive = false;
            engine.syncLiveStatus(false);
            if (engine.getStateSnapshot().next_scheduled_restart_at_ts !== 0) {
                throw new Error('Expected next_scheduled_restart_at_ts === 0 after manual stop');
            }

            console.log('SCHEDULED_SAFE_RESTART_JS_PASSED');
        }, 120);
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn(
            "SCHEDULED_SAFE_RESTART_JS_PASSED",
            res.stdout,
            f"Scheduled safe restart JS test failed: {res.stderr}\n{res.stdout}",
        )

    def test_title_rotation_shuffle_bag_and_cooldown_hook(self):
        script = r"""
        const fs = require('fs');
        const hook = require('./hook/auto_restart_hook.js');

        if (typeof hook.pickNextLiveTitle !== 'function') {
            throw new Error('Expected pickNextLiveTitle to be exported');
        }

        // 1. Shuffle-Bag non-repeating + cycle reset avoids immediate repeat
        const pool = ['Title 1', 'Title 2', 'Title 3'];
        let used = [];
        let last = '';
        const picked = [];
        let seq = 0;
        const detRand = () => { seq++; return (seq * 0.37) % 1; };
        for (let i = 0; i < 3; i++) {
            const r = hook.pickNextLiveTitle(pool, used, last, detRand);
            if (!r.title || picked.includes(r.title)) {
                throw new Error('Duplicate or empty title in cycle 1: ' + JSON.stringify(r));
            }
            picked.push(r.title);
            used = r.nextUsed;
            last = r.title;
        }
        const r4 = hook.pickNextLiveTitle(pool, used, last, detRand);
        if (!r4.cycleReset || r4.title === picked[2]) {
            throw new Error('Cycle 2 must reset and avoid immediate back-to-back repeat: ' + JSON.stringify(r4));
        }

        // 2. AutoRestartEngine invokes requestSwitchTitleFn during cooldown when enabled
        let titleCalls = 0;
        const engine = new hook.AutoRestartEngine({
            config: { enabled: true, cooldown_min_sec: 5, title_rotation_enabled: true },
            isLiveFn: () => true,
            stopLiveFn: () => {},
            startLiveFn: () => {},
            requestSwitchTitleFn: () => { titleCalls++; },
            videoSwitchDelayMs: 25,
            onStateChange: () => {}
        });
        engine.state = 'LIVE';
        engine.triggerScheduledRestart(35);

        setTimeout(() => {
            engine.cancelCooldown();
            if (titleCalls !== 1) {
                throw new Error('Expected requestSwitchTitleFn to be called once during cooldown, got ' + titleCalls);
            }
            const src = require('./hook/auto_restart_hook.js').readFullHookSource();
            if (!src.includes('updateLiveSetting({ title:')) {
                throw new Error('Expected Main World to call svc.room.updateLiveSetting({ title: ... })');
            }
            if (!src.includes('SWITCH_TITLE')) {
                throw new Error('Expected Main World to handle SWITCH_TITLE command');
            }
            if (!src.includes('REQUEST_NEXT_TITLE')) {
                throw new Error('Expected Preload/Main World IPC REQUEST_NEXT_TITLE');
            }
            console.log('TITLE_ROTATION_JS_PASSED');
        }, 70);
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn(
            "TITLE_ROTATION_JS_PASSED",
            res.stdout,
            f"Title rotation JS test failed: {res.stderr}\n{res.stdout}",
        )

    def test_marquee_unhide_reload_and_live_access_suspended_fatal(self):
        script = r"""
        const fs = require('fs');
        const hook = require('./hook/auto_restart_hook.js');

        // 1. "LIVE access suspended" (exact screen text without "has been") MUST classify as FATAL
        const res = hook.classifyDomText(
            'LIVE access suspended. You can go LIVE and join a LIVE as a guest starting from November 30, 2026 19:27.',
            'strict_restriction'
        );
        if (!res || res.category !== 'FATAL') {
            throw new Error('Expected LIVE access suspended to classify as FATAL, got ' + JSON.stringify(res));
        }

        // 2. addOrUpdateMarqueeBrowserSource MUST unhide (toggleVisible) and reload BrowserSource
        const src = require('./hook/auto_restart_hook.js').readFullHookSource();
        if (!src.includes('toggleVisible') || !src.includes('reloadBrowserWin')) {
            throw new Error('Expected addOrUpdateMarqueeBrowserSource to unhide via toggleVisible and reload via reloadBrowserWin');
        }
        if (!src.includes('isBanned')) {
            throw new Error('Expected heartbeat loop to check svc.room.isBanned for LIVE access suspended');
        }
        console.log('MARQUEE_RELOAD_AND_SUSPENDED_PASSED');
        """
        res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertIn(
            "MARQUEE_RELOAD_AND_SUSPENDED_PASSED",
            res.stdout,
            f"Test failed: {res.stderr}\n{res.stdout}",
        )


    def test_v3_multi_profile_ipc_routing_and_hook_version(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const path = require('path');
        const core = require(process.argv[1]);

        assert.strictEqual(core.HOOK_VERSION, '3.0.0');
        assert.strictEqual(typeof core.resolveIpcDirFromEnvAndArgv, 'function');

        const envRes = core.resolveIpcDirFromEnvAndArgv(
          { TT_AUTO_RESTART_IPC_DIR: 'C:\\tmp\\p1\\auto_restart' },
          [],
          path
        );
        assert.strictEqual(envRes, 'C:\\tmp\\p1\\auto_restart');

        const argvRes = core.resolveIpcDirFromEnvAndArgv(
          {},
          ['--user-data-dir=C:\\tmp\\p2\\user_data'],
          path
        );
        assert.strictEqual(argvRes, path.join('C:\\tmp\\p2\\user_data', 'auto_restart'));
        console.log('V3_HOOK_OK');
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("V3_HOOK_OK", res.stdout)

        src = "\n".join(
            (hook_js.parent / f).read_text(encoding="utf-8")
            for f in ("hook_core.js", "main_world.js", "auto_restart_hook.js")
        )
        for marker in (
            "captcha_window_alert.json",
            "scanDomForCaptcha",
            "setStudioHotkeysDisabled",
            "readChannelInfo",
            "readLiveStats",
            "DISABLE_HOTKEYS",
            "PAUSE_CAPTCHA",
        ):
            self.assertIn(marker, src)

    def test_main_world_isolated_vm_boot_and_commands_e2e(self):
        """Execute serialized createCoreModule + mainWorldScript in an isolated VM context (no preload closure)."""
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const vm = require('vm');
        const src = require(process.argv[1]).readFullHookSource();

        // 1. Verify createCoreModule.toString() runs in an isolated VM with NO outer closure (catches ReferenceError: HOOK_VERSION!)
        const coreMatch = src.match(/function createCoreModule\(\)[\s\S]*?\n\}\n/);
        assert(coreMatch, 'Could not extract createCoreModule');
        const isolatedCoreFn = vm.runInNewContext('(' + coreMatch[0] + ')');
        const isolatedCore = isolatedCoreFn();
        assert.strictEqual(isolatedCore.HOOK_VERSION, '3.0.0');

        // 2. Build the exact mainWorldScript string the same way preload does, and execute it in a fresh isolated VM
        const mainWorldBody = require(process.argv[1]).buildMainWorldScript();

        const posted = [];
        const messageListeners = [];
        let replacedArgs = null;
        let titleArgs = null;
        let hotkeysFlag = null;

        const mockService = {
          source: {
            sceneSource: {
              getSnapshot: () => ({
                scene_1: {
                  data: {
                    vid_1: { id: 'vid_1', name: 'Video', type: 'media', payload: { file: 'C:\\old.mp4', seek: 0 } }
                  }
                }
              })
            },
            currentScene: { getSnapshot: () => 'scene_1' },
            updateSource: async () => ({ result: true }),
            replaceSource: async (id, spec, opts) => {
              replacedArgs = { id, spec, opts };
              return { result: true };
            },
            addSource: async () => ({ result: true })
          },
          room: {
            updateLiveSetting: async (obj) => { titleArgs = obj; return { result: true }; },
            isBanned: { getSnapshot: () => false }
          },
          streamSetting: {
            setDisableHotkeys: (flag) => { hotkeysFlag = flag; }
          },
          user: {
            anchorInfo: {
              getSnapshot: () => ({ id_str: '999', display_id: 'demo_channel', nickname: 'Demo Host' })
            }
          }
        };

        // Expose service ONLY via webpack probe (not window.service) to verify resolveStudioService() works everywhere
        const webpackChunks = [];
        webpackChunks.push = function(chunk) {
          if (chunk && typeof chunk[2] === 'function') {
            chunk[2]({ c: { 1: { exports: { default: mockService } } } });
          }
          return Array.prototype.push.call(this, chunk);
        };

        const intervals = [];
        const timeouts = [];
        const ctx = vm.createContext({
          console,
          Date,
          Math,
          JSON,
          String,
          Number,
          Boolean,
          Array,
          Object,
          Set,
          Map,
          WeakSet,
          RegExp,
          Promise,
          Error,
          Function,
          encodeURIComponent,
          setInterval: (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; },
          clearInterval: () => {},
          setTimeout: (fn, ms) => { timeouts.push({ fn, ms }); return timeouts.length; },
          clearTimeout: () => {},
          location: { href: 'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.41.2/resources/app/html/main/index.html' },
          document: {
            body: { appendChild: () => {} },
            getElementById: () => null,
            createElement: () => ({ style: {}, addEventListener: () => {} }),
            querySelector: () => null,
            querySelectorAll: () => []
          },
          MutationObserver: class { observe() {} disconnect() {} },
          webpackChunk_ttfe_tiktok_live_studio: webpackChunks,
          window: null,
          globalThis: null
        });
        ctx.window = ctx;
        ctx.globalThis = ctx;
        ctx.postMessage = (msg) => { posted.push(msg); };
        ctx.addEventListener = (ev, fn) => { if (ev === 'message') messageListeners.push(fn); };

        // Execute Main World script!
        vm.runInContext(mainWorldBody, ctx);
        assert.strictEqual(ctx.__TT_AUTO_RESTART_INSTALLED__, true, 'Main World failed to install');

        // Run commands through message listener
        for (const fn of messageListeners) {
          fn({
            data: {
              __source: 'TT_AUTO_RESTART_PRELOAD',
              type: 'EXEC_COMMAND',
              payload: { cmd: 'SWITCH_VIDEO', video_path: 'D:\\live\\new.mp4', video_name: 'new.mp4', played_count: 1, total_count: 5 }
            }
          });
          fn({
            data: {
              __source: 'TT_AUTO_RESTART_PRELOAD',
              type: 'EXEC_COMMAND',
              payload: { cmd: 'SWITCH_TITLE', title: 'Fresh Title', played_count: 1, total_count: 3 }
            }
          });
          fn({
            data: {
              __source: 'TT_AUTO_RESTART_PRELOAD',
              type: 'EXEC_COMMAND',
              payload: { cmd: 'DISABLE_HOTKEYS' }
            }
          });
        }

        // Trigger the 1500ms heartbeat interval to verify channel_info from svc.user.anchorInfo
        const hb = intervals.find((x) => x.ms === 1500);
        assert(hb, 'Heartbeat interval not registered');
        hb.fn();

        Promise.resolve().then(() => new Promise((r) => setTimeout(r, 30))).then(() => {
          assert(replacedArgs && replacedArgs.id === 'vid_1', 'Expected replaceSource to be called on vid_1');
          assert.strictEqual(replacedArgs.spec.payload.file, 'D:\\live\\new.mp4');
          assert(titleArgs && titleArgs.title === 'Fresh Title', 'Expected updateLiveSetting to be called');
          assert.strictEqual(hotkeysFlag, true, 'Expected setDisableHotkeys(true) via resolveStudioService()');
          const stateMsg = posted.find((m) => m && m.type === 'WRITE_STATE' && m.payload && m.payload.channel_info);
          assert(stateMsg, 'Expected WRITE_STATE with channel_info');
          assert.strictEqual(stateMsg.payload.channel_info.unique_id, 'demo_channel');
          assert.strictEqual(stateMsg.payload.channel_info.nickname, 'Demo Host');
          console.log('MAIN_WORLD_ISOLATED_E2E_OK');
        }).catch((err) => {
          console.error(err);
          process.exit(1);
        });
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("MAIN_WORLD_ISOLATED_E2E_OK", res.stdout)

    def test_manual_start_and_stop_live_commands(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const core = require(process.argv[1]);

        let live = false;
        let startCalls = 0;
        let stopCalls = 0;
        let giftCalls = 0;
        let postCalls = 0;
        const events = [];

        const engine = new core.AutoRestartEngine({
            config: {
                enabled: true,
                disable_allow_gifts_before_live: true,
                enable_auto_post_before_live: true
            },
            isLiveFn: () => live,
            startLiveFn: () => { startCalls++; live = true; },
            stopLiveFn: () => { stopCalls++; live = false; },
            disableAllowGiftsFn: () => { giftCalls++; },
            enableAutoPostFn: () => { postCalls++; },
            onLogEvent: (t, m) => events.push({ t, m }),
            onStateChange: () => {}
        });

        // Manual start from PAUSED_GOAL should unlock, apply pre-LIVE settings, and start stream
        engine.state = 'PAUSED_GOAL';
        const started = engine.manualStartLive();
        assert.strictEqual(started, true);
        assert.strictEqual(startCalls, 1);
        assert.strictEqual(giftCalls, 1);
        assert.strictEqual(postCalls, 1);
        assert(events.some((e) => e.t === 'MANUAL_START_LIVE'));

        // Sync LIVE then manual stop -> goes to IDLE (never restarts!)
        engine.syncLiveStatus(true);
        assert.strictEqual(engine.state, 'LIVE');
        const stopped = engine.manualStopLive();
        assert.strictEqual(stopped, true);
        assert.strictEqual(stopCalls, 1);
        assert.strictEqual(engine.state, 'IDLE');
        assert.strictEqual(engine.countdownRemaining, 0);
        assert(events.some((e) => e.t === 'MANUAL_STOP_LIVE'));

        // Verify Main World IPC command handlers exist
        const src = require(process.argv[1]).readFullHookSource();
        assert(src.includes("cmd === 'START_LIVE'"), 'Missing START_LIVE command handler');
        assert(src.includes("cmd === 'STOP_LIVE'"), 'Missing STOP_LIVE command handler');
        console.log('MANUAL_START_STOP_LIVE_OK');
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("MANUAL_START_STOP_LIVE_OK", res.stdout)

    def test_is_video_file_inside_library_and_manual_start_preloads_video(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const core = require(process.argv[1]);

        // 1. Pure path helper tests
        assert.strictEqual(typeof core.isVideoFileInsideLibrary, 'function', 'Expected isVideoFileInsideLibrary export');
        assert.strictEqual(core.isVideoFileInsideLibrary('', 'D:\\videos\\new_folder'), false);
        assert.strictEqual(core.isVideoFileInsideLibrary('D:\\videos\\old_folder\\a.mp4', 'D:\\videos\\new_folder'), false);
        assert.strictEqual(core.isVideoFileInsideLibrary('D:\\videos\\new_folder2\\a.mp4', 'D:\\videos\\new_folder'), false);
        assert.strictEqual(core.isVideoFileInsideLibrary('D:\\videos\\new_folder\\a.mp4', 'D:\\videos\\new_folder'), true);
        assert.strictEqual(core.isVideoFileInsideLibrary('d:/videos/NEW_FOLDER/sub/clip.mp4', 'D:\\videos\\new_folder\\'), true);
        assert.strictEqual(core.isVideoFileInsideLibrary('anything.mp4', ''), true);

        // 2. AutoRestartEngine.manualStartLive() preloads video before calling startLiveFn when library is set
        async function runEngineChecks() {
          const order = [];
          let live = false;
          const engine = new core.AutoRestartEngine({
            config: {
              enabled: true,
              video_library_dir: 'D:\\videos\\new_folder'
            },
            videoPreloadDelayMs: 60,
            isLiveFn: () => live,
            ensureVideoBeforeStartFn: async () => {
              order.push('ensure_start');
              await new Promise((r) => setTimeout(r, 20));
              order.push('ensure_switched');
              return { switched: true, videoName: 'clip1.mp4' };
            },
            startLiveFn: () => {
              order.push('start_live');
              live = true;
            },
            stopLiveFn: () => { live = false; },
            onStateChange: () => {},
            onLogEvent: () => {}
          });

          const ok = engine.manualStartLive();
          assert.strictEqual(ok, true);
          assert.strictEqual(engine.state, 'STARTING');
          // Must NOT have called startLiveFn synchronously before ensure completes
          assert.deepStrictEqual(order, ['ensure_start']);

          await new Promise((r) => setTimeout(r, 150));
          assert.deepStrictEqual(order, ['ensure_start', 'ensure_switched', 'start_live']);
          engine.syncLiveStatus(true);
          engine.manualStopLive();

          // 3. When user cancels/stops during pre-start video delay, startLiveFn MUST NOT fire
          let cancelledStartCalls = 0;
          const engine2 = new core.AutoRestartEngine({
            config: { enabled: true, video_library_dir: 'D:\\videos\\new_folder' },
            videoPreloadDelayMs: 120,
            isLiveFn: () => false,
            ensureVideoBeforeStartFn: async () => ({ switched: true, videoName: 'clip2.mp4' }),
            startLiveFn: () => { cancelledStartCalls += 1; },
            stopLiveFn: () => {},
            onStateChange: () => {},
            onLogEvent: () => {}
          });
          engine2.manualStartLive();
          await new Promise((r) => setTimeout(r, 30));
          engine2.manualStopLive();
          await new Promise((r) => setTimeout(r, 140));
          assert.strictEqual(cancelledStartCalls, 0, 'startLiveFn must not run after manualStopLive during settle delay');

          // 4. When current video is ALREADY valid (switched: false), startLiveFn fires immediately without settle delay
          let fastStartTs = 0;
          const t0 = Date.now();
          const engine3 = new core.AutoRestartEngine({
            config: { enabled: true, video_library_dir: 'D:\\videos\\new_folder' },
            videoPreloadDelayMs: 500,
            isLiveFn: () => false,
            ensureVideoBeforeStartFn: async () => ({ switched: false, alreadyValid: true }),
            startLiveFn: () => { fastStartTs = Date.now(); },
            stopLiveFn: () => {},
            onStateChange: () => {},
            onLogEvent: () => {}
          });
          engine3.manualStartLive();
          await new Promise((r) => setTimeout(r, 40));
          assert(fastStartTs > 0 && fastStartTs - t0 < 250, 'Expected fast start when video already valid');
          engine3.manualStopLive();

          // 5. Verify Preload & Main World wiring for ENSURE_VIDEO_FOR_LIBRARY exists in hook JS
          const src = require(process.argv[1]).readFullHookSource();
          assert(src.includes('ENSURE_VIDEO_FOR_LIBRARY'), 'Missing ENSURE_VIDEO_FOR_LIBRARY IPC message');
          assert(src.includes('ENSURE_VIDEO_RESULT'), 'Missing ENSURE_VIDEO_RESULT IPC response');
          console.log('AUTO_LOAD_VIDEO_BEFORE_LIVE_OK');
        }

        runEngineChecks().catch((err) => {
          console.error(err);
          process.exit(1);
        });
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("AUTO_LOAD_VIDEO_BEFORE_LIVE_OK", res.stdout)

    def test_manual_start_auto_exits_launch_page_to_main_studio_before_live(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const vm = require('vm');
        const core = require(process.argv[1]);

        async function runTests() {
          // 1. Engine ordering: enterMainStudioBeforeStartFn -> pre-live settings -> ensureVideoBeforeStartFn -> startLiveFn
          const order = [];
          let live = false;
          const engine = new core.AutoRestartEngine({
            config: {
              enabled: true,
              video_library_dir: 'D:\\videos\\new_folder',
              disable_allow_gifts_before_live: true,
              enable_auto_post_before_live: true
            },
            videoPreloadDelayMs: 20,
            isLiveFn: () => live,
            enterMainStudioBeforeStartFn: async () => {
              order.push('enter_main_start');
              await new Promise((r) => setTimeout(r, 20));
              order.push('enter_main_done');
              return { ok: true, entered: true };
            },
            disableAllowGiftsFn: () => { order.push('disable_gifts'); },
            enableAutoPostFn: () => { order.push('enable_auto_post'); },
            ensureVideoBeforeStartFn: async () => {
              order.push('ensure_video');
              return { switched: true, videoName: 'v1.mp4' };
            },
            startLiveFn: () => {
              order.push('start_live');
              live = true;
            },
            stopLiveFn: () => { live = false; },
            onStateChange: () => {},
            onLogEvent: () => {}
          });

          assert.strictEqual(engine.manualStartLive(), true);
          assert.deepStrictEqual(order, ['enter_main_start']);
          await new Promise((r) => setTimeout(r, 120));
          assert.deepStrictEqual(order, [
            'enter_main_start',
            'enter_main_done',
            'disable_gifts',
            'enable_auto_post',
            'ensure_video',
            'start_live'
          ]);
          engine.manualStopLive();

          // 2. If blocked by LOGIN page, abort back to IDLE and NEVER start LIVE
          let loginStartCalls = 0;
          const loginEvents = [];
          const engineLogin = new core.AutoRestartEngine({
            config: { enabled: true },
            isLiveFn: () => false,
            enterMainStudioBeforeStartFn: async () => ({ ok: false, blocked: 'LOGIN', reason: 'Chưa đăng nhập TikTok' }),
            startLiveFn: () => { loginStartCalls += 1; },
            stopLiveFn: () => {},
            onStateChange: () => {},
            onLogEvent: (t, m) => loginEvents.push({ t, m })
          });
          engineLogin.manualStartLive();
          await new Promise((r) => setTimeout(r, 40));
          assert.strictEqual(loginStartCalls, 0);
          assert.strictEqual(engineLogin.state, 'IDLE');
          assert(loginEvents.some((e) => e.t === 'START_LIVE_BLOCKED_LOGIN'));

          // 3. Cancel during enterMainStudioBeforeStartFn aborts everything cleanly
          let abortedStartCalls = 0;
          let abortedEnsureCalls = 0;
          const engineCancel = new core.AutoRestartEngine({
            config: { enabled: true, video_library_dir: 'D:\\videos' },
            isLiveFn: () => false,
            enterMainStudioBeforeStartFn: async () => {
              await new Promise((r) => setTimeout(r, 60));
              return { ok: true, entered: true };
            },
            ensureVideoBeforeStartFn: async () => { abortedEnsureCalls += 1; return { switched: false }; },
            startLiveFn: () => { abortedStartCalls += 1; },
            stopLiveFn: () => {},
            onStateChange: () => {},
            onLogEvent: () => {}
          });
          engineCancel.manualStartLive();
          await new Promise((r) => setTimeout(r, 15));
          engineCancel.manualStopLive();
          await new Promise((r) => setTimeout(r, 90));
          assert.strictEqual(abortedEnsureCalls, 0);
          assert.strictEqual(abortedStartCalls, 0);

          // 4. Isolated Main-World VM E2E: WIN_MAIN boots in LAUNCH mode -> START_LIVE publishes
          //    'intl.ttls.launch.goLiveButtonClick', waits for MAIN + main-start-live-button, then publishes MAIN_PROCESS.START_STREAM!
          const src = require(process.argv[1]).readFullHookSource();
          assert(src.includes('intl.ttls.launch.goLiveButtonClick'), 'Hook must publish TikTok launch signal');
          assert(src.includes('mainPageMode'), 'Hook must check svc.app.mainPageMode');

          const mainWorldBody = require(process.argv[1]).buildMainWorldScript();

          let pageMode = 'LAUNCH';
          let mainStartBtnMounted = false;
          const pubSignals = [];
          const pubSubCalls = [];
          const messageListeners = [];

          const mockSvc = {
            app: {
              mainPageMode: {
                get: async () => pageMode,
                getSnapshot: () => pageMode
              },
              waitForRealMainPage: async () => {
                await new Promise((r) => setTimeout(r, 20));
                return pageMode === 'MAIN' ? 'ok' : 'timeout';
              }
            },
            signal: {
              pub: (sig) => {
                pubSignals.push(sig);
                if (sig === 'intl.ttls.launch.goLiveButtonClick') {
                  setTimeout(() => {
                    pageMode = 'MAIN';
                    setTimeout(() => { mainStartBtnMounted = true; }, 25);
                  }, 15);
                }
              }
            },
            source: {
              sceneSource: { getSnapshot: () => ({}) },
              currentScene: { getSnapshot: () => 's1' },
              updateSource: async () => ({ result: true })
            },
            room: { isBanned: { getSnapshot: () => false } },
            user: { anchorInfo: { getSnapshot: () => ({ display_id: 'test_host' }) } }
          };

          const ctx = vm.createContext({
            console, Date, Math, JSON, String, Number, Boolean, Array, Object, Set, Map, WeakSet, RegExp, Promise, Error, Function,
            encodeURIComponent,
            setInterval: () => 1,
            clearInterval: () => {},
            setTimeout,
            clearTimeout,
            location: { href: 'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.41.2/resources/app/html/main/index.html' },
            document: {
              body: { appendChild: () => {} },
              getElementById: () => null,
              createElement: () => ({ style: {}, addEventListener: () => {} }),
              querySelector: (sel) => {
                if (sel === '[data-testid="main-start-live-button"]' && mainStartBtnMounted) {
                  return { disabled: false, click: () => {} };
                }
                return null;
              },
              querySelectorAll: () => []
            },
            MutationObserver: class { observe() {} disconnect() {} },
            PubSub: {
              publishSync: (topic) => {
                pubSubCalls.push(topic);
                return true;
              }
            },
            service: mockSvc,
            window: null,
            globalThis: null
          });
          ctx.window = ctx;
          ctx.globalThis = ctx;
          ctx.postMessage = () => {};
          ctx.addEventListener = (ev, fn) => { if (ev === 'message') messageListeners.push(fn); };

          vm.runInContext(mainWorldBody, ctx);
          ctx.__TT_AUTO_RESTART_ENGINE__.mainStudioSettleMs = 20;

          // Dispatch START_LIVE while Studio is still on LAUNCH screen!
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'START_LIVE' } } });
          }

          await new Promise((r) => setTimeout(r, 400));
          assert(pubSignals.includes('intl.ttls.launch.goLiveButtonClick'), 'Expected launch goLiveButtonClick signal');
          assert.strictEqual(pageMode, 'MAIN', 'Expected pageMode to transition to MAIN');
          assert(pubSubCalls.includes('MAIN_PROCESS.START_STREAM'), 'Expected MAIN_PROCESS.START_STREAM after entering MAIN');
          ctx.__TT_AUTO_RESTART_ENGINE__.manualStopLive();
          console.log('LAUNCH_TO_MAIN_AUTO_LIVE_OK');
          process.exit(0);
        }

        runTests().catch((err) => {
          console.error(err);
          process.exit(1);
        });
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("LAUNCH_TO_MAIN_AUTO_LIVE_OK", res.stdout)

    def test_video_eof_auto_switch_and_smart_loop_flag(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const vm = require('vm');
        const core = require(process.argv[1]);

        async function runTests() {
          // 1. Pure smart-loop helper
          assert.strictEqual(typeof core.computeVideoSourceLoopFlag, 'function', 'Expected computeVideoSourceLoopFlag export');
          // >= 2 videos + switchOnEndEnabled + library -> loop: false so FAV_PLAY_EOF fires
          assert.strictEqual(
            core.computeVideoSourceLoopFlag({ switchOnEndEnabled: true, hasLibraryDir: true, totalVideoCount: 3 }),
            false
          );
          // 1 video only -> loop: true so it never freezes
          assert.strictEqual(
            core.computeVideoSourceLoopFlag({ switchOnEndEnabled: true, hasLibraryDir: true, totalVideoCount: 1 }),
            true
          );
          // switchOnEndEnabled disabled -> loop: true
          assert.strictEqual(
            core.computeVideoSourceLoopFlag({ switchOnEndEnabled: false, hasLibraryDir: true, totalVideoCount: 5 }),
            true
          );
          // no library dir -> loop: true
          assert.strictEqual(
            core.computeVideoSourceLoopFlag({ switchOnEndEnabled: true, hasLibraryDir: false, totalVideoCount: 0 }),
            true
          );

          // 2. Engine handleVideoEnded: only switches when LIVE, enabled, has library, and debounced
          let switchCalls = 0;
          const events = [];
          let live = false;
          const engine = new core.AutoRestartEngine({
            config: {
              enabled: true,
              video_library_dir: 'D:\\videos\\pool',
              video_switch_on_end_enabled: true,
              video_periodic_switch_enabled: true,
              video_periodic_interval_min: 30
            },
            eofDebounceMs: 60,
            isLiveFn: () => live,
            requestSwitchVideoFn: () => { switchCalls += 1; },
            onLogEvent: (t, m) => events.push({ t, m }),
            onStateChange: () => {}
          });

          // While IDLE -> must NOT switch on EOF
          assert.strictEqual(engine.handleVideoEnded('vid_1'), false);
          assert.strictEqual(switchCalls, 0);

          // Go LIVE -> EOF triggers switch immediately
          live = true;
          engine.syncLiveStatus(true);
          assert.strictEqual(engine.handleVideoEnded('vid_1'), true);
          assert.strictEqual(switchCalls, 1);
          assert(events.some((e) => e.t === 'VIDEO_EOF_SWITCH'));

          // Immediate duplicate EOF within debounce window -> ignored
          assert.strictEqual(engine.handleVideoEnded('vid_1'), false);
          assert.strictEqual(switchCalls, 1);

          // After debounce window -> triggers next switch
          await new Promise((r) => setTimeout(r, 80));
          assert.strictEqual(engine.handleVideoEnded('vid_1'), true);
          assert.strictEqual(switchCalls, 2);

          // Disabled -> ignored
          engine.updateConfig({ video_switch_on_end_enabled: false });
          await new Promise((r) => setTimeout(r, 80));
          assert.strictEqual(engine.handleVideoEnded('vid_1'), false);
          assert.strictEqual(switchCalls, 2);
          engine.manualStopLive();

          // 3. Isolated Main-World VM E2E:
          //    - SWITCH_VIDEO with total_count=3 sets loop: false & replayAtStartLive: true
          //    - SWITCH_VIDEO with total_count=1 sets loop: true & replayAtStartLive: true
          //    - FAV_PLAY_EOF for target vid_1 while LIVE posts REQUEST_NEXT_VIDEO (and ignores other source ids!)
          const src = require(process.argv[1]).readFullHookSource();
          assert(src.includes('FAV_PLAY_EOF'), 'Hook must subscribe to FAV_PLAY_EOF');

          const mainWorldBody = require(process.argv[1]).buildMainWorldScript();

          const signalHandlers = {};
          const replacedSpecs = [];
          const posted = [];
          const messageListeners = [];
          const intervals = [];

          const mockSvc = {
            app: { mainPageMode: { get: async () => 'MAIN', getSnapshot: () => 'MAIN' } },
            signal: {
              sub: (name, fn) => { signalHandlers[name] = fn; return () => {}; },
              pub: () => {}
            },
            source: {
              sceneSource: {
                getSnapshot: () => ({
                  scene_1: {
                    data: {
                      vid_1: { id: 'vid_1', name: 'Video', type: 'media', payload: { file: 'D:\\videos\\a.mp4', seek: 0, loop: false } }
                    }
                  }
                })
              },
              currentScene: { getSnapshot: () => 'scene_1' },
              updateSource: async () => ({ result: true }),
              replaceSource: async (id, spec) => { replacedSpecs.push({ id, spec }); return { result: true }; }
            },
            room: { isBanned: { getSnapshot: () => false } },
            user: { anchorInfo: { getSnapshot: () => ({ display_id: 'eof_host' }) } }
          };

          const ctx = vm.createContext({
            console, Date, Math, JSON, String, Number, Boolean, Array, Object, Set, Map, WeakSet, RegExp, Promise, Error, Function,
            encodeURIComponent,
            setInterval: (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; },
            clearInterval: () => {},
            setTimeout: () => 1,
            clearTimeout: () => {},
            location: { href: 'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.41.2/resources/app/html/main/index.html' },
            document: {
              body: { appendChild: () => {} },
              getElementById: () => null,
              createElement: () => ({ style: {}, addEventListener: () => {} }),
              querySelector: (sel) => (sel === '[class*="living-"]' ? {} : null),
              querySelectorAll: () => []
            },
            MutationObserver: class { observe() {} disconnect() {} },
            service: mockSvc,
            window: null,
            globalThis: null
          });
          ctx.window = ctx;
          ctx.globalThis = ctx;
          ctx.postMessage = (msg) => { posted.push(msg); };
          ctx.addEventListener = (ev, fn) => { if (ev === 'message') messageListeners.push(fn); };

          vm.runInContext(mainWorldBody, ctx);

          // Sync config with library + switch_on_end enabled, then tick heartbeat to enter LIVE & hook FAV_PLAY_EOF
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'SYNC_CONFIG', payload: { video_library_dir: 'D:\\videos', video_switch_on_end_enabled: true } } });
          }
          for (const it of intervals) it.fn();

          // Switch with 3 videos -> loop must be false
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'SWITCH_VIDEO', video_path: 'D:\\videos\\b.mp4', video_name: 'b.mp4', played_count: 1, total_count: 3 } } });
          }
          await new Promise((r) => setTimeout(r, 20));
          assert.strictEqual(replacedSpecs[0].spec.payload.loop, false, 'Expected loop:false for >=2 videos');
          assert.strictEqual(replacedSpecs[0].spec.payload.replayAtStartLive, true, 'Expected replayAtStartLive:true');

          // Switch with 1 video -> loop must be true
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'SWITCH_VIDEO', video_path: 'D:\\videos\\only.mp4', video_name: 'only.mp4', played_count: 1, total_count: 1 } } });
          }
          await new Promise((r) => setTimeout(r, 20));
          assert.strictEqual(replacedSpecs[1].spec.payload.loop, true, 'Expected loop:true for single video');

          // FAV_PLAY_EOF for UNRELATED source id -> ignored
          assert.strictEqual(typeof signalHandlers['FAV_PLAY_EOF'], 'function', 'Expected FAV_PLAY_EOF subscription');
          signalHandlers['FAV_PLAY_EOF']({ id: 'other_sticker_99' });
          assert.strictEqual(posted.filter((m) => m.type === 'REQUEST_NEXT_VIDEO').length, 0);

          // FAV_PLAY_EOF for target vid_1 -> requests next video!
          signalHandlers['FAV_PLAY_EOF']({ id: 'vid_1' });
          assert.strictEqual(posted.filter((m) => m.type === 'REQUEST_NEXT_VIDEO').length, 1);

          console.log('VIDEO_EOF_AUTO_SWITCH_OK');
        }

        runTests().catch((err) => {
          console.error(err);
          process.exit(1);
        });
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("VIDEO_EOF_AUTO_SWITCH_OK", res.stdout)

    def test_realtime_viewer_count_and_peak_from_room_audience_signal(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const vm = require('vm');
        const core = require(process.argv[1]);

        // 1. Pure payload extractor
        assert.strictEqual(typeof core.extractViewerCountFromAudiencePayload, 'function', 'Expected extractViewerCountFromAudiencePayload export');
        assert.strictEqual(core.extractViewerCountFromAudiencePayload({ total: 128 }), 128);
        assert.strictEqual(core.extractViewerCountFromAudiencePayload({ payload: { total: 45 } }), 45);
        assert.strictEqual(core.extractViewerCountFromAudiencePayload({ viewerCount: 12 }), 12);
        assert.strictEqual(core.extractViewerCountFromAudiencePayload({ total: 0 }), 0);
        assert.strictEqual(core.extractViewerCountFromAudiencePayload({ total: -5 }), null);
        assert.strictEqual(core.extractViewerCountFromAudiencePayload(null), null);

        // 2. Isolated Main-World VM E2E: IMMsg.RoomAudienceCount + service.room.onlineAudienceCount + peak tracking + reset on LIVE end
        const src = require(process.argv[1]).readFullHookSource();
        assert(src.includes('IMMsg.RoomAudienceCount'), 'Hook must subscribe to IMMsg.RoomAudienceCount');
        assert(src.includes('onlineAudienceCount'), 'Hook must read service.room.onlineAudienceCount');

          const mainWorldBody = require(process.argv[1]).buildMainWorldScript();

        const signalHandlers = {};
        const posted = [];
        const intervals = [];
        let mockIsLive = true;
        let roomAudienceCount = 42;

        const mockSvc = {
          app: { mainPageMode: { get: async () => 'MAIN', getSnapshot: () => 'MAIN' } },
          signal: {
            sub: (name, fn) => { signalHandlers[name] = fn; return () => {}; },
            pub: () => {}
          },
          source: {
            sceneSource: { getSnapshot: () => ({}) },
            currentScene: { getSnapshot: () => 's1' },
            updateSource: async () => ({ result: true })
          },
          room: {
            isBanned: { getSnapshot: () => false },
            onlineAudienceCount: { getSnapshot: () => roomAudienceCount }
          },
          user: { anchorInfo: { getSnapshot: () => ({ display_id: 'viewer_host' }) } }
        };

        const ctx = vm.createContext({
          console, Date, Math, JSON, String, Number, Boolean, Array, Object, Set, Map, WeakSet, RegExp, Promise, Error, Function,
          encodeURIComponent,
          setInterval: (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; },
          clearInterval: () => {},
          setTimeout: () => 1,
          clearTimeout: () => {},
          location: { href: 'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.41.2/resources/app/html/main/index.html' },
          document: {
            body: { appendChild: () => {} },
            getElementById: () => null,
            createElement: () => ({ style: {}, addEventListener: () => {} }),
            querySelector: (sel) => (mockIsLive && sel === '[class*="living-"]' ? {} : null),
            querySelectorAll: () => []
          },
          MutationObserver: class { observe() {} disconnect() {} },
          service: mockSvc,
          window: null,
          globalThis: null
        });
        ctx.window = ctx;
        ctx.globalThis = ctx;
        ctx.postMessage = (msg) => { posted.push(msg); };
        ctx.addEventListener = () => {};

        vm.runInContext(mainWorldBody, ctx);

        const lastState = () => {
          const states = posted.filter((m) => m && m.type === 'WRITE_STATE');
          return states[states.length - 1].payload;
        };

        // Tick 1: reads initial 42 from onlineAudienceCount
        for (const it of intervals) it.fn();
        let st = lastState();
        assert.strictEqual(st.live_stats.viewers, 42);
        assert.strictEqual(st.live_stats.peak_viewers, 42);

        // Signal pushes 185 viewers
        assert.strictEqual(typeof signalHandlers['IMMsg.RoomAudienceCount'], 'function');
        roomAudienceCount = 185;
        signalHandlers['IMMsg.RoomAudienceCount']({ payload: { total: 185 } });
        for (const it of intervals) it.fn();
        st = lastState();
        assert.strictEqual(st.live_stats.viewers, 185);
        assert.strictEqual(st.live_stats.peak_viewers, 185);

        // Viewers drop to 96 -> current=96, peak remains 185
        roomAudienceCount = 96;
        signalHandlers['IMMsg.RoomAudienceCount']({ payload: { total: 96 } });
        for (const it of intervals) it.fn();
        st = lastState();
        assert.strictEqual(st.live_stats.viewers, 96);
        assert.strictEqual(st.live_stats.peak_viewers, 185);

        // Stream ends -> resets to null
        mockIsLive = false;
        roomAudienceCount = 0;
        for (const it of intervals) it.fn();
        st = lastState();
        assert.strictEqual(st.live_stats.viewers, null);
        assert.strictEqual(st.live_stats.peak_viewers, null);

        console.log('REALTIME_VIEWERS_OK');
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("REALTIME_VIEWERS_OK", res.stdout)

    def test_hidden_fullscreen_image_add_replace_fullscreen_and_hide(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const vm = require('vm');
        const core = require(process.argv[1]);

        async function runTests() {
          // 1. Pure helpers
          assert.strictEqual(typeof core.findTargetImageSource, 'function', 'Expected findTargetImageSource export');
          assert.strictEqual(typeof core.selectNextImageFromList, 'function', 'Expected selectNextImageFromList export');

          const sceneMap = {
            s1: {
              data: {
                v1: { id: 'v1', name: 'Video', type: 'media', payload: { file: 'a.mp4' } },
                i1: { id: 'i1', name: 'Image', type: 'image', visible: false, payload: { file: 'old.png' } }
              }
            }
          };
          const found = core.findTargetImageSource(sceneMap, 's1', '');
          assert(found && found.id === 'i1');
          assert.strictEqual(core.findTargetImageSource({ s1: { data: { v1: sceneMap.s1.data.v1 } } }, 's1', ''), null);

          const picked = core.selectNextImageFromList(['D:\\imgs\\1.png', 'D:\\imgs\\2.jpg'], { played_files: ['D:\\imgs\\1.png'], current_video: 'D:\\imgs\\1.png' });
          assert.strictEqual(picked.success, true);
          assert.strictEqual(picked.image_name, '2.jpg');

          // 2. Engine calls requestSwitchHiddenImageFn on manualStartLive AND cooldown when enabled
          let imgReqCalls = 0;
          let live = false;
          const engine = new core.AutoRestartEngine({
            config: {
              enabled: true,
              cooldown_min_sec: 10,
              cooldown_max_sec: 10,
              use_jitter: false,
              hidden_image_enabled: true,
              hidden_image_library_dir: 'D:\\imgs'
            },
            videoSwitchDelayMs: 20,
            isLiveFn: () => live,
            startLiveFn: () => { live = true; },
            stopLiveFn: () => { live = false; },
            requestSwitchHiddenImageFn: () => { imgReqCalls += 1; },
            onStateChange: () => {},
            onLogEvent: () => {}
          });
          engine.manualStartLive();
          assert.strictEqual(imgReqCalls, 1, 'Expected hidden image refresh on manualStartLive');
          engine.syncLiveStatus(true);
          engine.triggerRestriction('test_img', true);
          await new Promise((r) => setTimeout(r, 60));
          assert.strictEqual(imgReqCalls, 2, 'Expected hidden image refresh during auto-restart cooldown');
          engine.cancelCooldown();

          // 3. Isolated Main-World VM E2E:
          //    Case A: Scene has NO Image source -> addSource -> fullScreenSource('cover') -> toggleVisible(false)
          //    Case B: Scene ALREADY has Image source -> replaceSource -> fullScreenSource('cover') -> toggleVisible(false)
          const src = require(process.argv[1]).readFullHookSource();
          assert(src.includes('APPLY_HIDDEN_IMAGE'), 'Missing APPLY_HIDDEN_IMAGE command handler');
          assert(src.includes('fullScreenSource'), 'Missing fullScreenSource call');

          const mainWorldBody = require(process.argv[1]).buildMainWorldScript();

          const calls = [];
          const sceneData = {
            v1: { id: 'v1', name: 'Video', type: 'media', payload: { file: 'v.mp4' } }
          };
          let sceneOrder = ['v1'];
          const messageListeners = [];

          const mockSvc = {
            app: { mainPageMode: { get: async () => 'MAIN', getSnapshot: () => 'MAIN' } },
            signal: { sub: () => () => {}, pub: () => {} },
            source: {
              sceneSource: { getSnapshot: () => ({ s1: { data: sceneData, order: sceneOrder.slice() } }) },
              currentScene: { getSnapshot: () => 's1' },
              addSource: async (spec, opts) => {
                calls.push({ op: 'addSource', spec, opts });
                sceneData.img_new = Object.assign({ id: 'img_new' }, spec);
                sceneOrder.push('img_new'); // Simulate placed below Video
                return { id: 'img_new', result: true };
              },
              replaceSource: async (id, spec, opts) => {
                calls.push({ op: 'replaceSource', id, spec, opts });
                sceneData[id] = Object.assign({ id }, spec);
                return { result: true };
              },
              updateSource: async (id, spec) => {
                calls.push({ op: 'updateSource', id, spec });
                return { result: true };
              },
              dragSource: async (id, pos, opts) => {
                calls.push({ op: 'dragSource', id, pos, opts });
                const idx = sceneOrder.indexOf(id);
                if (idx >= 0) {
                  sceneOrder.splice(idx, 1);
                  sceneOrder.splice(pos.targetPosition, 0, id);
                }
                return { result: true };
              },
              fullScreenSource: async (id, mode, opts) => {
                calls.push({ op: 'fullScreenSource', id, mode, opts });
                return { result: true };
              },
              toggleVisible: async (id, opts) => {
                calls.push({ op: 'toggleVisible', id, opts });
                if (sceneData[id]) sceneData[id].visible = Boolean(opts && opts.visible);
                return { result: true };
              }
            },
            room: { isBanned: { getSnapshot: () => false } },
            user: { anchorInfo: { getSnapshot: () => ({ display_id: 'img_host' }) } }
          };

          const ctx = vm.createContext({
            console, Date, Math, JSON, String, Number, Boolean, Array, Object, Set, Map, WeakSet, RegExp, Promise, Error, Function,
            encodeURIComponent,
            setInterval: () => 1,
            clearInterval: () => {},
            setTimeout: (fn, ms) => { if (ms <= 300) setTimeout(fn, 10); return 1; },
            clearTimeout: () => {},
            location: { href: 'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.41.2/resources/app/html/main/index.html' },
            document: {
              body: { appendChild: () => {} },
              getElementById: () => null,
              createElement: () => ({ style: {}, addEventListener: () => {} }),
              querySelector: () => null,
              querySelectorAll: () => []
            },
            MutationObserver: class { observe() {} disconnect() {} },
            service: mockSvc,
            window: null,
            globalThis: null
          });
          ctx.window = ctx;
          ctx.globalThis = ctx;
          ctx.postMessage = () => {};
          ctx.addEventListener = (ev, fn) => { if (ev === 'message') messageListeners.push(fn); };

          vm.runInContext(mainWorldBody, ctx);

          // Case A: First time (no Image source in scene) -> addSource -> dragSource(to 0) -> fullScreenSource -> toggleVisible(false)
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'APPLY_HIDDEN_IMAGE', image_path: 'D:\\imgs\\bg1.png', image_name: 'bg1.png', used_count: 1, total_count: 3 } } });
          }
          await new Promise((r) => setTimeout(r, 80));
          assert.deepStrictEqual(calls.map((c) => c.op), ['addSource', 'dragSource', 'fullScreenSource', 'toggleVisible']);
          assert.strictEqual(calls[0].spec.type, 'image');
          assert.strictEqual(calls[0].spec.payload.file, 'D:\\imgs\\bg1.png');
          assert.strictEqual(calls[1].id, 'img_new');
          assert.strictEqual(calls[1].pos.originPosition, 1);
          assert.strictEqual(calls[1].pos.targetPosition, 0);
          assert.strictEqual(sceneOrder[0], 'img_new');
          assert.strictEqual(calls[2].id, 'img_new');
          assert.strictEqual(calls[2].mode, 'cover');
          assert.strictEqual(calls[3].id, 'img_new');
          assert.strictEqual(calls[3].opts.visible, false);

          // Case B: Existing Image was manually dragged BELOW Video -> replaceSource -> dragSource(to 0) -> fullScreenSource -> toggleVisible(false)
          calls.length = 0;
          sceneOrder = ['v1', 'img_new'];
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'APPLY_HIDDEN_IMAGE', image_path: 'D:\\imgs\\bg2.jpg', image_name: 'bg2.jpg', used_count: 2, total_count: 3 } } });
          }
          await new Promise((r) => setTimeout(r, 80));
          assert.deepStrictEqual(calls.map((c) => c.op), ['replaceSource', 'dragSource', 'fullScreenSource', 'toggleVisible']);
          assert.strictEqual(calls[0].id, 'img_new');
          assert.strictEqual(calls[0].spec.payload.file, 'D:\\imgs\\bg2.jpg');
          assert.strictEqual(calls[1].pos.targetPosition, 0);
          assert.strictEqual(sceneOrder[0], 'img_new');
          assert.strictEqual(calls[3].opts.visible, false);

          // Case C: Existing Image is ALREADY at top (index 0) -> no redundant dragSource call
          calls.length = 0;
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'APPLY_HIDDEN_IMAGE', image_path: 'D:\\imgs\\bg3.png', image_name: 'bg3.png', used_count: 3, total_count: 3 } } });
          }
          await new Promise((r) => setTimeout(r, 80));
          assert.deepStrictEqual(calls.map((c) => c.op), ['replaceSource', 'fullScreenSource', 'toggleVisible']);

          console.log('HIDDEN_FULLSCREEN_IMAGE_OK');
          process.exit(0);
        }

        runTests().catch((err) => {
          console.error(err);
          process.exit(1);
        });
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("HIDDEN_FULLSCREEN_IMAGE_OK", res.stdout)

    def test_viewer_threshold_image_flash_duration_and_cooldown(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const vm = require('vm');
        const core = require(process.argv[1]);

        async function runTests() {
          // 1. Unit tests for ViewerImageFlashController
          assert.strictEqual(typeof core.ViewerImageFlashController, 'function', 'Expected ViewerImageFlashController export');

          let fakeNow = 1000000;
          const visEvents = [];
          const logs = [];
          const ctrl = new core.ViewerImageFlashController({
            config: {
              image_flash_on_viewers_enabled: true,
              image_flash_viewer_threshold: 50,
              image_flash_duration_sec: 0.05,
              image_flash_cooldown_min: 10
            },
            nowFn: () => fakeNow,
            showImageFn: () => { visEvents.push('show'); return true; },
            hideImageFn: () => { visEvents.push('hide'); return true; },
            onLogEvent: (t, m) => logs.push({ t, m }),
            onStateChange: () => {}
          });

          // Below threshold -> does not trigger
          assert.strictEqual(ctrl.evaluateViewers(true, 49), false);
          assert.deepStrictEqual(visEvents, []);

          // Not live -> does not trigger even if >= threshold
          assert.strictEqual(ctrl.evaluateViewers(false, 100), false);
          assert.deepStrictEqual(visEvents, []);

          // Reaches threshold while LIVE -> shows immediately, auto-hides after duration
          assert.strictEqual(ctrl.evaluateViewers(true, 55), true);
          assert.strictEqual(ctrl.isShowing, true);
          assert.deepStrictEqual(visEvents, ['show']);
          assert(logs.some((e) => e.t === 'IMAGE_FLASH_SHOW'));

          await new Promise((r) => setTimeout(r, 90));
          assert.strictEqual(ctrl.isShowing, false);
          assert.deepStrictEqual(visEvents, ['show', 'hide']);
          assert(logs.some((e) => e.t === 'IMAGE_FLASH_HIDE'));

          // Within 10-minute cooldown -> MUST NOT re-trigger even if viewers stay >= 50
          fakeNow += 5 * 60 * 1000; // +5 min
          assert.strictEqual(ctrl.evaluateViewers(true, 120), false);
          assert.deepStrictEqual(visEvents, ['show', 'hide']);

          // Manual test works even during cooldown and does NOT reset cooldown
          const prevCooldownUntil = ctrl.cooldownUntilTs;
          assert.strictEqual(ctrl.triggerManualTest(0.04), true);
          assert.strictEqual(ctrl.cooldownUntilTs, prevCooldownUntil);
          await new Promise((r) => setTimeout(r, 80));
          assert.deepStrictEqual(visEvents, ['show', 'hide', 'show', 'hide']);

          // After 10-minute cooldown expires -> triggers again!
          fakeNow += 6 * 60 * 1000; // total +11 min
          assert.strictEqual(ctrl.evaluateViewers(true, 60), true);
          assert.strictEqual(ctrl.isShowing, true);
          // If LIVE ends mid-flash -> immediately hides!
          ctrl.onLiveStateChange(false);
          assert.strictEqual(ctrl.isShowing, false);
          assert.deepStrictEqual(visEvents, ['show', 'hide', 'show', 'hide', 'show', 'hide']);

          // 2. Isolated Main-World VM E2E: IMMsg.RoomAudienceCount hits threshold -> toggleVisible(true) -> auto toggleVisible(false)
          const src = require(process.argv[1]).readFullHookSource();
          assert(src.includes('TEST_IMAGE_FLASH'), 'Missing TEST_IMAGE_FLASH command handler');

          const mainWorldBody = require(process.argv[1]).buildMainWorldScript();

          const signalHandlers = {};
          const visCalls = [];
          const messageListeners = [];
          const intervals = [];

          const mockSvc = {
            app: { mainPageMode: { get: async () => 'MAIN', getSnapshot: () => 'MAIN' } },
            signal: {
              sub: (name, fn) => { signalHandlers[name] = fn; return () => {}; },
              pub: () => {}
            },
            source: {
              sceneSource: {
                getSnapshot: () => ({
                  s1: {
                    data: {
                      v1: { id: 'v1', name: 'Video', type: 'media', payload: { file: 'v.mp4' } },
                      img1: { id: 'img1', name: 'Image', type: 'image', visible: false, payload: { file: 'D:\\imgs\\a.png' } }
                    },
                    order: ['img1', 'v1']
                  }
                })
              },
              currentScene: { getSnapshot: () => 's1' },
              updateSource: async () => ({ result: true }),
              toggleVisible: async (id, opts) => {
                visCalls.push({ id, visible: Boolean(opts && opts.visible) });
                return { result: true };
              }
            },
            room: {
              isBanned: { getSnapshot: () => false },
              onlineAudienceCount: { getSnapshot: () => 20 }
            },
            user: { anchorInfo: { getSnapshot: () => ({ display_id: 'flash_host' }) } }
          };

          const ctx = vm.createContext({
            console, Date, Math, JSON, String, Number, Boolean, Array, Object, Set, Map, WeakSet, RegExp, Promise, Error, Function,
            encodeURIComponent,
            setInterval: (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; },
            clearInterval: () => {},
            setTimeout: (fn, ms) => {
              if (ms >= 2000) return 1; // ignore 2500ms pill timer
              return setTimeout(fn, ms);
            },
            clearTimeout,
            location: { href: 'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.41.2/resources/app/html/main/index.html' },
            document: {
              body: { appendChild: () => {} },
              getElementById: () => null,
              createElement: () => ({ style: {}, addEventListener: () => {} }),
              querySelector: (sel) => (sel === '[class*="living-"]' ? {} : null),
              querySelectorAll: () => []
            },
            MutationObserver: class { observe() {} disconnect() {} },
            service: mockSvc,
            window: null,
            globalThis: null
          });
          ctx.window = ctx;
          ctx.globalThis = ctx;
          ctx.postMessage = () => {};
          ctx.addEventListener = (ev, fn) => { if (ev === 'message') messageListeners.push(fn); };

          vm.runInContext(mainWorldBody, ctx);

          // Sync config & enter LIVE via heartbeat
          for (const fn of messageListeners) {
            fn({
              data: {
                __source: 'TT_AUTO_RESTART_PRELOAD',
                type: 'SYNC_CONFIG',
                payload: {
                  image_flash_on_viewers_enabled: true,
                  image_flash_viewer_threshold: 50,
                  image_flash_duration_sec: 0.06,
                  image_flash_cooldown_min: 10
                }
              }
            });
          }
          for (const it of intervals) it.fn();
          assert.deepStrictEqual(visCalls, []);

          // Realtime audience jumps to 75 -> should immediately unhide img1, then auto-hide after ~60ms
          signalHandlers['IMMsg.RoomAudienceCount']({ payload: { total: 75 } });
          await new Promise((r) => setTimeout(r, 15));
          assert.deepStrictEqual(visCalls, [{ id: 'img1', visible: true }]);

          await new Promise((r) => setTimeout(r, 110));
          assert.deepStrictEqual(visCalls, [
            { id: 'img1', visible: true },
            { id: 'img1', visible: false }
          ]);

          // Second audience spike during cooldown -> MUST NOT re-trigger
          signalHandlers['IMMsg.RoomAudienceCount']({ payload: { total: 150 } });
          await new Promise((r) => setTimeout(r, 30));
          assert.strictEqual(visCalls.length, 2);

          console.log('VIEWER_IMAGE_FLASH_OK');
          process.exit(0);
        }

        runTests().catch((err) => {
          console.error(err);
          process.exit(1);
        });
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("VIEWER_IMAGE_FLASH_OK", res.stdout)

    def test_launch_page_delayed_mount_retries_until_entered_and_clicks_visible_btn(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const vm = require('vm');
        const core = require(process.argv[1]);

        async function runTests() {
          const src = require(process.argv[1]).readFullHookSource();
          const mainWorldBody = require(process.argv[1]).buildMainWorldScript();

          // Simulate real-world TikTok Launch page:
          // - Hidden pinHeader button is always in DOM (width=0, height=0)
          // - Visible hero "Go LIVE ->" button does NOT appear until 350ms AFTER START_LIVE
          // - Signal pub is ignored (e.g. plugin hadn't subscribed yet), ONLY clicking the visible hero button enters MAIN!
          let pageMode = 'LAUNCH';
          let heroMounted = false;
          let mainStartBtnMounted = false;
          let hiddenClicked = 0;
          let heroClicked = 0;
          let pubCount = 0;
          const pubSubCalls = [];
          const messageListeners = [];

          const hiddenBtn = {
            disabled: false,
            innerText: 'Go LIVE',
            getBoundingClientRect: () => ({ width: 0, height: 0 }),
            click: () => { hiddenClicked += 1; }
          };
          const heroBtn = {
            disabled: false,
            innerText: 'Go LIVE',
            getBoundingClientRect: () => ({ width: 220, height: 52 }),
            click: () => {
              heroClicked += 1;
              heroBtn.disabled = true;
              setTimeout(() => {
                pageMode = 'MAIN';
                setTimeout(() => { mainStartBtnMounted = true; }, 15);
              }, 15);
            }
          };

          const mockSvc = {
            app: {
              mainPageMode: { get: async () => pageMode, getSnapshot: () => pageMode },
              waitForRealMainPage: async () => 'timeout'
            },
            signal: {
              pub: () => { pubCount += 1; },
              sub: () => () => {}
            },
            source: {
              sceneSource: { getSnapshot: () => ({}) },
              currentScene: { getSnapshot: () => 's1' },
              updateSource: async () => ({ result: true })
            },
            room: { isBanned: { getSnapshot: () => false } },
            user: { anchorInfo: { getSnapshot: () => ({ display_id: 'delayed_launch_host' }) } }
          };

          const ctx = vm.createContext({
            console, Date, Math, JSON, String, Number, Boolean, Array, Object, Set, Map, WeakSet, RegExp, Promise, Error, Function,
            encodeURIComponent,
            setInterval: () => 1,
            clearInterval: () => {},
            setTimeout: (fn, ms) => {
              if (ms === 2500) return 1; // ignore pill timer
              return setTimeout(fn, ms);
            },
            clearTimeout,
            location: { href: 'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.41.2/resources/app/html/main/index.html' },
            document: {
              body: { appendChild: () => {} },
              getElementById: () => null,
              createElement: () => ({ style: {}, addEventListener: () => {} }),
              querySelector: (sel) => {
                if (sel === '[data-testid="main-start-live-button"]' && mainStartBtnMounted) {
                  return { disabled: false, click: () => {} };
                }
                if (sel.includes('go-live-button')) return hiddenBtn;
                return null;
              },
              querySelectorAll: (sel) => {
                if (sel.includes('go-live-button')) {
                  return heroMounted ? [hiddenBtn, heroBtn] : [hiddenBtn];
                }
                return [];
              }
            },
            MutationObserver: class { observe() {} disconnect() {} },
            PubSub: {
              publishSync: (topic) => { pubSubCalls.push(topic); return true; }
            },
            service: mockSvc,
            window: null,
            globalThis: null
          });
          ctx.window = ctx;
          ctx.globalThis = ctx;
          ctx.postMessage = () => {};
          ctx.addEventListener = (ev, fn) => { if (ev === 'message') messageListeners.push(fn); };

          vm.runInContext(mainWorldBody, ctx);
          ctx.__TT_AUTO_RESTART_ENGINE__.mainStudioSettleMs = 20;
          ctx.__TT_AUTO_RESTART_ENGINE__.launchRetryIntervalMs = 80;

          // Mount hero button only AFTER 220ms (after first 2 retries already ran!)
          setTimeout(() => { heroMounted = true; }, 220);

          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'START_LIVE' } } });
          }

          await new Promise((r) => setTimeout(r, 650));
          assert.strictEqual(hiddenClicked, 0, 'Must NOT click hidden 0x0 pinHeader button');
          assert(heroClicked >= 1, 'Expected visible hero Go LIVE button to be clicked once mounted');
          assert(pubCount >= 3, 'Expected repeated retries (not just 1 retry) while waiting on LAUNCH');
          assert.strictEqual(pageMode, 'MAIN', 'Expected transition to MAIN after delayed hero button mount');
          assert(pubSubCalls.includes('MAIN_PROCESS.START_STREAM'), 'Expected MAIN_PROCESS.START_STREAM after entering MAIN');
          ctx.__TT_AUTO_RESTART_ENGINE__.manualStopLive();
          console.log('DELAYED_LAUNCH_RETRY_OK');
          process.exit(0);
        }

        runTests().catch((err) => {
          console.error(err);
          process.exit(1);
        });
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("DELAYED_LAUNCH_RETRY_OK", res.stdout)

    def test_account_all_nr_strike_is_fatal_and_preserves_notification_popups(self):
        """Account-level all_nr strike (LIVE visibility restricted) must pause as FATAL and keep strike popups visible for appeal."""
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const core = require(process.argv[1]);

        // 1. Exact captured TikTok all_nr account-health strike payload -> MUST be FATAL (stop loop, alert red badge!)
        const rAllNr = core.classifyPerceptionPayload({
          punishInfo: {
            punishTypeId: 3,
            punishType: 'all_nr',
            punishReason: '90531,64389,64402,64401,99104,86154,93327,90529,77064,87039,101075'
          },
          dialog: {
            scene: 11,
            title: { key: 'ttlive_bricHealth_popupTitle', defaultPattern: 'LIVE visibility restricted' },
            subTitle: { key: 'ttlive_bricHealth_popupBody', defaultPattern: 'Your LIVE is not eligible for recommendation and is restricted in search results' }
          }
        }, 'strict_restriction');
        assert.strictEqual(rAllNr.category, 'FATAL', 'Account-level all_nr strike must return FATAL, got: ' + JSON.stringify(rAllNr));
        assert(rAllNr.reason.includes('account_all_nr'), 'Expected account_all_nr reason, got: ' + rAllNr.reason);

        // 1b. Even bare all_nr punishType without dialog -> FATAL
        const rAllNrBare = core.classifyPerceptionPayload({
          punishInfo: { punishTypeId: 3, punishType: 'all_nr', punishReason: '90531,64389' }
        }, 'strict_restriction');
        assert.strictEqual(rAllNrBare.category, 'FATAL', 'Bare all_nr must return FATAL');

        // 2. Per-room room_nr restriction (like Studio 1 at 14:41) -> MUST STILL RESTART!
        const rRoomNr = core.classifyPerceptionPayload({
          punishInfo: { punishTypeId: 3, punishType: 'room_nr', punishReason: 'room_nr credit: 0' }
        }, 'strict_restriction');
        assert.strictEqual(rRoomNr.category, 'RESTART', 'Per-room room_nr must STILL RESTART');

        // 3. Real ViewerLimit (punishTypeId=70) -> MUST STILL RESTART!
        const rViewerLimit = core.classifyPerceptionPayload({
          punishInfo: { punishTypeId: 70, punishReason: 'unoriginal_content' }
        }, 'strict_restriction');
        assert.strictEqual(rViewerLimit.category, 'RESTART', 'punishTypeId=70 ViewerLimit must STILL RESTART');

        // 4. Hook keeps floating desktop overlays hidden while raising red GẬY ALL_NR alert (user checks Notification Center)
        const src = require(process.argv[1]).readFullHookSource();
        const ovIdx = src.indexOf('const _isFloatingOverlay =');
        assert(ovIdx > 0, 'Missing _isFloatingOverlay block');
        const ovBlock = src.slice(ovIdx, ovIdx + 500);
        assert(ovBlock.includes('interactive-notice'), 'Preload should still hide floating desktop notice popups when hide_floating_overlay is enabled');
        assert(ovBlock.includes('custom-notification'), 'Preload should still hide floating custom-notification popups when hide_floating_overlay is enabled');
        assert(src.includes('GẬY ALL_NR'), 'Hook must raise clear red GẬY ALL_NR alert badge on Profile card');

        console.log('ALL_NR_STRIKE_AND_NOTIFICATION_PRESERVED_OK');
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("ALL_NR_STRIKE_AND_NOTIFICATION_PRESERVED_OK", res.stdout)

    def test_early_15s_all_nr_preserves_appeal_but_mid_session_restarts_and_clicks_ok(self):
        """Option 1 (15s threshold):
        - < 15s after LIVE start (or STARTING/unknown start): all_nr / Integrity & Authenticity is FATAL
          and keeps [Appeal]/[OK] open (never auto-clicked OK or close icon).
        - >= 15s after LIVE start (e.g. 10-50 min mid-session): all_nr / Integrity & Authenticity is RESTART
          and auto-clicks [OK] + stops & restarts LIVE normally.
        - Hard FATAL (CAPTCHA / LIVE access suspended) ALWAYS stays FATAL and is NEVER auto-dismissed even after 50 min.
        """
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const core = require(process.argv[1]);

        assert.strictEqual(typeof core.isWithinEarlyAppealWindow, 'function', 'Expected isWithinEarlyAppealWindow export');

        const baseNow = 1796900000000;
        const allNrPayload = {
          punishInfo: {
            punishTypeId: 3,
            punishType: 'all_nr',
            punishReason: '90531,64389,64402,64401'
          },
          dialog: {
            scene: 11,
            title: { key: 'ttlive_bricHealth_popupTitle', defaultPattern: 'LIVE visibility restricted' },
            subTitle: {
              key: 'ttlive_bricHealth_popupBody',
              defaultPattern: 'Your LIVE is not eligible for recommendation and is restricted in search results, as we have detected suspicious activity that may violate our Integrity and Authenticity policies.'
            }
          }
        };
        const modalTextEn =
          'LIVE visibility restricted Your LIVE is not eligible for recommendation and is restricted in search results, ' +
          'as we have detected suspicious activity that may violate our Integrity and Authenticity policies. ' +
          'If you think we made a mistake, you can appeal the decision for reconsideration.';
        const modalTextVi =
          'Khả năng hiển thị phiên LIVE bị hạn chế. Chúng tôi phát hiện hoạt động đáng ngờ có thể vi phạm chính sách Tính toàn vẹn và tính xác thực.';

        // 1. Early (< 15s): at 4s, 14.9s, unknown start (0), or STARTING -> FATAL!
        const r4s = core.classifyPerceptionPayload(allNrPayload, 'strict_restriction', {
          liveStartedAt: baseNow - 4000, nowMs: baseNow, earlyAppealWindowMs: 15000, engineState: 'LIVE'
        });
        assert.strictEqual(r4s.category, 'FATAL', 'all_nr at 4s must be FATAL, got: ' + JSON.stringify(r4s));

        const r14s = core.classifyPerceptionPayload(allNrPayload, 'strict_restriction', {
          liveStartedAt: baseNow - 14900, nowMs: baseNow, earlyAppealWindowMs: 15000, engineState: 'LIVE'
        });
        assert.strictEqual(r14s.category, 'FATAL', 'all_nr at 14.9s must be FATAL, got: ' + JSON.stringify(r14s));

        const rStarting = core.classifyPerceptionPayload(allNrPayload, 'strict_restriction', {
          liveStartedAt: baseNow - 1200000, nowMs: baseNow, earlyAppealWindowMs: 15000, engineState: 'STARTING'
        });
        assert.strictEqual(rStarting.category, 'FATAL', 'all_nr during STARTING must be FATAL even if old liveStartedAt exists');

        const d4sEn = core.classifyDomText(modalTextEn, 'strict_restriction', {
          liveStartedAt: baseNow - 4000, nowMs: baseNow, earlyAppealWindowMs: 15000, engineState: 'LIVE'
        });
        assert.strictEqual(d4sEn.category, 'FATAL', 'English DOM modal at 4s must be FATAL, got: ' + JSON.stringify(d4sEn));

        const d4sVi = core.classifyDomText(modalTextVi, 'strict_restriction', {
          liveStartedAt: baseNow - 4000, nowMs: baseNow, earlyAppealWindowMs: 15000, engineState: 'LIVE'
        });
        assert.strictEqual(d4sVi.category, 'FATAL', 'Vietnamese DOM modal at 4s must be FATAL, got: ' + JSON.stringify(d4sVi));

        // 2. Mid-session (>= 15s): at 15s and at 20 minutes -> RESTART!
        const r15s = core.classifyPerceptionPayload(allNrPayload, 'strict_restriction', {
          liveStartedAt: baseNow - 15000, nowMs: baseNow, earlyAppealWindowMs: 15000, engineState: 'LIVE'
        });
        assert.strictEqual(r15s.category, 'RESTART', 'all_nr at 15s must be RESTART, got: ' + JSON.stringify(r15s));

        const r20m = core.classifyPerceptionPayload(allNrPayload, 'strict_restriction', {
          liveStartedAt: baseNow - 20 * 60 * 1000, nowMs: baseNow, earlyAppealWindowMs: 15000, engineState: 'LIVE'
        });
        assert.strictEqual(r20m.category, 'RESTART', 'all_nr at 20m must be RESTART, got: ' + JSON.stringify(r20m));

        const d20mEn = core.classifyDomText(modalTextEn, 'strict_restriction', {
          liveStartedAt: baseNow - 20 * 60 * 1000, nowMs: baseNow, earlyAppealWindowMs: 15000, engineState: 'LIVE'
        });
        assert.strictEqual(d20mEn.category, 'RESTART', 'English DOM modal at 20m must be RESTART, got: ' + JSON.stringify(d20mEn));

        // 3. Hard FATAL (CAPTCHA / LIVE access suspended) stays FATAL even at 30 minutes!
        const rCap30m = core.classifyDomText('Verify you are human - Captcha required', 'strict_restriction', {
          liveStartedAt: baseNow - 30 * 60 * 1000, nowMs: baseNow, earlyAppealWindowMs: 15000, engineState: 'LIVE'
        });
        assert.strictEqual(rCap30m.category, 'FATAL', 'CAPTCHA at 30m must STILL be FATAL');

        // 4. dismissBlockingDialogsInDoc respects preserveAppealModals flag
        function makeDoc(txt) {
          const state = { appeal: 0, ok: 0, closeIcon: 0 };
          const appealBtn = { textContent: 'Appeal', innerText: 'Appeal', click() { state.appeal++; } };
          const okBtn = { textContent: 'OK', innerText: 'OK', click() { state.ok++; } };
          const closeIconBtn = { textContent: '×', innerText: '×', click() { state.closeIcon++; } };
          const node = {
            textContent: txt,
            innerText: txt,
            contains(el) { return el === appealBtn || el === okBtn || el === closeIconBtn; },
            querySelectorAll(sel) { return sel.includes('button') ? [appealBtn, okBtn] : []; }
          };
          const doc = {
            querySelectorAll(sel) {
              if (sel.includes('closeButton') || sel.includes('aria-label')) return [closeIconBtn];
              if (sel.includes('dialog') || sel.includes('modal') || sel.includes('Modal') || sel.includes('Dialog')) return [node];
              return [];
            }
          };
          return { doc, state };
        }

        const earlyCase = makeDoc(modalTextEn);
        assert.strictEqual(core.dismissBlockingDialogsInDoc(earlyCase.doc, { preserveAppealModals: true }), 0);
        assert.strictEqual(earlyCase.state.ok, 0);
        assert.strictEqual(earlyCase.state.closeIcon, 0);

        const midCase = makeDoc(modalTextEn);
        assert.strictEqual(core.dismissBlockingDialogsInDoc(midCase.doc, { preserveAppealModals: false }), 2);
        assert.strictEqual(midCase.state.ok, 1, 'Mid-session (>=15s) all_nr modal must click OK');
        assert.strictEqual(midCase.state.appeal, 0, 'Must NEVER auto-click Appeal');

        const hardFatalCase = makeDoc('Your LIVE access has been suspended due to severe violation.');
        assert.strictEqual(core.dismissBlockingDialogsInDoc(hardFatalCase.doc, { preserveAppealModals: false }), 0);
        assert.strictEqual(hardFatalCase.state.ok, 0, 'Hard FATAL modal must NEVER be auto-dismissed');
        assert.strictEqual(hardFatalCase.state.closeIcon, 0, 'Hard FATAL close icon must NEVER be auto-clicked');

        // 5. AutoRestartEngine resets liveStartedAt to 0 when entering STARTING
        const eng = new core.AutoRestartEngine({
          isLiveFn: () => false,
          stopLiveFn: () => {},
          startLiveFn: () => {},
          onStateChange: () => {},
          onLogEvent: () => {}
        });
        eng.liveStartedAt = baseNow - 20 * 60 * 1000;
        eng.manualStartLive();
        assert.strictEqual(eng.state, 'STARTING');
        assert.strictEqual(eng.liveStartedAt, 0, 'manualStartLive must reset liveStartedAt to 0');
        eng._clearTimers();

        // 6. Layer 2 domScanner onRestart must check engine.triggerRestriction(...) BEFORE calling closeAnyBlockingDialogs()
        const src = require(process.argv[1]).readFullHookSource();
        const domIdx = src.indexOf('domScanner = core.createDomViolationScanner(');
        assert(domIdx > 0, 'Missing domScanner initialization');
        const domBlock = src.slice(domIdx, domIdx + 650);
        const trigPos = domBlock.indexOf('engine.triggerRestriction(');
        const closePos = domBlock.indexOf('closeAnyBlockingDialogs()');
        assert(trigPos > 0 && closePos > 0, 'Expected both triggerRestriction and closeAnyBlockingDialogs in domScanner');
        assert(trigPos < closePos, 'domScanner onRestart must only call closeAnyBlockingDialogs() AFTER engine.triggerRestriction() returns true!');
        assert(src.includes('EARLY_APPEAL_WINDOW_MS = 15000'), 'Expected 15s early appeal window constant in hook');

        console.log('EARLY_15S_VS_MID_SESSION_ALL_NR_OK');
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("EARLY_15S_VS_MID_SESSION_ALL_NR_OK", res.stdout)

    def test_command_queue_events_rotation_and_launch_page_video_guard(self):
        """Fixes #1, #4, #5 in hook/auto_restart_hook.js:
        - #1: Skip auto ensureVideoLoadedForLibrary(false) on Launch/Home page & rollback video_state on switch failure.
        - #4: Extract FIFO queue from commands.json (with legacy single-cmd fallback) & atomic renameSync claim.
        - #5: Trim events.jsonl in JS preload when exceeding 256KB (keep last 400 lines).
        """
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const core = require(process.argv[1]);

        // #4: extractCommandsFromDoc handles legacy single command AND queued multi-commands
        assert.strictEqual(typeof core.extractCommandsFromDoc, 'function', 'Expected extractCommandsFromDoc export');
        const single = core.extractCommandsFromDoc({ cmd: 'START_LIVE', ts: 1 });
        assert.deepStrictEqual(single.map((c) => c.cmd), ['START_LIVE']);
        const queued = core.extractCommandsFromDoc({
          cmd: 'START_LIVE',
          ts: 2,
          queue: [
            { cmd: 'SWITCH_VIDEO', video_path: 'a.mp4', ts: 1 },
            { cmd: 'START_LIVE', ts: 2 }
          ]
        });
        assert.deepStrictEqual(queued.map((c) => c.cmd), ['SWITCH_VIDEO', 'START_LIVE']);
        assert.strictEqual(queued[0].video_path, 'a.mp4');
        assert.deepStrictEqual(core.extractCommandsFromDoc(null), []);

        // #5: trimJsonlText keeps exact last N non-empty lines with trailing newline
        assert.strictEqual(typeof core.trimJsonlText, 'function', 'Expected trimJsonlText export');
        const lines500 = Array.from({ length: 500 }, (_, i) => JSON.stringify({ i })).join('\n') + '\n';
        const trimmed = core.trimJsonlText(lines500, 400);
        const kept = trimmed.trim().split('\n');
        assert.strictEqual(kept.length, 400);
        assert.strictEqual(JSON.parse(kept[0]).i, 100);
        assert.strictEqual(JSON.parse(kept[399]).i, 499);

        // Source-level wiring verification for #1, #4, #5
        const src = require(process.argv[1]).readFullHookSource();
        assert(src.includes('isMainStudioCanvasReady'), 'Fix #1: Missing isMainStudioCanvasReady guard');
        assert(src.includes('VIDEO_SWITCH_ROLLBACK'), 'Fix #1: Missing VIDEO_SWITCH_ROLLBACK on failed replaceSource');
        assert(src.includes('extractCommandsFromDoc'), 'Fix #4: Preload must dispatch via extractCommandsFromDoc');
        assert(src.includes('commands.claiming.'), 'Fix #4: Preload must atomically claim commands.json via renameSync');
        assert(src.includes('trimJsonlText'), 'Fix #5: appendEventLogSync must rotate events.jsonl via trimJsonlText');

        console.log('FIXES_1_4_5_HOOK_OK');
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("FIXES_1_4_5_HOOK_OK", res.stdout)

    def test_detect_profile_session_leak_blocks_relaunch_without_user_data_dir(self):
        """Fix: When TikTok's auto-updater relaunches a clone profile without --user-data-dir
        (falling back to Studio Goc's %APPDATA%), hook must detect the leak, alert via
        relaunch_leak_alert.json, and refuse to boot into the clone's IPC."""
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const core = require(process.argv[1]);

        assert.strictEqual(typeof core.detectProfileSessionLeak, 'function', 'Expected detectProfileSessionLeak export');

        // 1. Studio Goc (no TT_AUTO_RESTART_PROFILE_ID) -> never leaked
        const rOrig = core.detectProfileSessionLeak({}, ['C:\\Program Files\\TikTok LIVE Studio\\1.43.2\\TikTok LIVE Studio.exe']);
        assert.strictEqual(rOrig.leaked, false);

        // 2. Normal clone profile with matching --user-data-dir -> not leaked
        const udir2 = 'C:\\Users\\pc\\AppData\\Roaming\\TikTokLiveMultiManager\\profiles\\TikTok_Profile_2\\user_data';
        const env2 = {
          TT_AUTO_RESTART_PROFILE_ID: '2',
          TT_AUTO_RESTART_USER_DATA_DIR: udir2,
          TT_AUTO_RESTART_IPC_DIR: udir2 + '\\auto_restart'
        };
        const rOk = core.detectProfileSessionLeak(env2, [
          'C:\\Program Files\\TikTok LIVE Studio\\1.43.2\\TikTok LIVE Studio TikTok_Profile_2.exe',
          '--user-data-dir=' + udir2
        ]);
        assert.strictEqual(rOk.leaked, false, 'Matching clone --user-data-dir must not be flagged as leaked');

        // 3. Exact 13:21:39 bug: Launcher.exe relaunched 1.43.2 with --update_relaunch and DROPPED --user-data-dir!
        const rLeaked = core.detectProfileSessionLeak(env2, [
          'C:\\Program Files\\TikTok LIVE Studio\\1.43.2\\TikTok LIVE Studio.exe',
          '--update_relaunch',
          '--update_launch'
        ]);
        assert.strictEqual(rLeaked.leaked, true, 'Clone relaunched without --user-data-dir MUST be flagged as leaked!');
        assert.strictEqual(rLeaked.profileId, 2);

        // 4. Mismatched --user-data-dir (pointing at Studio Goc) -> leaked!
        const rMismatch = core.detectProfileSessionLeak(env2, [
          'C:\\Program Files\\TikTok LIVE Studio\\1.43.2\\TikTok LIVE Studio.exe',
          '--user-data-dir=C:\\Users\\pc\\AppData\\Roaming\\TikTok LIVE Studio'
        ]);
        assert.strictEqual(rMismatch.leaked, true, 'Mismatched --user-data-dir MUST be flagged as leaked!');

        // 5. Fallback deriving expected user_data from TT_AUTO_RESTART_IPC_DIR when USER_DATA_DIR env is absent
        const rDerived = core.detectProfileSessionLeak(
          { TT_AUTO_RESTART_PROFILE_ID: '2', TT_AUTO_RESTART_IPC_DIR: udir2 + '\\auto_restart' },
          ['C:\\Program Files\\TikTok LIVE Studio\\1.43.2\\TikTok LIVE Studio.exe', '--update_relaunch']
        );
        assert.strictEqual(rDerived.leaked, true);

        // 6. Preload & MultiProfileUI wiring checks
        const preloadSrc = fs.readFileSync(process.argv[1], 'utf8');
        assert(preloadSrc.includes('detectProfileSessionLeak'), 'Preload must call detectProfileSessionLeak');
        assert(preloadSrc.includes('relaunch_leak_alert.json'), 'Preload must write relaunch_leak_alert.json');

        console.log('PROFILE_SESSION_LEAK_GUARD_OK');
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("PROFILE_SESSION_LEAK_GUARD_OK", res.stdout)

        mp_src = (Path(__file__).resolve().parent.parent / "core" / "multi_profile_ui.py").read_text(encoding="utf-8")
        self.assertIn("relaunch_leak_alert.json", mp_src)
        self.assertIn("kill_leaked_relaunch_processes", mp_src)


if __name__ == "__main__":
    unittest.main()
