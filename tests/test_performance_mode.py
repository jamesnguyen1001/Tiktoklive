import subprocess
import unittest
from pathlib import Path

from core.manager_core import default_config


class TestPerformanceMode(unittest.TestCase):
    def test_default_config_has_performance_keys(self):
        cfg = default_config()
        self.assertIn("auto_disable_preview_on_live", cfg)
        self.assertIs(cfg["auto_disable_preview_on_live"], False)
        self.assertIn("optimize_media_hw_decode", cfg)
        self.assertIs(cfg["optimize_media_hw_decode"], True)

    def test_gui_exposes_preview_toggle_hw_decode_and_remove_marquee(self):
        repo = Path(__file__).resolve().parent.parent
        gui_src = (repo / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("auto_disable_preview_on_live", gui_src)
        self.assertIn("optimize_media_hw_decode", gui_src)
        self.assertIn("SET_PREVIEW_OFF", gui_src)
        self.assertIn("SET_PREVIEW_ON", gui_src)
        self.assertIn("REMOVE_MARQUEE_SOURCE", gui_src)
        self.assertIn("btn_toggle_preview", gui_src)

    def test_hook_preview_toggle_hw_decode_and_marquee_cleanup_e2e(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const vm = require('vm');
        const core = require(process.argv[1]);

        async function runTests() {
          // 1. Pure helper buildOptimizedMediaPayload
          assert.strictEqual(typeof core.buildOptimizedMediaPayload, 'function', 'Expected buildOptimizedMediaPayload export');
          const p1 = core.buildOptimizedMediaPayload(
            { file: 'old.mp4', enableHW: false },
            'D:\\v\\new.mp4',
            { shouldLoop: false, optimizeHwDecode: true }
          );
          assert.strictEqual(p1.file, 'D:\\v\\new.mp4');
          assert.strictEqual(p1.seek, 0);
          assert.strictEqual(p1.loop, false);
          assert.strictEqual(p1.replayAtStartLive, true);
          assert.strictEqual(p1.enableHW, true);

          const p2 = core.buildOptimizedMediaPayload(
            { file: 'old.mp4', enableHW: false },
            'D:\\v\\new.mp4',
            { shouldLoop: true, optimizeHwDecode: false }
          );
          assert.strictEqual(p2.enableHW, false);
          assert.strictEqual(p2.loop, true);

          // 2. Isolated Main-World VM E2E
          const src = fs.readFileSync(process.argv[1], 'utf8');
          assert(src.includes('MANUALLY_CONTROL_CANVAS_PREVIEW_OFF'), 'Missing preview off PubSub topic');
          assert(src.includes('MANUALLY_CONTROL_CANVAS_PREVIEW_ON'), 'Missing preview on PubSub topic');
          assert(src.includes('REMOVE_MARQUEE_SOURCE'), 'Missing REMOVE_MARQUEE_SOURCE command');

          const coreMatch = src.match(/function createCoreModule\(\)\s*\{[\s\S]*?\n\}/);
          const sIdx = src.indexOf('const mainWorldScript = `');
          const bodyStart = sIdx + 'const mainWorldScript = `'.length;
          const bodyEnd = src.lastIndexOf('`;');
          const mainWorldBody = src.slice(bodyStart, bodyEnd)
            .replace(/\\`/g, '`')
            .replace(/\\\$\{/g, '${')
            .replace(/\\\\/g, '\\')
            .replace('${createCoreModule.toString()}', () => coreMatch[0])
            .replace('${HOOK_VERSION}', core.HOOK_VERSION);

          let canvasPreviewOn = true;
          let isLiveMock = false;
          const pubTopics = [];
          const removedIds = [];
          const addedSpecs = [];
          const replacedSpecs = [];
          const messageListeners = [];
          const intervals = [];
          const posted = [];

          const sceneData = {
            v1: { id: 'v1', name: 'Video', type: 'media', payload: { file: 'D:\\v\\a.mp4', enableHW: false, loop: false } },
            mq1: { id: 'mq1', name: 'Live Marquee', type: 'browser', payload: { url: 'http://127.0.0.1:18765/marquee' } }
          };

          const mockSvc = {
            app: {
              mainPageMode: { get: async () => 'MAIN', getSnapshot: () => 'MAIN' },
              canvasPreviewOn: { getSnapshot: () => canvasPreviewOn }
            },
            signal: { sub: () => () => {}, pub: () => {} },
            source: {
              sceneSource: { getSnapshot: () => ({ s1: { data: sceneData, order: Object.keys(sceneData) } }) },
              currentScene: { getSnapshot: () => 's1' },
              addSource: async (spec) => {
                addedSpecs.push(spec);
                sceneData.img1 = Object.assign({ id: 'img1' }, spec);
                return { id: 'img1', result: true };
              },
              replaceSource: async (id, spec) => {
                replacedSpecs.push({ id, spec });
                sceneData[id] = Object.assign({ id }, spec);
                return { result: true };
              },
              updateSource: async () => ({ result: true }),
              removeSource: async (id) => {
                removedIds.push(id);
                delete sceneData[id];
                return { result: true };
              },
              dragSource: async () => ({ result: true }),
              fullScreenSource: async () => ({ result: true }),
              toggleVisible: async () => ({ result: true })
            },
            room: { isBanned: { getSnapshot: () => false } },
            user: { anchorInfo: { getSnapshot: () => ({ display_id: 'perf_host' }) } }
          };

          const ctx = vm.createContext({
            console, Date, Math, JSON, String, Number, Boolean, Array, Object, Set, Map, WeakSet, RegExp, Promise, Error, Function,
            encodeURIComponent,
            setInterval: (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; },
            clearInterval: () => {},
            setTimeout: (fn, ms) => {
              if (ms === 2500) return 1; // ignore pill timer
              return setTimeout(fn, Math.min(ms, 30));
            },
            clearTimeout,
            location: { href: 'file:///C:/Program%20Files/TikTok%20LIVE%20Studio/1.41.2/resources/app/html/main/index.html' },
            document: {
              body: { appendChild: () => {} },
              getElementById: () => null,
              createElement: () => ({ style: {}, addEventListener: () => {} }),
              querySelector: (sel) => (isLiveMock && sel === '[class*="living-"]' ? {} : null),
              querySelectorAll: () => []
            },
            MutationObserver: class { observe() {} disconnect() {} },
            PubSub: {
              publishSync: (topic) => {
                pubTopics.push(topic);
                if (topic.endsWith('MANUALLY_CONTROL_CANVAS_PREVIEW_OFF')) canvasPreviewOn = false;
                if (topic.endsWith('MANUALLY_CONTROL_CANVAS_PREVIEW_ON')) canvasPreviewOn = true;
                return true;
              }
            },
            service: mockSvc,
            window: null,
            globalThis: null
          });
          ctx.window = ctx;
          ctx.globalThis = ctx;
          ctx.postMessage = (msg) => { posted.push(msg); };
          ctx.addEventListener = (ev, fn) => { if (ev === 'message') messageListeners.push(fn); };

          vm.runInContext(mainWorldBody, ctx);

          // Enable auto_disable_preview_on_live + optimize_media_hw_decode
          for (const fn of messageListeners) {
            fn({
              data: {
                __source: 'TT_AUTO_RESTART_PRELOAD',
                type: 'SYNC_CONFIG',
                payload: { auto_disable_preview_on_live: true, optimize_media_hw_decode: true }
              }
            });
          }

          // Transition IDLE -> LIVE -> should auto-turn preview OFF
          isLiveMock = true;
          for (const it of intervals) it.fn();
          await new Promise((r) => setTimeout(r, 80));
          assert.strictEqual(canvasPreviewOn, false, 'Expected preview to turn OFF automatically on LIVE');
          assert(pubTopics.includes('WIN_MAIN.MANUALLY_CONTROL_CANVAS_PREVIEW_OFF'));

          // Transition LIVE -> IDLE -> should auto-restore preview ON
          isLiveMock = false;
          for (const it of intervals) it.fn();
          await new Promise((r) => setTimeout(r, 80));
          assert.strictEqual(canvasPreviewOn, true, 'Expected preview to restore ON when LIVE stops');
          assert(pubTopics.includes('WIN_MAIN.MANUALLY_CONTROL_CANVAS_PREVIEW_ON'));

          // Manual SET_PREVIEW_OFF / SET_PREVIEW_ON commands
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'SET_PREVIEW_OFF' } } });
          }
          assert.strictEqual(canvasPreviewOn, false);
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'SET_PREVIEW_ON' } } });
          }
          assert.strictEqual(canvasPreviewOn, true);

          // SWITCH_VIDEO sets enableHW: true
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'SWITCH_VIDEO', video_path: 'D:\\v\\b.mp4', video_name: 'b.mp4', total_count: 2 } } });
          }
          await new Promise((r) => setTimeout(r, 40));
          assert.strictEqual(replacedSpecs[0].spec.payload.enableHW, true, 'Expected enableHW: true on switched video');

          // APPLY_HIDDEN_IMAGE sets deactiveWhenNotShow: true
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'APPLY_HIDDEN_IMAGE', image_path: 'D:\\img\\1.png', image_name: '1.png' } } });
          }
          await new Promise((r) => setTimeout(r, 80));
          assert.strictEqual(addedSpecs[0].deactiveWhenNotShow, true, 'Expected deactiveWhenNotShow: true on hidden Image');

          // REMOVE_MARQUEE_SOURCE removes Live Marquee browser source to save RAM
          for (const fn of messageListeners) {
            fn({ data: { __source: 'TT_AUTO_RESTART_PRELOAD', type: 'EXEC_COMMAND', payload: { cmd: 'REMOVE_MARQUEE_SOURCE' } } });
          }
          await new Promise((r) => setTimeout(r, 40));
          assert.deepStrictEqual(removedIds, ['mq1']);

          // Heartbeat reports canvas_preview_on in state.json
          for (const it of intervals) it.fn();
          const stMsg = posted.filter((m) => m && m.type === 'WRITE_STATE').pop();
          assert.strictEqual(stMsg.payload.canvas_preview_on, true);

          console.log('PERFORMANCE_MODE_E2E_OK');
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
        self.assertIn("PERFORMANCE_MODE_E2E_OK", res.stdout)

    def test_system_monitor_reads_cpu_ram_and_formats_health_badge(self):
        from core.system_monitor import SystemHealthMonitor, format_system_health_badge

        txt_ok, col_ok = format_system_health_badge(32.4, 8.2, 16.0, 51.2)
        self.assertIn("CPU 32%", txt_ok)
        self.assertIn("8.2/16.0 GB", txt_ok)
        self.assertEqual(col_ok, "#00e676")

        txt_hi, col_hi = format_system_health_badge(82.0, 11.0, 16.0, 68.7)
        self.assertIn("CPU 82%", txt_hi)
        self.assertEqual(col_hi, "#ffb800")

        txt_crit, col_crit = format_system_health_badge(95.0, 15.1, 16.0, 94.3)
        self.assertIn("QUÁ TẢI", txt_crit)
        self.assertEqual(col_crit, "#ff3b5c")

        mon = SystemHealthMonitor()
        s1 = mon.sample()
        s2 = mon.sample()
        self.assertGreater(s2["ram_total_gb"], 0.0)
        self.assertGreaterEqual(s2["ram_pct"], 0.0)
        self.assertLessEqual(s2["ram_pct"], 100.0)
        self.assertGreaterEqual(s2["cpu_pct"], 0.0)
        self.assertLessEqual(s2["cpu_pct"], 100.0)

        gui_src = (Path(__file__).resolve().parent.parent / "tiktok_auto_restart.py").read_text(encoding="utf-8")
        self.assertIn("SystemHealthMonitor", gui_src)
        self.assertIn("lbl_sys_health", gui_src)

    def test_hook_mutation_filter_and_state_write_dirty_gate(self):
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const core = require(process.argv[1]);

        // 1. MutationObserver overlay filter
        assert.strictEqual(typeof core.isMutationLikelyOverlay, 'function', 'Expected isMutationLikelyOverlay export');
        const fakeBody = { nodeType: 1, tagName: 'BODY' };
        const chatList = { nodeType: 1, tagName: 'DIV', className: 'chat-list-abc', parentNode: {} };
        const chatItem = { nodeType: 1, tagName: 'DIV', className: 'comment-row-123', parentNode: chatList, getAttribute: () => null };
        const textNode = { nodeType: 3, parentNode: chatList };
        const modalNode = { nodeType: 1, tagName: 'DIV', className: 'TiktokModal-xyz', parentNode: chatList, getAttribute: () => null };
        const alertNode = { nodeType: 1, tagName: 'DIV', className: 'box', parentNode: chatList, getAttribute: (k) => (k === 'role' ? 'alertdialog' : null) };
        const iframeCaptcha = { nodeType: 1, tagName: 'IFRAME', className: '', parentNode: chatList, getAttribute: () => null };
        const bodyPortalDiv = { nodeType: 1, tagName: 'DIV', className: 'portal-root', parentNode: fakeBody, getAttribute: () => null };

        // Normal chat comment & text nodes MUST be skipped
        assert.strictEqual(core.isMutationLikelyOverlay({ target: chatList, addedNodes: [chatItem, textNode] }, fakeBody), false);
        // Modals, alerts, iframes, and direct body portals MUST trigger scan
        assert.strictEqual(core.isMutationLikelyOverlay({ target: chatList, addedNodes: [modalNode] }, fakeBody), true);
        assert.strictEqual(core.isMutationLikelyOverlay({ target: chatList, addedNodes: [alertNode] }, fakeBody), true);
        assert.strictEqual(core.isMutationLikelyOverlay({ target: chatList, addedNodes: [iframeCaptcha] }, fakeBody), true);
        assert.strictEqual(core.isMutationLikelyOverlay({ target: fakeBody, addedNodes: [bodyPortalDiv] }, fakeBody), true);

        // 2. State write dirty-check gate (reduces SSD writes while keeping heartbeat < 6s)
        assert.strictEqual(typeof core.createStateWriteGate, 'function', 'Expected createStateWriteGate export');
        let fakeNow = 10000;
        const gate = core.createStateWriteGate(4000, () => fakeNow);

        const baseSnap = {
          status: 'LIVE',
          is_live: true,
          enabled: true,
          countdown_remaining: 0,
          restart_count_total: 1,
          canvas_preview_on: false,
          live_stats: { duration: '00:01:00', viewers: 10, peak_viewers: 10 },
          channel_info: { unique_id: 'demo', follower_count: 500 },
          last_updated_ts: fakeNow
        };
        assert.strictEqual(gate.shouldWrite(baseSnap), true, 'First write must pass');

        // 1.5s later, only last_updated_ts and duration changed -> SKIP SSD write!
        fakeNow += 1500;
        assert.strictEqual(
          gate.shouldWrite(Object.assign({}, baseSnap, { live_stats: { duration: '00:01:01', viewers: 10, peak_viewers: 10 }, last_updated_ts: fakeNow })),
          false,
          'Unchanged steady state within heartbeat window should skip SSD write'
        );

        // Viewers changed 10 -> 15 -> WRITE IMMEDIATELY!
        fakeNow += 500;
        assert.strictEqual(
          gate.shouldWrite(Object.assign({}, baseSnap, { live_stats: { duration: '00:01:02', viewers: 15, peak_viewers: 15 }, last_updated_ts: fakeNow })),
          true,
          'Viewer count change must write immediately'
        );

        // 1.5s later unchanged -> SKIP
        fakeNow += 1500;
        assert.strictEqual(
          gate.shouldWrite(Object.assign({}, baseSnap, { live_stats: { duration: '00:01:03', viewers: 15, peak_viewers: 15 }, last_updated_ts: fakeNow })),
          false
        );

        // 4.1s after last write unchanged -> WRITE heartbeat to keep <6s alive!
        fakeNow += 2600;
        assert.strictEqual(
          gate.shouldWrite(Object.assign({}, baseSnap, { live_stats: { duration: '00:01:06', viewers: 15, peak_viewers: 15 }, last_updated_ts: fakeNow })),
          true,
          'Heartbeat interval elapsed must write to keep connection alive'
        );

        // Verify Main World uses both helpers
        const src = fs.readFileSync(process.argv[1], 'utf8');
        assert(src.includes('core.isMutationLikelyOverlay('), 'Main World observer must use isMutationLikelyOverlay');
        assert(src.includes('core.createStateWriteGate('), 'Main World heartbeat must use createStateWriteGate');

        console.log('PACKAGE2_HOOK_PERF_OK');
        """
        res = subprocess.run(
            ["node", "-e", script, str(hook_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
        self.assertIn("PACKAGE2_HOOK_PERF_OK", res.stdout)

    def test_manual_start_awaits_hidden_image_setup_before_start_stream(self):
        """Regression: manualStartLive() must await hidden image add/top-layer/fullscreen/hide BEFORE starting LIVE."""
        hook_js = Path(__file__).resolve().parent.parent / "hook" / "auto_restart_hook.js"
        script = r"""
        const assert = require('assert');
        const fs = require('fs');
        const core = require(process.argv[1]);

        (async () => {
          const order = [];
          const eng = new core.AutoRestartEngine({
            config: {
              hidden_image_enabled: true,
              hidden_image_library_dir: 'C:/imgs',
              video_library_dir: 'C:/vids'
            },
            videoPreloadDelayMs: 0,
            ensureHiddenImageBeforeStartFn: () => new Promise((resolve) => {
              order.push('hidden_img_begin');
              setTimeout(() => {
                order.push('hidden_img_done');
                resolve({ ok: true });
              }, 80);
            }),
            ensureVideoBeforeStartFn: async () => {
              order.push('video_done');
              return { switched: false, alreadyValid: true };
            },
            startLiveFn: () => {
              order.push('start_live');
            }
          });

          eng.manualStartLive();
          await new Promise((r) => setTimeout(r, 140));
          assert.deepStrictEqual(
            order,
            ['hidden_img_begin', 'video_done', 'hidden_img_done', 'start_live'],
            'startLiveFn must wait until ensureHiddenImageBeforeStartFn finishes! Got: ' + JSON.stringify(order)
          );

          // Cancellation during pending hidden image setup must abort startLiveFn
          const cancelOrder = [];
          const eng2 = new core.AutoRestartEngine({
            config: {
              hidden_image_enabled: true,
              hidden_image_library_dir: 'C:/imgs',
              video_library_dir: ''
            },
            ensureHiddenImageBeforeStartFn: () => new Promise((resolve) => {
              cancelOrder.push('hidden_img_begin');
              setTimeout(() => {
                cancelOrder.push('hidden_img_done');
                resolve({ ok: true });
              }, 80);
            }),
            startLiveFn: () => {
              cancelOrder.push('start_live_SHOULD_NOT_FIRE');
            }
          });
          eng2.manualStartLive();
          setTimeout(() => eng2.manualStopLive(), 20);
          await new Promise((r) => setTimeout(r, 140));
          assert(!cancelOrder.includes('start_live_SHOULD_NOT_FIRE'), 'manualStopLive must cancel pending startLiveFn');

          // Main-World must wire ensureHiddenImageBeforeStartFn and reqId roundtrip
          const src = fs.readFileSync(process.argv[1], 'utf8');
          assert(src.includes('ensureHiddenImageBeforeStartFn:'), 'Main World must pass ensureHiddenImageBeforeStartFn');
          assert(src.includes('HIDDEN_IMAGE_SWITCH_FAILED'), 'Preload must notify Main World on hidden image failure');

          console.log('HIDDEN_IMAGE_START_RACE_FIXED_OK');
          process.exit(0);
        })().catch((err) => {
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
        self.assertIn("HIDDEN_IMAGE_START_RACE_FIXED_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
