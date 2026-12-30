"use strict";

/**
 * TikTok LIVE Studio Main-World Controller (injected via webFrame.executeJavaScript).
 * Runs in the page Main World with direct access to TikTok PubSub, service.source, and DOM.
 * Pure JavaScript (no template-string escaping) so Node/IDE can syntax-check it natively.
 */

function runMainWorldHook(createCoreModule) {
  if (window.__TT_AUTO_RESTART_INSTALLED__) return;
  const core = createCoreModule();
  if (!core.isMainStudioWindow([], location.href)) {
    return;
  }
  window.__TT_AUTO_RESTART_INSTALLED__ = true;

  function postToPreload(type, payload) {
    window.postMessage({ __source: 'TT_AUTO_RESTART_MAIN_WORLD', type, payload }, '*');
  }

  // Hash-independent LIVE status detection
  function checkIsCurrentlyLive() {
    try {
      // 1. Check hash-independent living button or duration badge
      const livingBtn = document.querySelector('[class*="living-"]');
      const durationEl = document.querySelector('[class*="live-btn-duration-"]');
      if (livingBtn || durationEl) return true;

      // 2. Check start button presence
      const startBtn = document.querySelector('[data-testid="main-start-live-button"]');
      if (startBtn) return false;

      // 3. Fallback to window.service if available
      if (window.service && window.service.room && window.service.room.liveStatus) {
        const snap = window.service.room.liveStatus.getSnapshot && window.service.room.liveStatus.getSnapshot();
        if (snap === 1 || snap === 'living') return true;
      }
    } catch (_) {}
    return false;
  }

  let domScanner = null;
  function getAppealTimingOpts() {
    const eng = typeof window !== 'undefined' ? window.__TT_AUTO_RESTART_ENGINE__ : null;
    return {
      liveStartedAt: eng ? eng.liveStartedAt : 0,
      nowMs: Date.now(),
      earlyAppealWindowMs: core.EARLY_APPEAL_WINDOW_MS || 15000,
      engineState: eng ? eng.state : ''
    };
  }
  function closeAnyBlockingDialogs() {
    try {
      const eng = typeof window !== 'undefined' ? window.__TT_AUTO_RESTART_ENGINE__ : null;
      const preserveAppeal =
        (eng && eng.state === 'PAUSED_FATAL') ||
        core.isWithinEarlyAppealWindow(
          eng ? eng.liveStartedAt : 0,
          Date.now(),
          core.EARLY_APPEAL_WINDOW_MS || 15000,
          eng ? eng.state : ''
        );
      core.dismissBlockingDialogsInDoc(document, { preserveAppealModals: preserveAppeal });
      if (domScanner) {
        domScanner.markExistingAsStale(document);
      }
    } catch (_) {}
  }

  let actionFallbackTimers = [];
  function clearActionFallbackTimers() {
    for (const id of actionFallbackTimers) {
      clearTimeout(id);
    }
    actionFallbackTimers = [];
  }
  function scheduleActionFallback(fn, delayMs) {
    const id = setTimeout(() => {
      actionFallbackTimers = actionFallbackTimers.filter((x) => x !== id);
      fn();
    }, delayMs);
    actionFallbackTimers.push(id);
    return id;
  }

  function performStopLive() {
    clearActionFallbackTimers();
    closeAnyBlockingDialogs();
    scheduleActionFallback(() => {
      closeAnyBlockingDialogs();
    }, 1500);
    let pubSubDispatched = false;
    // Primary method: Internal PubSub direct stop (publish ONLY ONCE to MAIN_PROCESS.STOP_STREAM)
    if (window.PubSub && typeof window.PubSub.publishSync === 'function') {
      pubSubDispatched = Boolean(window.PubSub.publishSync('MAIN_PROCESS.STOP_STREAM'));
    } else if (window.PubSub && typeof window.PubSub.publish === 'function') {
      pubSubDispatched = Boolean(window.PubSub.publish('MAIN_PROCESS.STOP_STREAM'));
    }

    // Fallback after 3.5s ONLY if still live
    scheduleActionFallback(() => {
      if (!checkIsCurrentlyLive()) return;
      const livingBtn = document.querySelector('[class*="living-"]');
      if (livingBtn) livingBtn.click();
      scheduleActionFallback(() => {
        const allBtns = Array.from(document.querySelectorAll('button'));
        const confirmEnd = allBtns.find((b) => {
          const t = (b.innerText || '').trim().toLowerCase();
          return t === 'kết thúc' || t === 'kết thúc ngay' || t === 'end' || t === 'end now' || t === 'end live';
        });
        if (confirmEnd) confirmEnd.click();
      }, 700);
    }, 3500);
  }

  function performStartLive() {
    clearActionFallbackTimers();
    closeAnyBlockingDialogs();
    let pubSubDispatched = false;
    // Primary method: Internal PubSub direct start (publish ONLY ONCE to MAIN_PROCESS.START_STREAM!)
    if (window.PubSub && typeof window.PubSub.publishSync === 'function') {
      pubSubDispatched = Boolean(window.PubSub.publishSync('MAIN_PROCESS.START_STREAM'));
    } else if (window.PubSub && typeof window.PubSub.publish === 'function') {
      pubSubDispatched = Boolean(window.PubSub.publish('MAIN_PROCESS.START_STREAM'));
    }

    // If PubSub already dispatched to the subscribed handler, do NOT also click main-start-live-button
    // (clicking main-start-live-button while checkGoLivePermission is in flight causes a duplicate room creation!)
    scheduleActionFallback(() => {
      if (checkIsCurrentlyLive()) return;
      if (!pubSubDispatched) {
        const startBtn = document.querySelector('[data-testid="main-start-live-button"]');
        if (startBtn && !startBtn.disabled) {
          startBtn.click();
        }
      }
      // If a confirmation modal or "Hiện bạn đang LIVE -> Tiếp tục phát LIVE" dialog popped up, click its primary button
      scheduleActionFallback(() => {
        if (checkIsCurrentlyLive()) return;
        const modalBtns = Array.from(document.querySelectorAll('[class*="Modal"] button, [class*="Dialog"] button, button[class*="gradient"]'));
        const goBtn = modalBtns.find((b) => {
          if (b.getAttribute('data-testid') === 'main-start-live-button') return false;
          const t = (b.innerText || '').trim().toLowerCase();
          return t === 'tiếp tục phát live' || t === 'continue live' || t === 'phát live' || t === 'bắt đầu live' || t === 'go live';
        });
        if (goBtn && !goBtn.disabled) goBtn.click();
      }, 1500);
    }, 3000);
  }

  let cachedStudioService = null;
  let cachedRequestClient = null;
  function probeWebpackCache() {
    try {
      const chunks = globalThis.webpackChunk_ttfe_tiktok_live_studio;
      if (!Array.isArray(chunks)) return null;
      let wpRequire = null;
      chunks.push([['__tt_ar_svc_probe_' + Date.now() + '_' + Math.random().toString(36).slice(2, 6)], {}, (req) => { wpRequire = req; }]);
      return wpRequire && wpRequire.c ? wpRequire.c : null;
    } catch (_) {
      return null;
    }
  }

  function resolveStudioService() {
    try {
      if (cachedStudioService && cachedStudioService.source && typeof cachedStudioService.source.updateSource === 'function') {
        return cachedStudioService;
      }
      if (window.service && window.service.source && typeof window.service.source.updateSource === 'function') {
        cachedStudioService = window.service;
        return cachedStudioService;
      }
      const cache = probeWebpackCache();
      if (cache) {
        for (const mod of Object.values(cache)) {
          const cand = mod && mod.exports && (mod.exports.default || mod.exports);
          if (cand && cand.source && typeof cand.source.updateSource === 'function' && cand.source.sceneSource) {
            cachedStudioService = cand;
            return cachedStudioService;
          }
        }
      }
    } catch (_) {}
    return null;
  }

  function resolveAppSignalService() {
    try {
      const svc = resolveStudioService() || window.service;
      if (svc && svc.app && svc.app.mainPageMode) {
        return svc;
      }
      const cache = probeWebpackCache();
      if (cache) {
        for (const mod of Object.values(cache)) {
          const cand = mod && mod.exports && (mod.exports.default || mod.exports);
          if (cand && cand.app && cand.app.mainPageMode && cand.signal && typeof cand.signal.pub === 'function') {
            return cand;
          }
        }
      }
    } catch (_) {}
    return null;
  }

  async function readMainPageMode(svc) {
    try {
      if (!svc || !svc.app || !svc.app.mainPageMode) return '';
      if (typeof svc.app.mainPageMode.get === 'function') {
        const m = await svc.app.mainPageMode.get();
        if (m) return String(m);
      }
      if (typeof svc.app.mainPageMode.getSnapshot === 'function') {
        const m = svc.app.mainPageMode.getSnapshot();
        if (m) return String(m);
      }
      if (typeof svc.app.mainPageMode === 'string') return svc.app.mainPageMode;
    } catch (_) {}
    return '';
  }

  function clickLaunchGoLiveButtonFallback() {
    try {
      if (document.querySelector('[data-testid="main-start-live-button"]')) return false;
      const isVisibleBtn = (el) => {
        if (!el || el.disabled || typeof el.click !== 'function') return false;
        if (typeof el.getBoundingClientRect === 'function') {
          const r = el.getBoundingClientRect();
          if (!r || r.width < 20 || r.height < 15) return false;
        }
        return true;
      };
      const selectors = [
        'button[class*="go-live-button"]',
        'button[class*="goLiveButton"]',
        '[class*="go-live-button"] button',
        '[class*="goLiveBtn"] button',
        '[class*="go-live-button"]'
      ];
      for (const sel of selectors) {
        const list = typeof document.querySelectorAll === 'function' ? document.querySelectorAll(sel) : [];
        for (const btn of list) {
          if (isVisibleBtn(btn)) {
            btn.click();
            return true;
          }
        }
      }
      // Text-based fallback inside Launch plugin container
      const scopeBtns = typeof document.querySelectorAll === 'function'
        ? document.querySelectorAll('[class*="launch-container"] button, [data-plugin-lsrt-scope="launch"] button, [data-plugin-lsrt-scope="launch"] [role="button"]')
        : [];
      for (const btn of scopeBtns) {
        if (!isVisibleBtn(btn)) continue;
        const txt = String(btn.innerText || btn.textContent || '').trim();
        if (/^(gos*live|pháts*live|bắts*đầus*live)/i.test(txt)) {
          btn.click();
          return true;
        }
      }
    } catch (_) {}
    return false;
  }

  async function ensureMainStudioReady() {
    try {
      if (checkIsCurrentlyLive()) return { ok: true, alreadyInMain: true };
      const svc = resolveAppSignalService();
      let mode = await readMainPageMode(svc);

      if (mode === 'MAIN' && document.querySelector('[data-testid="main-start-live-button"]')) {
        return { ok: true, alreadyInMain: true };
      }

      if (mode === 'LOADING') {
        const waitEnd = Date.now() + 8000;
        while (Date.now() < waitEnd) {
          await new Promise((r) => setTimeout(r, 250));
          mode = await readMainPageMode(resolveAppSignalService() || svc);
          if (mode && mode !== 'LOADING') break;
        }
      }

      if (mode === 'LOGIN') {
        return {
          ok: false,
          blocked: 'LOGIN',
          reason: 'TikTok LIVE Studio đang ở màn hình Đăng nhập (LOGIN) — hãy đăng nhập tài khoản trước rồi bấm Phát LIVE.'
        };
      }

      let enteredFromLaunch = false;
      let attempts = 0;
      let signalPubs = 0;
      let domClicks = 0;
      const curSvc = resolveAppSignalService() || svc;
      const needsLaunchClick =
        (mode && mode !== 'MAIN') ||
        (!mode && !document.querySelector('[data-testid="main-start-live-button"]'));

      if (needsLaunchClick) {
        postToPreload('APPEND_EVENT', {
          eventType: 'ENTERING_MAIN_STUDIO',
          message: 'Phát hiện TikTok LIVE Studio đang ở màn hình khởi động (Go LIVE →) -> Tự động bấm vào giao diện Studio chính...',
          extra: { mode: mode || 'unknown' }
        });

        const retryIntervalMs =
          engine && engine.launchRetryIntervalMs !== undefined && Number.isFinite(Number(engine.launchRetryIntervalMs))
            ? Math.max(50, Number(engine.launchRetryIntervalMs))
            : 1200;
        const tryEnterMainOnce = () => {
          attempts += 1;
          const sNow = resolveAppSignalService() || curSvc;
          if (sNow && sNow.signal && typeof sNow.signal.pub === 'function') {
            try {
              sNow.signal.pub('intl.ttls.launch.goLiveButtonClick');
              signalPubs += 1;
            } catch (_) {}
          }
          if (clickLaunchGoLiveButtonFallback()) {
            domClicks += 1;
          }
        };

        tryEnterMainOnce();
        let lastTryTs = Date.now();
        const mainDeadline = Date.now() + 20000;
        const pollStepMs = Math.min(250, Math.max(25, Math.floor(retryIntervalMs / 2)));

        while (Date.now() < mainDeadline) {
          const mNow = await readMainPageMode(resolveAppSignalService() || curSvc);
          if (mNow === 'MAIN' || document.querySelector('[data-testid="main-start-live-button"]')) {
            mode = 'MAIN';
            enteredFromLaunch = true;
            break;
          }
          if (mNow === 'LOGIN') {
            return {
              ok: false,
              blocked: 'LOGIN',
              reason: 'TikTok LIVE Studio yêu cầu đăng nhập tài khoản trước khi vào Studio chính.'
            };
          }
          if (Date.now() - lastTryTs >= retryIntervalMs) {
            lastTryTs = Date.now();
            tryEnterMainOnce();
          }
          await new Promise((r) => setTimeout(r, pollStepMs));
        }

        if (!enteredFromLaunch) {
          return {
            ok: false,
            blocked: 'LAUNCH_TIMEOUT',
            reason: 'Không vượt qua được màn hình khởi động (Go LIVE →) sau 20s — hãy kiểm tra quyền LIVE hoặc bấm Go LIVE thủ công.'
          };
        }
      }

      const btnDeadline = Date.now() + 10000;
      while (Date.now() < btnDeadline) {
        if (checkIsCurrentlyLive() || document.querySelector('[data-testid="main-start-live-button"]')) {
          break;
        }
        await new Promise((r) => setTimeout(r, 200));
      }

      if (enteredFromLaunch) {
        const settleMs =
          engine && engine.mainStudioSettleMs !== undefined && Number.isFinite(Number(engine.mainStudioSettleMs))
            ? Math.max(0, Number(engine.mainStudioSettleMs))
            : 1200;
        if (settleMs > 0) {
          await new Promise((r) => setTimeout(r, settleMs));
        }
        postToPreload('APPEND_EVENT', {
          eventType: 'ENTERED_MAIN_STUDIO',
          message: 'Đã vào giao diện Studio chính thành công -> Chuẩn bị nạp video & Phát LIVE!',
          extra: { attempts, signal_pubs: signalPubs, dom_clicks: domClicks }
        });
      }
      return { ok: true, entered: enteredFromLaunch };
    } catch (_) {
      return { ok: true, entered: false };
    }
  }

  function resolveStudioRequestClient() {
    try {
      if (cachedRequestClient && typeof cachedRequestClient.post === 'function') {
        return cachedRequestClient;
      }
      const cache = probeWebpackCache();
      if (cache) {
        for (const mod of Object.values(cache)) {
          const req = mod && mod.exports && mod.exports.request;
          if (req && typeof req.post === 'function' && typeof req.get === 'function') {
            cachedRequestClient = req;
            return cachedRequestClient;
          }
        }
      }
    } catch (_) {}
    return null;
  }

  let cachedChatMsgBuilder = null;
  function resolveChatMsgBuilder() {
    try {
      if (typeof cachedChatMsgBuilder === 'function') {
        return cachedChatMsgBuilder;
      }
      const cache = probeWebpackCache();
      if (cache) {
        for (const mod of Object.values(cache)) {
          const exp = mod && mod.exports;
          if (!exp || typeof exp !== 'object') continue;
          for (const val of Object.values(exp)) {
            if (typeof val === 'function') {
              try {
                const srcStr = Function.prototype.toString.call(val);
                if (srcStr.includes('WebcastChatMessage') && srcStr.includes('setContent')) {
                  cachedChatMsgBuilder = val;
                  return cachedChatMsgBuilder;
                }
              } catch (_) {}
            }
          }
        }
      }
    } catch (_) {}
    return null;
  }

  function echoSentChatToStudioUi(svc, resp, fallbackText) {
    try {
      if (!svc || !svc.im || typeof svc.im.sendChatMessage !== 'function') return false;
      const d = (resp && resp.data) || {};
      const anchorSnap = svc.user && svc.user.anchorInfo && typeof svc.user.anchorInfo.getSnapshot === 'function'
        ? (svc.user.anchorInfo.getSnapshot() || {})
        : {};
      const u = d.user || anchorSnap || {};
      const msgId = String(d.msg_id_str || d.msg_id || Date.now());
      const userObj = {
        id: String(u.id_str || u.id || ''),
        displayId: String(u.display_id || u.displayId || ''),
        nickname: String(u.nickname || ''),
        avatarThumbUrlList: (u.avatar_thumb && Array.isArray(u.avatar_thumb.url_list)) ? u.avatar_thumb.url_list : [],
        badgeListList: Array.isArray(u.badge_list) ? u.badge_list : []
      };
      const contentStr = String(d.content || fallbackText || '');
      const builder = resolveChatMsgBuilder();
      if (builder) {
        const built = builder(msgId, userObj, contentStr, []);
        if (built && built.payload) {
          svc.im.sendChatMessage({ type: 'ChatMsg', payload: built.payload, payloadAsU8: built.payloadAsU8 });
          return true;
        }
      }
      const fallbackPayload = {
        common: {
          msgId: msgId,
          anchorPriorityScore: '1000000',
          method: 'WebcastChatMessage'
        },
        user: {
          id: userObj.id,
          displayId: userObj.displayId,
          nickname: userObj.nickname,
          avatarThumb: { urlListList: userObj.avatarThumbUrlList },
          badgeListList: []
        },
        content: contentStr,
        emotesList: []
      };
      svc.im.sendChatMessage({ type: 'ChatMsg', payload: fallbackPayload });
      return true;
    } catch (_) {
      return false;
    }
  }

  function sleepAbortable(ms, abortSignal) {
    return new Promise((resolve) => {
      if (!ms || ms <= 0 || (abortSignal && abortSignal.aborted)) return resolve();
      const step = Math.min(120, ms);
      let elapsed = 0;
      const tick = () => {
        if (abortSignal && abortSignal.aborted) return resolve();
        elapsed += step;
        if (elapsed >= ms) return resolve();
        setTimeout(tick, Math.min(step, ms - elapsed));
      };
      setTimeout(tick, step);
    });
  }

  function findVisibleChatInput() {
    try {
      const selectors = [
        '[class*="comment"] textarea',
        '[class*="comment"] input[type="text"]',
        '[class*="chat"] textarea',
        '[class*="chat"] input[type="text"]',
        '[class*="Comment"] textarea',
        '[class*="Chat"] textarea',
        'textarea[placeholder*="comment" i]',
        'textarea[placeholder*="bình luận" i]',
        'textarea[placeholder*="nói gì" i]',
        'input[placeholder*="comment" i]',
        'input[placeholder*="bình luận" i]'
      ];
      for (const sel of selectors) {
        const el = document.querySelector(sel);
        if (!el || el.disabled) continue;
        const rect = typeof el.getBoundingClientRect === 'function' ? el.getBoundingClientRect() : { width: 100, height: 24 };
        if (rect.width > 0 && rect.height > 0) {
          return el;
        }
      }
    } catch (_) {}
    return null;
  }

  function setNativeInputValue(el, val) {
    try {
      const proto = el.tagName === 'TEXTAREA'
        ? (typeof HTMLTextAreaElement !== 'undefined' ? HTMLTextAreaElement.prototype : null)
        : (typeof HTMLInputElement !== 'undefined' ? HTMLInputElement.prototype : null);
      const desc = proto ? Object.getOwnPropertyDescriptor(proto, 'value') : null;
      if (desc && typeof desc.set === 'function') {
        desc.set.call(el, val);
      } else {
        el.value = val;
      }
      if (typeof el.dispatchEvent === 'function' && typeof Event !== 'undefined') {
        el.dispatchEvent(new Event('input', { bubbles: true }));
      } else if (typeof el.onInputChange === 'function') {
        el.onInputChange(val);
      }
    } catch (_) {
      el.value = val;
    }
  }

  async function typeAndSubmitViaDom(inputEl, text, humanTyping, abortSignal) {
    try {
      if (typeof inputEl.focus === 'function') inputEl.focus();
      if (humanTyping) {
        let acc = '';
        for (let i = 0; i < text.length; i++) {
          if (abortSignal && abortSignal.aborted) {
            setNativeInputValue(inputEl, '');
            return { ok: false, aborted: true };
          }
          acc += text[i];
          setNativeInputValue(inputEl, acc);
          const charDelay = 70 + Math.floor(Math.random() * 100); // 70..170ms per char
          await sleepAbortable(charDelay, abortSignal);
        }
        await sleepAbortable(180 + Math.floor(Math.random() * 220), abortSignal);
      } else {
        setNativeInputValue(inputEl, text);
      }
      if (abortSignal && abortSignal.aborted) {
        setNativeInputValue(inputEl, '');
        return { ok: false, aborted: true };
      }
      // Trigger Enter key submission
      if (typeof inputEl.dispatchEvent === 'function' && typeof KeyboardEvent !== 'undefined') {
        inputEl.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true }));
        inputEl.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
      } else if (typeof inputEl.submit === 'function') {
        inputEl.submit();
      }
      await sleepAbortable(400, abortSignal);
      const remaining = String(inputEl.value || '').trim();
      if (remaining === '') {
        return { ok: true, method: 'dom_typing' };
      }
      // React wrapper did not consume Enter -> clear box so API fallback does not duplicate
      setNativeInputValue(inputEl, '');
      return { ok: false, typedAlready: true };
    } catch (_) {
      return { ok: false };
    }
  }

  async function sendLiveChatMessage(text, meta) {
    const humanTyping = Boolean(meta && meta.humanTyping);
    const abortSignal = (meta && meta.abortSignal) || { aborted: false };
    const kind = (meta && meta.kind) || 'periodic';
    const kindLabel = kind === 'greeting' ? 'Chào mở màn' : (kind === 'manual_test' ? 'Test Chat' : 'Tự động');

    // 1. Try Hybrid Human Typing directly into visible chat box in WIN_MAIN
    let typedAlready = false;
    const chatInput = findVisibleChatInput();
    if (chatInput) {
      const domRes = await typeAndSubmitViaDom(chatInput, text, humanTyping, abortSignal);
      if (domRes && domRes.aborted) return { success: false, aborted: true };
      if (domRes && domRes.ok) {
        postToPreload('APPEND_EVENT', {
          eventType: 'AUTO_CHAT_SENT',
          message: `[${kindLabel} - Gõ DOM] Đã nhắn: "${text}"`,
          extra: { text, kind, method: 'dom_typing' }
        });
        return { success: true, method: 'dom_typing' };
      }
      typedAlready = Boolean(domRes && domRes.typedAlready);
    }

    // 2. Headless / Minimized / Float-chat path: wait natural human typing duration, then call /webcast/room/chat/
    if (humanTyping && !typedAlready) {
      const waitMs = core.computeHumanTypingDelayMs(text);
      await sleepAbortable(waitMs, abortSignal);
    }
    if (abortSignal.aborted) return { success: false, aborted: true };

    const svc = resolveStudioService();
    const reqClient = resolveStudioRequestClient();
    const roomId = svc && svc.room && svc.room.roomId && svc.room.roomId.getSnapshot
      ? svc.room.roomId.getSnapshot()
      : null;
    if (!reqClient || !roomId) {
      const errMsg = !roomId
        ? 'Chưa có room_id (cần đang phát LIVE để gửi chat)'
        : 'Không tìm thấy request client nội bộ của TikTok LIVE Studio';
      postToPreload('APPEND_EVENT', { eventType: 'AUTO_CHAT_ERROR', message: errMsg, extra: { text, kind } });
      return { success: false, error: errMsg };
    }

    try {
      const resp = await reqClient.post(
        '/webcast/room/chat/',
        {
          room_id: String(roomId),
          content: text,
          client_start_timestamp_millisecond: Date.now()
        },
        { headers: { 'content-type': 'application/json;charset=UTF-8' } }
      );
      if (resp && Number(resp.status_code) === 0) {
        try {
          if (typeof globalThis.collectEvent === 'function') {
            globalThis.collectEvent('livesdk_pc_comment_sent', {
              comment: text,
              is_retry: 0,
              is_sticker: 0
            });
          }
        } catch (_) {}
        const uiEchoed = echoSentChatToStudioUi(svc, resp, text);
        postToPreload('APPEND_EVENT', {
          eventType: 'AUTO_CHAT_SENT',
          message: `[${kindLabel} - Ngầm] Đã nhắn: "${text}"`,
          extra: { text, kind, method: 'room_chat_api', room_id: String(roomId), ui_echoed: uiEchoed }
        });
        return { success: true, method: 'room_chat_api', ui_echoed: uiEchoed };
      }
      const promptErr = (resp && resp.data && resp.data.prompts) || `status_code=${resp ? resp.status_code : 'unknown'}`;
      postToPreload('APPEND_EVENT', {
        eventType: 'AUTO_CHAT_ERROR',
        message: `TikTok từ chối gửi chat ("${text}"): ${promptErr}`,
        extra: { text, kind, status_code: resp && resp.status_code }
      });
      return { success: false, error: String(promptErr) };
    } catch (err) {
      const errMsg = err && err.message ? err.message : String(err);
      postToPreload('APPEND_EVENT', {
        eventType: 'AUTO_CHAT_ERROR',
        message: `Lỗi gửi chat ("${text}"): ${errMsg}`,
        extra: { text, kind }
      });
      return { success: false, error: errMsg };
    }
  }

  let lastVideoSwitchTs = 0;
  const pendingEnsureResolvers = new Map();
  let activeEnsureVideoPromise = null;
  let lastAutoEnsureAttemptKey = '';
  let lastAutoEnsureAttemptTs = 0;

  async function switchMediaSourceVideo(videoPath, preferredSourceName, meta) {
    lastVideoSwitchTs = Date.now();
    try {
      const svc = resolveStudioService();
      if (!svc || !svc.source || typeof svc.source.updateSource !== 'function' || !svc.source.sceneSource) {
        const errMsg = 'Không kết nối được service.source nội bộ của TikTok LIVE Studio';
        engine.setVideoSwitchResult('', errMsg);
        postToPreload('APPEND_EVENT', { eventType: 'VIDEO_SWITCH_ERROR', message: errMsg, extra: {} });
        return false;
      }
      const sceneMap = svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : null;
      const curScene = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : null;
      const target = core.findTargetMediaSource(sceneMap, curScene, preferredSourceName);
      if (!target) {
        const errMsg = 'Không tìm thấy nguồn Video/Media trong Scene hiện tại của TikTok LIVE Studio';
        engine.setVideoSwitchResult('', errMsg);
        postToPreload('APPEND_EVENT', { eventType: 'VIDEO_SWITCH_ERROR', message: errMsg, extra: { preferredSourceName } });
        return false;
      }
      const shouldLoop = core.computeVideoSourceLoopFlag({
        switchOnEndEnabled: engine.config.video_switch_on_end_enabled !== false,
        hasLibraryDir: Boolean(String(engine.config.video_library_dir || '').trim()),
        totalVideoCount: Number((meta && meta.totalCount) || 0)
      });
      const nextPayload = core.buildOptimizedMediaPayload(target.payload, videoPath, {
        shouldLoop,
        optimizeHwDecode: engine.config.optimize_media_hw_decode !== false
      });
      const replaceSpec = Object.assign({}, target, { payload: nextPayload });
      let switchMethod = 'replaceSource';
      if (typeof svc.source.replaceSource === 'function') {
        const switchRes = await svc.source.replaceSource(target.id, replaceSpec, { recordHistory: false });
        if (switchRes && switchRes.result === false) {
          const errMsg = 'TikTok LIVE Studio từ chối đổi file video: ' + (switchRes.message || 'replaceSource failed');
          postToPreload('VIDEO_SWITCH_ROLLBACK', { videoPath });
          engine.setVideoSwitchResult('', errMsg);
          postToPreload('APPEND_EVENT', { eventType: 'VIDEO_SWITCH_ERROR', message: errMsg, extra: { source_id: target.id, video_path: videoPath } });
          return false;
        }
      } else {
        switchMethod = 'updateSource';
        await svc.source.updateSource(target.id, { payload: nextPayload });
      }
      const parts = String(videoPath || '').split(/[\\/]/);
      const videoName = (meta && meta.videoName) || parts[parts.length - 1] || videoPath;
      const progress = meta && meta.totalCount ? ` (${meta.playedCount}/${meta.totalCount}${meta.cycleReset ? ' - Vòng mới' : ''})` : '';
      engine.setVideoSwitchResult(videoName, '');
      postToPreload('APPEND_EVENT', {
        eventType: 'VIDEO_SWITCHED',
        message: `Đã đổi nguồn Video '${target.name || target.id}' sang: ${videoName}${progress}`,
        extra: { source_id: target.id, video_path: videoPath, video_name: videoName, method: switchMethod }
      });
      return true;
    } catch (err) {
      const errMsg = 'Lỗi đổi nguồn Video: ' + (err && err.message ? err.message : String(err));
      engine.setVideoSwitchResult('', errMsg);
      postToPreload('APPEND_EVENT', { eventType: 'VIDEO_SWITCH_ERROR', message: errMsg, extra: {} });
      return false;
    }
  }

  function isMainStudioCanvasReady() {
    try {
      if (checkIsCurrentlyLive()) return true;
      return Boolean(document.querySelector('[data-testid="main-start-live-button"]'));
    } catch (_) {
      return false;
    }
  }

  function ensureVideoLoadedForLibrary(forceFromStartLive) {
    if (activeEnsureVideoPromise) return activeEnsureVideoPromise;
    const p = (async () => {
      try {
        if (!forceFromStartLive && !isMainStudioCanvasReady()) {
          return { switched: false, reason: 'not_in_main_studio' };
        }
        const libDir = String((engine && engine.config && engine.config.video_library_dir) || '').trim();
        if (!libDir) return { switched: false, reason: 'no_library' };
        const svc = resolveStudioService();
        if (!svc || !svc.source || !svc.source.sceneSource) {
          return { switched: false, reason: 'no_service' };
        }
        const sceneMap = svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : null;
        const curScene = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : null;
        const prefName = String((engine && engine.config && engine.config.video_source_name) || '').trim();
        const target = core.findTargetMediaSource(sceneMap, curScene, prefName);
        if (!target) {
          return { switched: false, reason: 'no_media_source' };
        }
        const currentFile = String((target.payload && target.payload.file) || '').trim();
        if (!forceFromStartLive) {
          const key = libDir.toLowerCase() + '|' + currentFile.toLowerCase();
          const now = Date.now();
          if (key === lastAutoEnsureAttemptKey && now - lastAutoEnsureAttemptTs < 15000) {
            return { switched: false, reason: 'throttled' };
          }
          lastAutoEnsureAttemptKey = key;
          lastAutoEnsureAttemptTs = now;
        }
        const reqId = 'ev_' + Date.now() + '_' + Math.random().toString(36).slice(2, 7);
        const preloadRes = await new Promise((resolve) => {
          const timer = setTimeout(() => {
            pendingEnsureResolvers.delete(reqId);
            resolve({ needsSwitch: false, timeout: true });
          }, 3000);
          pendingEnsureResolvers.set(reqId, (payload) => {
            clearTimeout(timer);
            resolve(payload || { needsSwitch: false });
          });
          postToPreload('ENSURE_VIDEO_FOR_LIBRARY', { reqId, currentFile });
        });
        if (preloadRes && preloadRes.needsSwitch && preloadRes.videoPath) {
          const switched = await switchMediaSourceVideo(
            preloadRes.videoPath,
            preloadRes.sourceName || prefName || '',
            preloadRes
          );
          if (switched) {
            lastAutoEnsureAttemptKey = '';
            return { switched: true, videoPath: preloadRes.videoPath, videoName: preloadRes.videoName || '' };
          }
          return { switched: false, error: 'switch_failed' };
        }
        if (preloadRes && preloadRes.alreadyValid && typeof svc.source.updateSource === 'function') {
          const desiredLoop = core.computeVideoSourceLoopFlag({
            switchOnEndEnabled: engine.config.video_switch_on_end_enabled !== false,
            hasLibraryDir: true,
            totalVideoCount: Number(preloadRes.totalCount || 0)
          });
          const curLoop = Boolean(target.payload && target.payload.loop);
          const curReplay = Boolean(target.payload && target.payload.replayAtStartLive);
          const wantHw = engine.config.optimize_media_hw_decode !== false;
          const needsHwFix = wantHw && !(target.payload && target.payload.enableHW === true);
          if (curLoop !== desiredLoop || !curReplay || needsHwFix) {
            try {
              const patchPayload = Object.assign({}, target.payload || {}, {
                loop: desiredLoop,
                replayAtStartLive: true
              });
              if (wantHw) patchPayload.enableHW = true;
              await svc.source.updateSource(target.id, { payload: patchPayload });
            } catch (_) {}
          }
        }
        return { switched: false, alreadyValid: Boolean(preloadRes && preloadRes.alreadyValid) };
      } catch (_) {
        return { switched: false };
      }
    })();
    activeEnsureVideoPromise = p;
    p.finally(() => {
      if (activeEnsureVideoPromise === p) activeEnsureVideoPromise = null;
    });
    return p;
  }

  async function applyHiddenFullscreenImage(imagePath, preferredSourceName, meta) {
    try {
      const imgPath = String(imagePath || '').trim();
      if (!imgPath) return false;
      const svc = resolveStudioService();
      if (!svc || !svc.source || !svc.source.sceneSource) {
        postToPreload('APPEND_EVENT', {
          eventType: 'HIDDEN_IMAGE_ERROR',
          message: 'Không kết nối được service.source để thêm/đổi Ảnh Ẩn full màn hình.',
          extra: {}
        });
        return false;
      }
      const sceneMap = svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : null;
      const curScene = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : null;
      const prefName = String(preferredSourceName || '').trim();
      const existing = core.findTargetImageSource(sceneMap, curScene, prefName);

      let targetId = '';
      let targetName = prefName || 'Image';
      let createdNew = false;

      const deactiveHidden = engine && engine.config ? engine.config.optimize_media_hw_decode !== false : true;
      if (existing && existing.id) {
        targetId = existing.id;
        targetName = existing.name || targetName;
        const nextPayload = Object.assign({}, existing.payload || {}, { file: imgPath });
        if (typeof svc.source.replaceSource === 'function') {
          const repRes = await svc.source.replaceSource(
            targetId,
            Object.assign({}, existing, { deactiveWhenNotShow: deactiveHidden, payload: nextPayload }),
            { recordHistory: false }
          );
          if (repRes && repRes.result === false && typeof svc.source.updateSource === 'function') {
            await svc.source.updateSource(targetId, { deactiveWhenNotShow: deactiveHidden, payload: nextPayload });
          }
        } else if (typeof svc.source.updateSource === 'function') {
          await svc.source.updateSource(targetId, { deactiveWhenNotShow: deactiveHidden, payload: nextPayload });
        }
      } else if (typeof svc.source.addSource === 'function') {
        const addSpec = {
          type: 'image',
          name: targetName,
          track: 0,
          visible: true,
          deactiveWhenNotShow: deactiveHidden,
          payload: { file: imgPath }
        };
        const addRes = await svc.source.addSource(addSpec, { recordHistory: true });
        if (addRes && addRes.result === false) {
          postToPreload('APPEND_EVENT', {
            eventType: 'HIDDEN_IMAGE_ERROR',
            message: 'TikTok LIVE Studio từ chối thêm nguồn Ảnh: ' + (addRes.message || 'unknown'),
            extra: { image_path: imgPath }
          });
          return false;
        }
        createdNew = true;
        targetId = (addRes && (addRes.id || addRes.sourceId)) || '';
        if (!targetId) {
          const freshMap = svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : null;
          const freshScene = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : curScene;
          const created = core.findTargetImageSource(freshMap, freshScene, targetName);
          if (created && created.id) targetId = created.id;
        }
      } else {
        postToPreload('APPEND_EVENT', {
          eventType: 'HIDDEN_IMAGE_ERROR',
          message: 'Không có API addSource để tạo nguồn Ảnh mới.',
          extra: {}
        });
        return false;
      }

      if (!targetId) {
        postToPreload('APPEND_EVENT', {
          eventType: 'HIDDEN_IMAGE_ERROR',
          message: 'Không xác định được ID nguồn Ảnh vừa tạo để phóng full màn hình.',
          extra: { image_path: imgPath }
        });
        return false;
      }

      if (createdNew) {
        await new Promise((r) => setTimeout(r, 180));
      }

      // Move Image source to the VERY TOP layer (index 0, above Video and all other sources)
      try {
        const latestMap = svc.source.sceneSource && svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : sceneMap;
        const latestSceneId = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : curScene;
        const latestOrder =
          latestMap && latestSceneId && latestMap[latestSceneId] && Array.isArray(latestMap[latestSceneId].order)
            ? latestMap[latestSceneId].order
            : null;
        const curIdx = latestOrder ? latestOrder.indexOf(targetId) : -1;
        if (typeof svc.source.dragSource === 'function') {
          if (curIdx > 0 || (!latestOrder && createdNew)) {
            await svc.source.dragSource(
              targetId,
              { originPosition: curIdx > 0 ? curIdx : 1, targetPosition: 0 },
              { recordHistory: false }
            );
          }
        } else if (typeof svc.source.getCurrentScene === 'function') {
          const sc = await svc.source.getCurrentScene();
          if (sc && typeof sc.moveToFront === 'function') {
            await sc.moveToFront(targetId);
          }
        }
      } catch (_) {}

      // Make Image fullscreen (cover entire canvas)
      try {
        if (typeof svc.source.fullScreenSource === 'function') {
          const fsRes = await svc.source.fullScreenSource(targetId, 'cover', { recordHistory: false });
          if (fsRes && fsRes.result === false) {
            await svc.source.fullScreenSource(targetId, 'fill', { recordHistory: false });
          }
        } else if (typeof svc.source.stretchSource === 'function') {
          await svc.source.stretchSource(targetId, { recordHistory: false });
        }
      } catch (_) {}

      // Hide the Image source (🙈 visible: false)
      try {
        if (typeof svc.source.toggleVisible === 'function') {
          await svc.source.toggleVisible(targetId, { visible: false, recordHistory: false });
        } else if (typeof svc.source.updateSource === 'function') {
          await svc.source.updateSource(targetId, { visible: false });
        }
      } catch (_) {}

      const parts = imgPath.split(/[\\/]/);
      const imgName = (meta && meta.imageName) || parts[parts.length - 1] || imgPath;
      const progress = meta && meta.totalCount ? ` (${meta.usedCount || 0}/${meta.totalCount}${meta.cycleReset ? ' - Vòng mới' : ''})` : '';
      postToPreload('APPEND_EVENT', {
        eventType: 'HIDDEN_IMAGE_APPLIED',
        message: `Đã ${createdNew ? 'thêm mới' : 'đổi'} Ảnh Ẩn full màn hình '${targetName}' sang: ${imgName}${progress} & ẩn (🙈)`,
        extra: { source_id: targetId, image_path: imgPath, image_name: imgName, created: createdNew }
      });
      return true;
    } catch (err) {
      postToPreload('APPEND_EVENT', {
        eventType: 'HIDDEN_IMAGE_ERROR',
        message: 'Lỗi thêm/ẩn nguồn Ảnh: ' + (err && err.message ? err.message : String(err)),
        extra: {}
      });
      return false;
    }
  }

  let chatEngine = null;
  let imageFlashCtrl = null;
  let activeRestrictionAlert = null;
  let cachedChannelInfo = { unique_id: '', nickname: '', follower_count: null };
  let cachedViolationSummary = { tiktok_record_count: null, unique_id: '', last_fetch_ts: 0 };
  let lastPassportFetchTs = 0;
  let lastCaptchaDomTriggerTs = 0;
  let liveViewersCurrent = null;
  let liveViewersPeak = null;
  const stateWriteGate = core.createStateWriteGate(4000);
  const pendingHiddenImageResolvers = new Map();

  function ensureHiddenImageBeforeStart() {
    const reqId = 'himg_' + Date.now() + '_' + Math.random().toString(36).slice(2, 7);
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        pendingHiddenImageResolvers.delete(reqId);
        resolve({ ok: false, timeout: true });
      }, 3200);
      pendingHiddenImageResolvers.set(reqId, (res) => {
        clearTimeout(timer);
        resolve(res || { ok: false });
      });
      postToPreload('REQUEST_NEXT_HIDDEN_IMAGE', { reqId });
    });
  }

  function readHiddenImageVisible() {
    try {
      const svc = resolveStudioService();
      if (svc && svc.source && svc.source.sceneSource) {
        const sceneMap = svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : null;
        const curScene = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : null;
        const prefName = String((engine && engine.config && engine.config.hidden_image_source_name) || '').trim();
        const target = core.findTargetImageSource(sceneMap, curScene, prefName);
        if (target && target.id) {
          return target.visible !== false;
        }
      }
    } catch (_) {}
    return Boolean(imageFlashCtrl && (imageFlashCtrl.isShowing || imageFlashCtrl.manualShowing));
  }

  function buildCombinedSnapshot(baseSnap) {
    const snap = baseSnap || engine.getStateSnapshot();
    const merged = Object.assign(
      {},
      snap,
      chatEngine ? chatEngine.getSnapshot() : {},
      imageFlashCtrl ? imageFlashCtrl.getSnapshot() : {}
    );
    merged.hook_version = core.HOOK_VERSION;
    merged.canvas_preview_on = readCanvasPreviewOn();
    merged.hidden_image_visible = readHiddenImageVisible();
    merged.channel_info = readChannelInfo();
    merged.violation_summary = Object.assign({}, cachedViolationSummary);
    merged.live_stats = readLiveStats(snap.status === 'LIVE', engine ? engine.liveStartedAt : 0);
    if (activeRestrictionAlert) merged.restriction_alert = activeRestrictionAlert;
    return merged;
  }

  function publishStateSnapshot(baseSnap, forceWrite) {
    const merged = buildCombinedSnapshot(baseSnap);
    if (stateWriteGate.shouldWrite(merged, Boolean(forceWrite))) {
      postToPreload('WRITE_STATE', merged);
    }
    return merged;
  }

  async function setHiddenImageVisibility(visible) {
    try {
      const svc = resolveStudioService();
      if (!svc || !svc.source || !svc.source.sceneSource) {
        postToPreload('APPEND_EVENT', {
          eventType: 'IMAGE_FLASH_ERROR',
          message: 'Không kết nối được service.source để hiện/ẩn Ảnh.',
          extra: {}
        });
        return false;
      }
      const sceneMap = svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : null;
      const curScene = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : null;
      const prefName = String((engine && engine.config && engine.config.hidden_image_source_name) || '').trim();
      let target = core.findTargetImageSource(sceneMap, curScene, prefName);
      if ((!target || !target.id) && visible && engine && engine.config && String(engine.config.hidden_image_library_dir || '').trim()) {
        await ensureHiddenImageBeforeStart();
        const freshMap = svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : null;
        const freshScene = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : curScene;
        target = core.findTargetImageSource(freshMap, freshScene, prefName);
      }
      if (!target || !target.id) {
        if (visible) {
          postToPreload('APPEND_EVENT', {
            eventType: 'IMAGE_FLASH_ERROR',
            message: 'Không tìm thấy nguồn Ảnh trong Scene để hiện! Hãy chọn thư mục Ảnh Ẩn trước.',
            extra: {}
          });
        }
        return false;
      }
      let ok = false;
      if (typeof svc.source.toggleVisible === 'function') {
        await svc.source.toggleVisible(target.id, { visible: Boolean(visible), recordHistory: false });
        ok = true;
      } else if (typeof svc.source.updateSource === 'function') {
        await svc.source.updateSource(target.id, { visible: Boolean(visible) });
        ok = true;
      }
      if (ok) {
        publishStateSnapshot(null, true);
      }
      return ok;
    } catch (err) {
      postToPreload('APPEND_EVENT', {
        eventType: 'IMAGE_FLASH_ERROR',
        message: 'Lỗi bật/ẩn Ảnh theo mắt xem: ' + (err && err.message ? err.message : String(err)),
        extra: {}
      });
      return false;
    }
  }

  let lastGiftAuthAttemptTs = 0;
  async function disableAllowGiftsIfNeeded(force) {
    try {
      if (checkIsCurrentlyLive()) return false;
      const svc = resolveStudioService();
      if (!svc || !svc.room || typeof svc.room.updateGiftAuth !== 'function') {
        return false;
      }
      const liveSetting = svc.room.liveSetting && typeof svc.room.liveSetting.getSnapshot === 'function'
        ? svc.room.liveSetting.getSnapshot()
        : null;
      if (liveSetting && Number(liveSetting.giftAuth) === 2) {
        return true; // Already OFF
      }
      const now = Date.now();
      if (!force && now - lastGiftAuthAttemptTs < 4000) {
        return false;
      }
      lastGiftAuthAttemptTs = now;
      await svc.room.updateGiftAuth(2);
      postToPreload('APPEND_EVENT', {
        eventType: 'GIFT_AUTH_DISABLED',
        message: 'Đã tự động tắt chế độ Allow Gifts (giftAuth=2) trước khi phát LIVE.',
        extra: {}
      });
      return true;
    } catch (err) {
      postToPreload('APPEND_EVENT', {
        eventType: 'GIFT_AUTH_ERROR',
        message: 'Không thể tắt Allow Gifts tự động: ' + (err && err.message ? err.message : String(err)),
        extra: {}
      });
      return false;
    }
  }

  let lastAutoPostAttemptTs = 0;
  async function enableAutoPostIfNeeded(force) {
    try {
      if (checkIsCurrentlyLive()) return false;
      const svc = resolveStudioService();
      if (!svc || !svc.recordSetting || typeof svc.recordSetting.updateAutoPost !== 'function') {
        return false;
      }
      const curAutoPost = svc.recordSetting.autoPost && typeof svc.recordSetting.autoPost.getSnapshot === 'function'
        ? svc.recordSetting.autoPost.getSnapshot()
        : null;
      if (curAutoPost === true) {
        return true; // Already ON
      }
      const now = Date.now();
      if (!force && now - lastAutoPostAttemptTs < 4000) {
        return false;
      }
      lastAutoPostAttemptTs = now;
      const ok = await svc.recordSetting.updateAutoPost(true);
      if (ok !== false) {
        postToPreload('APPEND_EVENT', {
          eventType: 'AUTO_POST_ENABLED',
          message: 'Đã tự động bật chế độ Auto-post during LIVE trước khi phát LIVE.',
          extra: {}
        });
        return true;
      }
      return false;
    } catch (err) {
      postToPreload('APPEND_EVENT', {
        eventType: 'AUTO_POST_ERROR',
        message: 'Không thể bật Auto-post during LIVE tự động: ' + (err && err.message ? err.message : String(err)),
        extra: {}
      });
      return false;
    }
  }

  async function applyLiveRoomTitle(nextTitle, meta) {
    try {
      const cleanTitle = String(nextTitle || '').trim();
      if (!cleanTitle) return false;
      const svc = resolveStudioService();
      if (!svc || !svc.room || typeof svc.room.updateLiveSetting !== 'function') {
        postToPreload('APPEND_EVENT', {
          eventType: 'TITLE_SWITCH_ERROR',
          message: 'Không kết nối được service.room.updateLiveSetting để đổi Tiêu đề LIVE.',
          extra: {}
        });
        return false;
      }
      await svc.room.updateLiveSetting({ title: cleanTitle, aiLiveTitle: undefined });
      engine.setTitleSwitchResult(cleanTitle);
      const progress = meta && meta.totalCount ? ` (${meta.playedCount}/${meta.totalCount}${meta.cycleReset ? ' - Vòng mới' : ''})` : '';
      postToPreload('APPEND_EVENT', {
        eventType: 'TITLE_SWITCHED',
        message: `Đã đổi Tiêu đề LIVE sang: "${cleanTitle}"${progress}`,
        extra: { title: cleanTitle }
      });
      return true;
    } catch (err) {
      postToPreload('APPEND_EVENT', {
        eventType: 'TITLE_SWITCH_ERROR',
        message: 'Lỗi đổi Tiêu đề LIVE: ' + (err && err.message ? err.message : String(err)),
        extra: {}
      });
      return false;
    }
  }

  let lastObservedStatus = '';
  let autoPreviewTimer = null;

  function readCanvasPreviewOn() {
    try {
      const svc = resolveAppSignalService();
      const cp = svc && svc.app ? svc.app.canvasPreviewOn : null;
      if (cp && typeof cp.getSnapshot === 'function') {
        return Boolean(cp.getSnapshot());
      }
      if (typeof cp === 'boolean') return cp;
    } catch (_) {}
    return true;
  }

  function setCanvasPreviewVisible(enable, reasonLabel) {
    const wantOn = Boolean(enable);
    try {
      const curOn = readCanvasPreviewOn();
      if (curOn === wantOn) return true;
      const topic = wantOn ? 'MANUALLY_CONTROL_CANVAS_PREVIEW_ON' : 'MANUALLY_CONTROL_CANVAS_PREVIEW_OFF';
      let dispatched = false;
      if (window.PubSub && typeof window.PubSub.publishSync === 'function') {
        dispatched =
          Boolean(window.PubSub.publishSync('WIN_MAIN.' + topic)) ||
          Boolean(window.PubSub.publishSync(topic));
      } else if (window.PubSub && typeof window.PubSub.publish === 'function') {
        dispatched =
          Boolean(window.PubSub.publish('WIN_MAIN.' + topic)) ||
          Boolean(window.PubSub.publish(topic));
      }
      if (dispatched) {
        postToPreload('APPEND_EVENT', {
          eventType: wantOn ? 'PREVIEW_ENABLED' : 'PREVIEW_DISABLED',
          message: wantOn
            ? '👁 Đã bật lại khung Preview của TikTok LIVE Studio.'
            : '⚡ Đã tắt khung Preview để tiết kiệm 30–50% GPU/VRAM (luồng LIVE vẫn phát mượt 100%).',
          extra: { reason: reasonLabel || '' }
        });
      }
      return dispatched;
    } catch (_) {
      return false;
    }
  }

  const engine = new core.AutoRestartEngine({
    isLiveFn: checkIsCurrentlyLive,
    stopLiveFn: performStopLive,
    startLiveFn: performStartLive,
    cancelActionsFn: clearActionFallbackTimers,
    requestSwitchVideoFn: () => {
      postToPreload('REQUEST_NEXT_VIDEO', {});
    },
    requestSwitchTitleFn: () => {
      postToPreload('REQUEST_NEXT_TITLE', {});
    },
    requestSwitchHiddenImageFn: () => {
      postToPreload('REQUEST_NEXT_HIDDEN_IMAGE', {});
    },
    disableAllowGiftsFn: () => {
      disableAllowGiftsIfNeeded(true);
    },
    enableAutoPostFn: () => {
      enableAutoPostIfNeeded(true);
    },
    enterMainStudioBeforeStartFn: ensureMainStudioReady,
    ensureVideoBeforeStartFn: () => ensureVideoLoadedForLibrary(true),
    ensureHiddenImageBeforeStartFn: ensureHiddenImageBeforeStart,
    onStateChange: (snap) => {
      if (snap.status === 'LIVE' && lastObservedStatus !== 'LIVE') {
        closeAnyBlockingDialogs();
        if (autoPreviewTimer) {
          clearTimeout(autoPreviewTimer);
          autoPreviewTimer = null;
        }
        if (engine.config.auto_disable_preview_on_live) {
          autoPreviewTimer = setTimeout(() => {
            autoPreviewTimer = null;
            if (engine.state === 'LIVE' && engine.config.auto_disable_preview_on_live) {
              setCanvasPreviewVisible(false, 'auto_on_live');
            }
          }, 2000);
        }
      } else if (lastObservedStatus === 'LIVE' && snap.status !== 'LIVE') {
        if (autoPreviewTimer) {
          clearTimeout(autoPreviewTimer);
          autoPreviewTimer = null;
        }
        if (engine.config.auto_disable_preview_on_live) {
          setCanvasPreviewVisible(true, 'auto_on_stop');
        }
      }
      lastObservedStatus = snap.status;
      if (chatEngine) {
        chatEngine.onLiveStateChange(snap.status === 'LIVE');
      }
      if (imageFlashCtrl) {
        imageFlashCtrl.onLiveStateChange(snap.status === 'LIVE');
      }
      const merged = publishStateSnapshot(snap, true);
      updateFloatingPill(merged);
    },
    onLogEvent: (eventType, message, extra) => {
      const mergedExtra = Object.assign({}, extra || {});
      if (!mergedExtra.unique_id && typeof cachedChannelInfo !== 'undefined' && cachedChannelInfo && cachedChannelInfo.unique_id) {
        mergedExtra.unique_id = cachedChannelInfo.unique_id;
      }
      postToPreload('APPEND_EVENT', { eventType, message, extra: mergedExtra });
    }
  });

  chatEngine = new core.AutoChatEngine({
    sendChatFn: sendLiveChatMessage,
    onStateChange: () => {
      publishStateSnapshot(null, true);
    },
    onLogEvent: (eventType, message, extra) => {
      const mergedExtra = Object.assign({}, extra || {});
      if (!mergedExtra.unique_id && typeof cachedChannelInfo !== 'undefined' && cachedChannelInfo && cachedChannelInfo.unique_id) {
        mergedExtra.unique_id = cachedChannelInfo.unique_id;
      }
      postToPreload('APPEND_EVENT', { eventType, message, extra: mergedExtra });
    }
  });

  window.__TT_AUTO_RESTART_ENGINE__ = engine;
  window.__TT_AUTO_CHAT_ENGINE__ = chatEngine;

  imageFlashCtrl = new core.ViewerImageFlashController({
    showImageFn: () => setHiddenImageVisibility(true),
    hideImageFn: () => setHiddenImageVisibility(false),
    onStateChange: () => {
      publishStateSnapshot(null, true);
    },
    onLogEvent: (eventType, message, extra) => {
      const mergedExtra = Object.assign({}, extra || {});
      if (!mergedExtra.unique_id && typeof cachedChannelInfo !== 'undefined' && cachedChannelInfo && cachedChannelInfo.unique_id) {
        mergedExtra.unique_id = cachedChannelInfo.unique_id;
      }
      postToPreload('APPEND_EVENT', { eventType, message, extra: mergedExtra });
    }
  });
  window.__TT_IMAGE_FLASH_CTRL__ = imageFlashCtrl;

  // Layer 1A: Hook console.log for "【viewer limit】msg perception"
  const origConsoleLog = console.log;
  console.log = function(...args) {
    try {
      if (args[0] === '【viewer limit】msg perception' && args[1]) {
        const res = core.classifyPerceptionPayload(args[1], engine.config.filter_mode, getAppealTimingOpts());
        if (res.category === 'FATAL') {
          const isAllNr = String(res.reason || '').startsWith('account_all_nr');
          if (isAllNr) {
            const rawP = args[1] || {};
            const dlg = rawP.dialog || rawP.perceptionDialogInfo || rawP.perceptionDialog || {};
            const rawMsg =
              (dlg.title && (dlg.title.defaultPattern || dlg.title.key) ? String(dlg.title.defaultPattern || dlg.title.key) : '') +
              (dlg.subTitle && (dlg.subTitle.defaultPattern || dlg.subTitle.key) ? ' — ' + String(dlg.subTitle.defaultPattern || dlg.subTitle.key) : '');
            recordRestrictionAlert('GẬY ALL_NR', res.reason, rawMsg || res.reason);
          } else {
            recordRestrictionAlert('FATAL', res.reason, '');
          }
          engine.triggerFatal(res.reason);
        } else if (res.category === 'RESTART') {
          engine.triggerRestriction(res.reason, false);
        } else if (res.category === 'IGNORE') {
          engine.recordIgnoredPerception(res.reason);
        }
      }
    } catch (_) {}
    return origConsoleLog.apply(this, args);
  };

  // Layer 1B: Hook globalThis.collectEvent for livesdk_violation_popup / livesdk_violation_toast
  function hookCollectEvent() {
    if (typeof globalThis.collectEvent === 'function' && !globalThis.collectEvent.__ttHooked) {
      const origCollect = globalThis.collectEvent;
      const wrapped = function(eventName, params) {
        try {
          if (
            eventName === 'livesdk_violation_popup' ||
            eventName === 'livesdk_violation_toast' ||
            eventName === 'livesdk_violation_toast_floating' ||
            eventName === 'livesdk_warning_no_rec_anchor_pop'
          ) {
            if (!params || params.action_type === 'show' || !params.action_type) {
              const res = core.classifyPerceptionPayload(params || {}, engine.config.filter_mode, getAppealTimingOpts());
              if (res.category === 'FATAL') {
                engine.triggerFatal(res.reason);
              } else if (res.category === 'RESTART') {
                engine.triggerRestriction(eventName + ':' + res.reason, false);
              } else if (res.category === 'IGNORE') {
                engine.recordIgnoredPerception(res.reason);
              }
            }
          }
        } catch (_) {}
        return origCollect.apply(this, arguments);
      };
      wrapped.__ttHooked = true;
      globalThis.collectEvent = wrapped;
    }
  }

  // Layer 2: DOM MutationObserver for restriction modals & toasts (works even when minimized)
  // Uses WeakSet deduplication so a lingering/stale modal from a previous session can NEVER re-trigger!
  // On FATAL (strike / captcha / access recall), keep the dialog open so the user can inspect & appeal!
  domScanner = core.createDomViolationScanner(
    (txt) => core.classifyDomText(txt, engine.config.filter_mode, getAppealTimingOpts()),
    (reason) => {
      if (engine.state === 'PAUSED_FATAL') return;
      recordRestrictionAlert('FATAL', reason, '');
      engine.triggerFatal(reason);
    },
    (reason) => {
      if (engine.triggerRestriction(reason, false, { source: 'dom' })) {
        closeAnyBlockingDialogs();
      }
    }
  );

  function scanDomForViolations() {
    try {
      if (domScanner) {
        domScanner.scan(document);
      }
    } catch (_) {}
  }

  const throttledDomScan = core.createThrottledRunner(scanDomForViolations, 350);
  const observer = new MutationObserver((mutations) => {
    const docBody = document.body || null;
    for (const m of mutations) {
      if (core.isMutationLikelyOverlay(m, docBody)) {
        throttledDomScan.trigger();
        break;
      }
    }
  });
  if (document.body) {
    observer.observe(document.body, { childList: true, subtree: true });
  }

  let lastHarvestCommentsSig = '';
  let lastHarvestTs = 0;
  async function harvestLiveCommentsIfNeeded() {
    try {
      const now = Date.now();
      if (now - lastHarvestTs < 2500) return;
      lastHarvestTs = now;
      const svc = resolveStudioService();
      if (!svc || !svc.chatStrategy || typeof svc.chatStrategy.getRollingOriginMessage !== 'function') {
        return;
      }
      const rawList = await svc.chatStrategy.getRollingOriginMessage();
      if (!Array.isArray(rawList)) return;
      const anchorSnap = svc.user && svc.user.anchorInfo && typeof svc.user.anchorInfo.getSnapshot === 'function'
        ? (svc.user.anchorInfo.getSnapshot() || {})
        : {};
      const anchorUid = String(anchorSnap.id_str || anchorSnap.id || '');
      const anchorDid = String(anchorSnap.display_id || anchorSnap.displayId || '');

      const chatItems = [];
      for (const m of rawList) {
        if (!m) continue;
        const mType = String(m.type || '');
        if (mType !== 'ChatMsg' && mType !== 'WebcastChatMessage') continue;
        const p = m.payload || {};
        const content = String(p.content || '').trim();
        if (!content) continue;
        const u = p.user || {};
        const uid = String(u.id || u.idStr || u.id_str || '');
        const did = String(u.displayId || u.display_id || '');
        const nick = String(u.nickname || did || '').trim();
        if (!nick) continue;
        const msgId = String((p.common && (p.common.msgId || p.common.msg_id)) || (uid + '_' + content.slice(0, 16)));
        chatItems.push({
          id: msgId,
          user_id: uid,
          display_id: did,
          nickname: nick,
          content: content,
          ts: now
        });
      }
      const recent = chatItems.slice(-35);
      const sig = recent.length + '|' + (recent.length > 0 ? recent[recent.length - 1].id : '') + '|' + anchorUid;
      if (sig === lastHarvestCommentsSig) return;
      lastHarvestCommentsSig = sig;
      postToPreload('WRITE_LIVE_COMMENTS', {
        anchor_user_id: anchorUid,
        anchor_display_id: anchorDid,
        updated_ts: now,
        comments: recent
      });
    } catch (_) {}
  }

  async function addOrUpdateMarqueeBrowserSource(marqueeUrl) {
    try {
      const url = String(marqueeUrl || '').trim();
      if (!url) return false;
      const svc = resolveStudioService();
      if (!svc || !svc.source || typeof svc.source.addSource !== 'function') {
        postToPreload('APPEND_EVENT', {
          eventType: 'MARQUEE_SOURCE_ERROR',
          message: 'Không kết nối được service.source để tự thêm nguồn Chữ Chạy LIVE.',
          extra: {}
        });
        return false;
      }
      const sceneMap = svc.source.sceneSource && svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : null;
      const curScene = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : null;
      const dataMap = sceneMap && curScene && sceneMap[curScene] && sceneMap[curScene].data ? sceneMap[curScene].data : {};
      let existing = null;
      for (const [k, s] of Object.entries(dataMap)) {
        if (s && String(s.type || '').toLowerCase() === 'browser' && String(s.name || '').toLowerCase() === 'live marquee') {
          existing = Object.assign({ id: k }, s);
          break;
        }
      }
      if (existing) {
        if (existing.visible === false && typeof svc.source.toggleVisible === 'function') {
          try {
            await svc.source.toggleVisible(existing.id, { visible: true, recordHistory: false });
          } catch (_) {}
        }
        const freshUrl = url + (url.includes('?') ? '&' : '?') + 'v=' + Date.now();
        const nextPayload = Object.assign({}, existing.payload || {}, {
          url: freshUrl,
          cx: 1080,
          cy: 90,
          enableAudio: false,
          enableCustomResolution: true
        });
        if (typeof svc.source.replaceSource === 'function') {
          await svc.source.replaceSource(
            existing.id,
            Object.assign({}, existing, { visible: true, deactiveWhenNotShow: false, payload: nextPayload }),
            { recordHistory: false }
          );
        } else if (typeof svc.source.updateSource === 'function') {
          await svc.source.updateSource(existing.id, { payload: nextPayload });
        }
        try {
          if (typeof svc.source.reloadBrowserWin === 'function') {
            await svc.source.reloadBrowserWin(existing.id);
          } else if (typeof svc.source.reloadBrowserSourceWin === 'function') {
            await svc.source.reloadBrowserSourceWin(existing.id);
          }
        } catch (_) {}
        postToPreload('APPEND_EVENT', {
          eventType: 'MARQUEE_SOURCE_ADDED',
          message: 'Đã bật hiển thị & nạp lại nguồn Link "Live Marquee" trong Scene: ' + url,
          extra: { url }
        });
        return true;
      }
      const addSpec = {
        type: 'browser',
        name: 'Live Marquee',
        track: 0,
        deactiveWhenNotShow: false,
        payload: {
          url: url,
          cx: 1080,
          cy: 90,
          enableAudio: false,
          enableCustomResolution: true
        }
      };
      const res = await svc.source.addSource(addSpec, { recordHistory: true });
      if (res && res.result === false) {
        postToPreload('APPEND_EVENT', {
          eventType: 'MARQUEE_SOURCE_ERROR',
          message: 'TikTok LIVE Studio từ chối thêm nguồn Live Marquee: ' + (res.message || 'unknown'),
          extra: { url }
        });
        return false;
      }
      postToPreload('APPEND_EVENT', {
        eventType: 'MARQUEE_SOURCE_ADDED',
        message: 'Đã tự động thêm nguồn "Live Marquee" vào Scene! Bạn có thể kéo đặt ở mép trên/dưới màn hình.',
        extra: { url }
      });
      return true;
    } catch (err) {
      postToPreload('APPEND_EVENT', {
        eventType: 'MARQUEE_SOURCE_ERROR',
        message: 'Lỗi thêm nguồn Live Marquee: ' + (err && err.message ? err.message : String(err)),
        extra: {}
      });
      return false;
    }
  }

  async function removeMarqueeBrowserSource() {
    try {
      const svc = resolveStudioService();
      if (!svc || !svc.source || typeof svc.source.removeSource !== 'function' || !svc.source.sceneSource) {
        postToPreload('APPEND_EVENT', {
          eventType: 'MARQUEE_SOURCE_ERROR',
          message: 'Không kết nối được service.source.removeSource để gỡ nguồn Live Marquee.',
          extra: {}
        });
        return false;
      }
      const sceneMap = svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : null;
      const curScene = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : null;
      const dataMap = sceneMap && curScene && sceneMap[curScene] && sceneMap[curScene].data ? sceneMap[curScene].data : {};
      let removed = 0;
      for (const [k, s] of Object.entries(dataMap)) {
        if (s && String(s.type || '').toLowerCase() === 'browser' && String(s.name || '').toLowerCase() === 'live marquee') {
          await svc.source.removeSource(k, { recordHistory: true });
          removed += 1;
        }
      }
      postToPreload('APPEND_EVENT', {
        eventType: 'MARQUEE_SOURCE_REMOVED',
        message: removed > 0
          ? `🧹 Đã gỡ ${removed} nguồn Browser "Live Marquee" khỏi Scene để giải phóng RAM.`
          : 'Scene hiện không có nguồn "Live Marquee" nào để gỡ.',
        extra: { removed }
      });
      return removed > 0;
    } catch (err) {
      postToPreload('APPEND_EVENT', {
        eventType: 'MARQUEE_SOURCE_ERROR',
        message: 'Lỗi gỡ nguồn Live Marquee: ' + (err && err.message ? err.message : String(err)),
        extra: {}
      });
      return false;
    }
  }

  let mediaEofSignalHooked = false;
  let roomAudienceSignalHooked = false;
  let lastMediaEofPollTs = 0;

  function hookRoomAudienceSignal() {
    if (roomAudienceSignalHooked) return;
    try {
      const svc = resolveAppSignalService();
      if (!svc || !svc.signal || typeof svc.signal.sub !== 'function') return;
      roomAudienceSignalHooked = true;
      svc.signal.sub('IMMsg.RoomAudienceCount', (evt) => {
        try {
          const cnt = core.extractViewerCountFromAudiencePayload(evt);
          if (cnt !== null) {
            liveViewersCurrent = cnt;
            liveViewersPeak = liveViewersPeak === null ? cnt : Math.max(liveViewersPeak, cnt);
            if (imageFlashCtrl && engine && engine.state === 'LIVE') {
              imageFlashCtrl.evaluateViewers(true, cnt);
            }
          }
        } catch (_) {}
      });
    } catch (_) {}
  }
  function hookMediaEofSignal() {
    if (mediaEofSignalHooked) return;
    try {
      const svc = resolveAppSignalService();
      if (!svc || !svc.signal || typeof svc.signal.sub !== 'function') return;
      mediaEofSignalHooked = true;
      svc.signal.sub('FAV_PLAY_EOF', (evt) => {
        try {
          if (!engine || engine.state !== 'LIVE') return;
          const endedId = evt && evt.id ? String(evt.id) : '';
          const s = resolveStudioService();
          if (!s || !s.source || !s.source.sceneSource) return;
          const sceneMap = s.source.sceneSource.getSnapshot ? s.source.sceneSource.getSnapshot() : null;
          const curScene = s.source.currentScene && s.source.currentScene.getSnapshot ? s.source.currentScene.getSnapshot() : null;
          const target = core.findTargetMediaSource(sceneMap, curScene, engine.config.video_source_name || '');
          if (!target) return;
          if (endedId && target.id && endedId !== String(target.id)) return;
          engine.handleVideoEnded(target.id);
        } catch (_) {}
      });
    } catch (_) {}
  }

  async function checkMediaPlaybackEofFallback() {
    try {
      if (!engine || engine.state !== 'LIVE') return;
      if (engine.config.video_switch_on_end_enabled === false) return;
      if (!String(engine.config.video_library_dir || '').trim()) return;
      const now = Date.now();
      if (now - lastVideoSwitchTs < 5000 || now - lastMediaEofPollTs < 3000) return;
      lastMediaEofPollTs = now;
      const svc = resolveStudioService();
      if (!svc || !svc.source || typeof svc.source.getMediaInitialState !== 'function' || !svc.source.sceneSource) {
        return;
      }
      const sceneMap = svc.source.sceneSource.getSnapshot ? svc.source.sceneSource.getSnapshot() : null;
      const curScene = svc.source.currentScene && svc.source.currentScene.getSnapshot ? svc.source.currentScene.getSnapshot() : null;
      const target = core.findTargetMediaSource(sceneMap, curScene, engine.config.video_source_name || '');
      if (!target || !target.id) return;
      if (target.payload && target.payload.loop === true) return;
      const st = await svc.source.getMediaInitialState(target.id, false);
      if (!st || typeof st !== 'object') return;
      const stateStr = String(st.state || '').toLowerCase();
      const dur = Number(st.duration) || 0;
      const pos = Number(st.position) || 0;
      if (stateStr === 'finished' || (dur > 1000 && pos > 0 && pos >= dur - 250)) {
        engine.handleVideoEnded(target.id);
      }
    } catch (_) {}
  }

  // Periodic heartbeat & live status sync every 1.5s (writes state.json only on change or every 4s heartbeat!)
  setInterval(() => {
    hookCollectEvent();
    hookMediaEofSignal();
    hookRoomAudienceSignal();
    const liveNow = checkIsCurrentlyLive();
    engine.syncLiveStatus(liveNow);
    if (liveNow) {
      harvestLiveCommentsIfNeeded();
      checkMediaPlaybackEofFallback();
    } else if (engine.state === 'IDLE') {
      try {
        const svc = resolveStudioService();
        const banned = svc && svc.room && svc.room.isBanned && typeof svc.room.isBanned.getSnapshot === 'function'
          ? Boolean(svc.room.isBanned.getSnapshot())
          : false;
        if (banned) {
          engine.triggerFatal('Tài khoản bị khóa quyền LIVE (LIVE access suspended)');
        }
      } catch (_) {}
      if (engine.state === 'IDLE') {
        if (engine.config.disable_allow_gifts_before_live) {
          disableAllowGiftsIfNeeded(false);
        }
        if (engine.config.enable_auto_post_before_live) {
          enableAutoPostIfNeeded(false);
        }
        if (engine.config.video_library_dir && Date.now() - lastVideoSwitchTs > 3000) {
          ensureVideoLoadedForLibrary(false);
        }
      }
    }
    chatEngine.onLiveStateChange(engine.state === 'LIVE');
    scanDomForCaptcha();
    const chNow = readChannelInfo();
    refreshTikTokViolationRecord(chNow.unique_id);
    const mergedSnap = publishStateSnapshot(null, false);
    if (imageFlashCtrl && engine.state === 'LIVE' && mergedSnap.live_stats && mergedSnap.live_stats.viewers !== null) {
      imageFlashCtrl.evaluateViewers(true, mergedSnap.live_stats.viewers);
    }
  }, 1500);

  function refreshTikTokViolationRecord(curUid) {
    try {
      const uid = String(curUid || '').trim().toLowerCase();
      if (!uid) return;
      const now = Date.now();
      if (cachedViolationSummary.unique_id === uid && now - cachedViolationSummary.last_fetch_ts < 600000) {
        return;
      }
      const req = resolveStudioRequestClient();
      if (!req || typeof req.get !== 'function') return;
      cachedViolationSummary.unique_id = uid;
      cachedViolationSummary.last_fetch_ts = now;
      Promise.resolve(req.get('/webcast/live_center/violation_record/', { params: { page_num: 1, page_size: 20 } }))
        .then((resp) => {
          if (!resp || Number(resp.status_code) !== 0 || !resp.data) return;
          const d = resp.data;
          const list = d.records || d.violation_records || d.list || d.items;
          if (typeof d.total === 'number') {
            cachedViolationSummary.tiktok_record_count = d.total;
          } else if (Array.isArray(list)) {
            cachedViolationSummary.tiktok_record_count = list.length;
          }
        })
        .catch(() => {});
    } catch (_) {}
  }

  function recordRestrictionAlert(severity, reason, rawText) {
    activeRestrictionAlert = {
      active: true,
      severity: severity || 'FATAL',
      reason: String(reason || '').slice(0, 140),
      raw: String(rawText || '').slice(0, 240),
      detected_at: Date.now()
    };
  }

  function readChannelInfo() {
    try {
      const svc = resolveStudioService();
      const snap = svc && svc.user && svc.user.anchorInfo && typeof svc.user.anchorInfo.getSnapshot === 'function'
        ? (svc.user.anchorInfo.getSnapshot() || {})
        : null;
      if (snap) {
        const sUid = snap.display_id || snap.displayId || snap.unique_id || '';
        if (sUid && !String(sUid).includes(' ')) {
          cachedChannelInfo.unique_id = String(sUid).replace(/^@/, '');
        }
        if (snap.nickname) {
          cachedChannelInfo.nickname = String(snap.nickname);
        }
        const rawFc =
          (snap.follow_info && snap.follow_info.follower_count) ??
          (snap.followInfo && snap.followInfo.followerCount) ??
          snap.follower_count ??
          snap.followerCount ??
          (snap.stats && snap.stats.follower_count);
        if (rawFc !== undefined && rawFc !== null && Number.isFinite(Number(rawFc))) {
          cachedChannelInfo.follower_count = Number(rawFc);
        }
      }
      const nickEl = document.querySelector('[class*="nickname-"]');
      if (nickEl) {
        const txt = (nickEl.innerText || '').trim();
        if (txt && !cachedChannelInfo.nickname) cachedChannelInfo.nickname = txt;
      }
      const now = Date.now();
      if (!cachedChannelInfo.unique_id && now - lastPassportFetchTs >= 60000 && typeof fetch === 'function') {
        lastPassportFetchTs = now;
        fetch('https://www.tiktok.com/passport/web/account/info/', { credentials: 'include' })
          .then((r) => (r && r.ok ? r.json() : null))
          .then((j) => {
            const d = j && j.data;
            if (!d) return;
            const uid = d.username || d.unique_id || d.display_id || '';
            if (uid && !String(uid).includes(' ')) cachedChannelInfo.unique_id = String(uid).replace(/^@/, '');
            if (d.screen_name) cachedChannelInfo.nickname = String(d.screen_name);
          })
          .catch(() => {});
      }
    } catch (_) {}
    return Object.assign({}, cachedChannelInfo);
  }

  function readLiveStats(isLive, liveStartedAt) {
    if (!isLive) {
      liveViewersCurrent = null;
      liveViewersPeak = null;
      return { duration: '--:--:--', viewers: null, peak_viewers: null, followers: null, likes: null };
    }
    let duration = '--:--:--';
    if (liveStartedAt) {
      const sec = Math.max(0, Math.floor((Date.now() - liveStartedAt) / 1000));
      const h = String(Math.floor(sec / 3600)).padStart(2, '0');
      const m = String(Math.floor((sec % 3600) / 60)).padStart(2, '0');
      const s = String(sec % 60).padStart(2, '0');
      duration = h + ':' + m + ':' + s;
    }
    try {
      const svc = resolveStudioService() || window.service;
      const oa = svc && svc.room ? svc.room.onlineAudienceCount : null;
      let rawCnt = null;
      if (oa && typeof oa.getSnapshot === 'function') {
        rawCnt = oa.getSnapshot();
      } else if (typeof oa === 'number') {
        rawCnt = oa;
      }
      if (rawCnt !== null && rawCnt !== undefined) {
        const n = Number(rawCnt);
        if (Number.isFinite(n) && n >= 0) {
          liveViewersCurrent = Math.floor(n);
          liveViewersPeak = liveViewersPeak === null ? liveViewersCurrent : Math.max(liveViewersPeak, liveViewersCurrent);
        }
      }
    } catch (_) {}
    const v = liveViewersCurrent !== null ? liveViewersCurrent : 0;
    const p = liveViewersPeak !== null ? Math.max(liveViewersPeak, v) : v;
    return { duration, viewers: v, peak_viewers: p, followers: null, likes: null };
  }

  function scanDomForCaptcha() {
    try {
      const now = Date.now();
      if (now - lastCaptchaDomTriggerTs < 5000) return false;
      const els = document.querySelectorAll(
        'iframe[src*="captcha" i], iframe[src*="bdturing" i], iframe[src*="secsdk" i], webview[src*="captcha" i], [class*="secsdk-captcha" i], [id*="captcha" i]'
      );
      for (const el of els) {
        if (el.id === 'tt-auto-restart-pill' || (el.closest && el.closest('#tt-auto-restart-pill'))) continue;
        if (el.getAttribute('data-tt-ar-captcha-handled') === '1') continue;
        const r = el.getBoundingClientRect ? el.getBoundingClientRect() : { width: 0, height: 0 };
        if (r.width < 40 || r.height < 40) continue;
        el.setAttribute('data-tt-ar-captcha-handled', '1');
        lastCaptchaDomTriggerTs = now;
        const reason = 'captcha_dom:' + String(el.getAttribute('src') || el.id || el.className || '').slice(0, 100);
        recordRestrictionAlert('CAPTCHA', reason, el.innerText || '');
        engine.triggerFatal(reason);
        return true;
      }
    } catch (_) {}
    return false;
  }

  function setStudioHotkeysDisabled(disabled) {
    const flag = Boolean(disabled);
    let applied = false;
    try {
      const svc = resolveStudioService() || window.service;
      if (svc && svc.streamSetting && typeof svc.streamSetting.setDisableHotkeys === 'function') {
        svc.streamSetting.setDisableHotkeys(flag);
        applied = true;
      }
    } catch (_) {}
    try {
      if (flag) {
        const callMainFn = (window.electron && window.electron.callMain) || (window.api && window.api.callMain) || window.callMain;
        if (typeof callMainFn === 'function') {
          callMainFn('unregisterTopic', 'normal');
          applied = true;
        }
      }
    } catch (_) {}
    postToPreload('APPEND_EVENT', {
      eventType: flag ? 'HOTKEYS_DISABLED' : 'HOTKEYS_ENABLED',
      message: flag ? 'Đã tắt Hotkey trực tiếp trên TikTok LIVE Studio.' : 'Đã bật lại Hotkey trên TikTok LIVE Studio.',
      extra: { applied, disabled: flag }
    });
    return applied;
  }

  // Listen for config and commands from Preload
  window.addEventListener('message', (ev) => {
    const msg = ev && ev.data;
    if (!msg || msg.__source !== 'TT_AUTO_RESTART_PRELOAD') return;
    if (msg.type === 'SYNC_CONFIG' && msg.payload) {
      const prevLib = String((engine.config && engine.config.video_library_dir) || '').trim();
      const nextLib = String(msg.payload.video_library_dir || '').trim();
      if (prevLib !== nextLib) {
        lastAutoEnsureAttemptKey = '';
      }
      engine.updateConfig(msg.payload);
      chatEngine.updateConfig(msg.payload);
      if (imageFlashCtrl) imageFlashCtrl.updateConfig(msg.payload);
    } else if (msg.type === 'ENSURE_VIDEO_RESULT' && msg.payload && msg.payload.reqId) {
      const fn = pendingEnsureResolvers.get(msg.payload.reqId);
      if (fn) {
        pendingEnsureResolvers.delete(msg.payload.reqId);
        try {
          fn(msg.payload);
        } catch (_) {}
      }
    } else if (msg.type === 'APPLY_VIDEO_SWITCH' && msg.payload && msg.payload.videoPath) {
      switchMediaSourceVideo(msg.payload.videoPath, msg.payload.sourceName || engine.config.video_source_name || '', msg.payload);
    } else if (msg.type === 'APPLY_HIDDEN_IMAGE_SWITCH' && msg.payload && msg.payload.imagePath) {
      const reqId = msg.payload.reqId || '';
      Promise.resolve(
        applyHiddenFullscreenImage(
          msg.payload.imagePath,
          msg.payload.sourceName || engine.config.hidden_image_source_name || '',
          msg.payload
        )
      )
        .then((ok) => {
          if (reqId && pendingHiddenImageResolvers.has(reqId)) {
            const fn = pendingHiddenImageResolvers.get(reqId);
            pendingHiddenImageResolvers.delete(reqId);
            try {
              fn({ ok: Boolean(ok) });
            } catch (_) {}
          }
        })
        .catch(() => {
          if (reqId && pendingHiddenImageResolvers.has(reqId)) {
            const fn = pendingHiddenImageResolvers.get(reqId);
            pendingHiddenImageResolvers.delete(reqId);
            try {
              fn({ ok: false });
            } catch (_) {}
          }
        });
    } else if (msg.type === 'HIDDEN_IMAGE_SWITCH_FAILED' && msg.payload && msg.payload.reqId) {
      const fn = pendingHiddenImageResolvers.get(msg.payload.reqId);
      if (fn) {
        pendingHiddenImageResolvers.delete(msg.payload.reqId);
        try {
          fn({ ok: false, error: msg.payload.error || '' });
        } catch (_) {}
      }
    } else if (msg.type === 'APPLY_TITLE_SWITCH' && msg.payload && msg.payload.title) {
      applyLiveRoomTitle(msg.payload.title, msg.payload);
    } else if (msg.type === 'VIDEO_SWITCH_FAILED' && msg.payload) {
      engine.setVideoSwitchResult('', msg.payload.error || 'Lỗi chọn video kho');
    } else if (msg.type === 'EXEC_COMMAND' && msg.payload) {
      const cmd = msg.payload.cmd;
      if (cmd === 'TEST_RESTART') {
        engine.triggerRestriction('Test thủ công từ người dùng', true);
      } else if (cmd === 'TRIGGER_RESTART') {
        engine.triggerRestriction(msg.payload.reason || 'Layer 3 Log Watcher', false);
      } else if (cmd === 'TRIGGER_FATAL') {
        engine.triggerFatal(msg.payload.reason || 'Layer 3 Access Recall');
      } else if (cmd === 'SEND_TEST_CHAT') {
        chatEngine.sendManualTest(msg.payload.text || '');
      } else if (cmd === 'ADD_MARQUEE_SOURCE' && msg.payload.url) {
        addOrUpdateMarqueeBrowserSource(msg.payload.url);
      } else if (cmd === 'REMOVE_MARQUEE_SOURCE') {
        removeMarqueeBrowserSource();
      } else if (cmd === 'SET_PREVIEW_OFF') {
        setCanvasPreviewVisible(false, 'manual');
      } else if (cmd === 'SET_PREVIEW_ON') {
        setCanvasPreviewVisible(true, 'manual');
      } else if (cmd === 'SWITCH_TITLE' && msg.payload.title) {
        applyLiveRoomTitle(msg.payload.title, {
          playedCount: msg.payload.played_count || 0,
          totalCount: msg.payload.total_count || 0,
          cycleReset: Boolean(msg.payload.cycle_reset)
        });
      } else if (cmd === 'TEST_IMAGE_FLASH') {
        if (imageFlashCtrl) {
          imageFlashCtrl.triggerManualTest(msg.payload.duration_sec);
        }
      } else if (cmd === 'SET_HIDDEN_IMAGE_VISIBLE') {
        if (imageFlashCtrl) {
          imageFlashCtrl.setManualVisible(Boolean(msg.payload.visible));
        }
      } else if (cmd === 'TOGGLE_HIDDEN_IMAGE_VISIBLE') {
        if (imageFlashCtrl) {
          imageFlashCtrl.setManualVisible(!readHiddenImageVisible());
        }
      } else if (cmd === 'APPLY_HIDDEN_IMAGE' && msg.payload.image_path) {
        applyHiddenFullscreenImage(
          msg.payload.image_path,
          msg.payload.source_name || engine.config.hidden_image_source_name || '',
          {
            imageName: msg.payload.image_name || '',
            usedCount: msg.payload.used_count || 0,
            totalCount: msg.payload.total_count || 0,
            cycleReset: Boolean(msg.payload.cycle_reset)
          }
        );
      } else if (cmd === 'SWITCH_VIDEO' && msg.payload.video_path) {
        switchMediaSourceVideo(
          msg.payload.video_path,
          msg.payload.source_name || engine.config.video_source_name || '',
          {
            videoName: msg.payload.video_name || '',
            playedCount: msg.payload.played_count || 0,
            totalCount: msg.payload.total_count || 0,
            cycleReset: Boolean(msg.payload.cycle_reset)
          }
        );
        if (engine.state === 'LIVE' && engine.config.video_periodic_switch_enabled) {
          engine.resetPeriodicVideoTimer();
          engine._emitState();
        }
      } else if (cmd === 'CANCEL_COOLDOWN') {
        engine.cancelCooldown();
      } else if (cmd === 'RESET_BREAKER') {
        activeRestrictionAlert = null;
        engine.resetBreaker();
      } else if (cmd === 'PAUSE_CAPTCHA') {
        const r = msg.payload.reason || 'Phát hiện cửa sổ Captcha';
        recordRestrictionAlert('CAPTCHA', r, '');
        engine.triggerFatal(r);
      } else if (cmd === 'STOP_FOLLOWER_GOAL') {
        const curF = msg.payload.current_followers;
        const tgtF = msg.payload.target_followers;
        const uidF = msg.payload.unique_id ? ('@' + msg.payload.unique_id) : '';
        const r = msg.payload.reason || ('Đạt mục tiêu ' + curF + '/' + tgtF + ' follow' + (uidF ? ' (' + uidF + ')' : ''));
        engine.triggerGoalStop(r, msg.payload);
      } else if (cmd === 'START_LIVE') {
        activeRestrictionAlert = null;
        engine.manualStartLive();
      } else if (cmd === 'STOP_LIVE') {
        engine.manualStopLive();
      } else if (cmd === 'DISABLE_HOTKEYS') {
        setStudioHotkeysDisabled(true);
      } else if (cmd === 'ENABLE_HOTKEYS') {
        setStudioHotkeysDisabled(false);
      } else if (cmd === 'CLEAR_RESTRICTION_ALERT') {
        activeRestrictionAlert = null;
      }
    }
  });

  // In-App Floating Pill UI
  function createFloatingPill() {
    if (document.getElementById('tt-auto-restart-pill')) return;
    const pill = document.createElement('div');
    pill.id = 'tt-auto-restart-pill';
    pill.style.cssText = [
      'position:fixed',
      'bottom:14px',
      'left:14px',
      'z-index:999999',
      'background:rgba(18, 20, 28, 0.94)',
      'border:1px solid rgba(0, 242, 234, 0.45)',
      'border-radius:10px',
      'padding:8px 12px',
      'color:#fff',
      'font-family:system-ui,-apple-system,sans-serif',
      'font-size:12px',
      'box-shadow:0 4px 16px rgba(0,0,0,0.45)',
      'display:flex',
      'align-items:center',
      'gap:10px',
      'user-select:none'
    ].join(';');

    pill.innerHTML = `
      <span id="tt-ar-dot" style="width:9px;height:9px;border-radius:50%;background:#00f2ea;display:inline-block;"></span>
      <span id="tt-ar-text" style="font-weight:600;">Auto-Restart: ĐANG BẬT (30s)</span>
      <button id="tt-ar-test-btn" style="background:#fe2c55;color:#fff;border:none;border-radius:6px;padding:3px 8px;font-size:11px;cursor:pointer;font-weight:600;">Test 30s</button>
      <button id="tt-ar-cancel-btn" style="background:#3a3d4a;color:#fff;border:none;border-radius:6px;padding:3px 8px;font-size:11px;cursor:pointer;display:none;">Hủy</button>
    `;
    document.body.appendChild(pill);

    document.getElementById('tt-ar-test-btn').addEventListener('click', () => {
      engine.triggerRestriction('Bấm nút Test trong App', true);
    });
    document.getElementById('tt-ar-cancel-btn').addEventListener('click', () => {
      if (engine.state === 'PAUSED_BREAKER' || engine.state === 'PAUSED_FATAL' || engine.state === 'PAUSED_GOAL') {
        engine.resetBreaker();
      } else {
        engine.cancelCooldown();
      }
    });
  }

  function updateFloatingPill(snap) {
    createFloatingPill();
    const dot = document.getElementById('tt-ar-dot');
    const txt = document.getElementById('tt-ar-text');
    const cancelBtn = document.getElementById('tt-ar-cancel-btn');
    if (!dot || !txt || !cancelBtn) return;

    const cd = engine.config.cooldown_min_sec || 30;
    if (!snap.enabled) {
      dot.style.background = '#888';
      txt.textContent = 'Auto-Restart: ĐÃ TẮT';
      cancelBtn.style.display = 'none';
    } else if (snap.status === 'WAITING_COOLDOWN' || snap.status === 'STOPPING') {
      dot.style.background = '#ffb800';
      txt.textContent = `Đang nghỉ chờ phát lại: ${snap.countdown_remaining}s (Đã phát lại: ${snap.restart_count_total})`;
      cancelBtn.textContent = 'Hủy đếm ngược';
      cancelBtn.style.display = 'inline-block';
    } else if (snap.status === 'STARTING') {
      dot.style.background = '#00f2ea';
      txt.textContent = `Đang bật lại LIVE... (Lần #${snap.restart_count_total})`;
      cancelBtn.style.display = 'none';
    } else if (snap.status === 'PAUSED_GOAL') {
      dot.style.background = '#00e676';
      txt.textContent = `🎯 ĐẠT MỤC TIÊU: ${snap.last_violation_reason}`;
      cancelBtn.textContent = 'Mở khóa';
      cancelBtn.style.display = 'inline-block';
    } else if (snap.status === 'PAUSED_BREAKER' || snap.status === 'PAUSED_FATAL') {
      dot.style.background = '#ff3b5c';
      txt.textContent = `TẠM DỪNG BẢO VỆ: ${snap.last_violation_reason}`;
      cancelBtn.textContent = 'Mở khóa';
      cancelBtn.style.display = 'inline-block';
    } else if (snap.status === 'LIVE') {
      dot.style.background = '#00e676';
      txt.textContent = `Đang canh LIVE (Nghỉ ${cd}s | Đã phát lại: ${snap.restart_count_total})`;
      cancelBtn.style.display = 'none';
    } else {
      dot.style.background = '#00f2ea';
      txt.textContent = `Auto-Restart Sẵn sàng (Nghỉ ${cd}s | Đã phát lại: ${snap.restart_count_total})`;
      cancelBtn.style.display = 'none';
    }
  }

  setTimeout(() => {
    createFloatingPill();
    engine._emitState();
    postToPreload('APPEND_EVENT', {
      eventType: 'HOOK_READY',
      message: 'Hook Auto-Restart đã nạp thành công vào cửa sổ chính TikTok LIVE Studio.',
      extra: {}
    });
  }, 2500);
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { runMainWorldHook };
}
