"use strict";

/**
 * Pure testable core logic for TikTok LIVE Studio Auto-Restart Hook.
 * Contains classifiers, state machines, media/title/image selectors, DOM scanner, and IPC parsers.
 * Self-contained inside createCoreModule() so it can also be serialized cleanly into Main World.
 */

function createCoreModule() {
  const HOOK_VERSION = "3.0.0";
  const IGNORE_KEYWORDS = [
    "đã được khôi phục",
    "sau khi thời gian hạn chế kết thúc",
    "sau khi thời hạn đình chỉ kết thúc",
    "has been restored",
    "restriction period ended",
    "box_ban",
    "cohost_ban",
    "multiguest_ban",
    "credit_mute"
  ];

  const FATAL_KEYWORDS = [
    "captcha",
    "xác minh bạn là người",
    "verify you are human",
    "quyền truy cập live của bạn đã bị thu hồi",
    "quyền truy cập live của bạn sẽ không được khôi phục",
    "quyền truy cập live bị đình chỉ",
    "live access suspended",
    "live access revoked",
    "live access has been suspended",
    "live access has been revoked",
    "đình chỉ quyền truy cập live"
  ];

  // Appealable account-health strike keywords: FATAL & preserved within first 15s of LIVE so user can click [Appeal];
  // after >= 15s (mid-session, e.g. 10-50 min), auto-click [OK] & restart LIVE normally.
  const EARLY_APPEAL_WINDOW_MS = 15000;
  const APPEALABLE_STRIKE_KEYWORDS = [
    "integrity and authenticity",
    "suspicious activity",
    "tính toàn vẹn và tính xác thực",
    "toàn vẹn và tính xác thực",
    "toàn vẹn và xác thực",
    "hoạt động đáng ngờ"
  ];

  function isWithinEarlyAppealWindow(liveStartedAt, nowMs, windowMs, engineState) {
    const st = String(engineState || "");
    if (st === "PAUSED_FATAL" || st === "STARTING" || st === "IDLE") {
      return true;
    }
    const w =
      windowMs === undefined || windowMs === null || !Number.isFinite(Number(windowMs))
        ? EARLY_APPEAL_WINDOW_MS
        : Math.max(0, Number(windowMs));
    if (w <= 0) return false;
    const startTs = Number(liveStartedAt || 0);
    if (!Number.isFinite(startTs) || startTs <= 0) return true;
    const now = Number.isFinite(Number(nowMs)) ? Number(nowMs) : Date.now();
    return now - startTs < w;
  }

  const RESTRICTION_KEYWORDS = [
    "phien live da bi han che hien thi",
    "phiên live đã bị hạn chế hiển thị",
    "không phải nguyên tác",
    "khong phai nguyen tac",
    "không nguyên gốc",
    "khong nguyen goc",
    "nội dung sao chép",
    "noi dung sao chep",
    "không đủ điều kiện để được đề xuất",
    "khong du dieu kien de duoc de xuat",
    "bị hạn chế trong kết quả tìm kiếm",
    "bi han che trong ket qua tim kiem",
    "bị giới hạn trong kết quả tìm kiếm",
    "chất lượng hình ảnh thấp hoặc hình ảnh tĩnh",
    "unoriginal content",
    "reproduced content",
    "not eligible for recommendation",
    "restricted in search results",
    "visibility has been restricted",
    "pm_mt_r3"
  ];

  function hasNrToken(str) {
    return /(?:^|[_\-\s:/])nr(?:$|[_\-\s:/])/i.test(String(str || ""));
  }

  function extractTextFromField(field) {
    if (!field) return "";
    if (typeof field === "string") return field;
    if (typeof field === "object") {
      return [
        field.key,
        field.defaultPattern,
        field.default_pattern,
        field.text,
        field.title,
        field.subTitle
      ]
        .filter(Boolean)
        .map((x) => (typeof x === "string" ? x : JSON.stringify(x)))
        .join(" ");
    }
    return String(field);
  }

  function classifyDomText(rawText, filterMode, timingOpts) {
    if (!rawText || typeof rawText !== "string") {
      return { category: "IGNORE", reason: "empty_text" };
    }
    const lower = rawText.toLowerCase().trim();
    if (!lower || lower.length < 10) {
      return { category: "IGNORE", reason: "too_short" };
    }

    for (const kw of IGNORE_KEYWORDS) {
      if (lower.includes(kw)) {
        return { category: "IGNORE", reason: "restored_or_non_live:" + kw };
      }
    }

    for (const kw of FATAL_KEYWORDS) {
      if (lower.includes(kw)) {
        return { category: "FATAL", reason: "fatal_keyword:" + kw };
      }
    }

    for (const kw of APPEALABLE_STRIKE_KEYWORDS) {
      if (lower.includes(kw)) {
        const isEarly = !timingOpts
          ? true
          : isWithinEarlyAppealWindow(
              timingOpts.liveStartedAt,
              timingOpts.nowMs,
              timingOpts.earlyAppealWindowMs,
              timingOpts.engineState
            );
        if (isEarly) {
          return { category: "FATAL", reason: "early_all_nr_appeal:" + kw };
        }
        return { category: "RESTART", reason: "mid_session_all_nr:" + kw };
      }
    }

    for (const kw of RESTRICTION_KEYWORDS) {
      if (lower.includes(kw)) {
        return { category: "RESTART", reason: "restriction_text:" + kw };
      }
    }

    if (
      filterMode === "all_warnings" &&
      (lower.includes("vi phạm nguyên tắc cộng đồng") ||
        lower.includes("cảnh báo! phiên live của bạn") ||
        lower.includes("violates our community guidelines"))
    ) {
      return { category: "RESTART", reason: "general_warning_text" };
    }

    return { category: "IGNORE", reason: "no_match" };
  }

  function classifyPerceptionPayload(payload, filterMode, timingOpts) {
    if (!payload || typeof payload !== "object") {
      return { category: "IGNORE", reason: "empty_payload" };
    }

    const punishInfo = payload.punishInfo || payload.punish_info || payload.punish_event || {};
    const dialog = payload.dialog || payload.perceptionDialogInfo || payload.perceptionDialog || {};
    const scene = Number(dialog.scene ?? payload.scene ?? -1);
    const punishTypeId = Number(
      punishInfo.punishTypeId ?? punishInfo.punish_type_id ?? payload.punishTypeId ?? 0
    );
    const punishType = String(
      punishInfo.punishType || punishInfo.punish_type || payload.violation_type || ""
    ).toLowerCase();
    const punishReason = String(
      punishInfo.punishReason || punishInfo.punish_reason || payload.violation_reason || ""
    ).toLowerCase();

    // 1. Check IGNORE conditions first (e.g. scene 21 = restriction ended / restored)
    if (scene === 21 || scene === 12) {
      return { category: "IGNORE", reason: "scene_restored_or_appeal_success:" + scene };
    }
    if (
      ["box_ban", "cohost_ban", "multiguest_ban", "muting_cancel"].includes(punishType) ||
      punishReason.includes("credit_mute")
    ) {
      return { category: "IGNORE", reason: "non_stream_feature_punish:" + punishType };
    }

    // 2. Check FATAL conditions (Captcha, Room Interrupt, Webcast Ban, Live Console Ban)
    if (
      punishReason === "captcha" ||
      punishReason.includes("captcha") ||
      punishType.includes("captcha")
    ) {
      return { category: "FATAL", reason: "captcha_required" };
    }
    // PunishTypeId: 1 = InterruptRoom, 4 = BanWebcast, 76 = LiveConsoleBan
    if ([1, 4, 76].includes(punishTypeId)) {
      return { category: "FATAL", reason: "fatal_punish_type_id:" + punishTypeId };
    }
    if (
      payload.scene &&
      String(payload.scene).toLowerCase() === "live_studio" &&
      Number(payload.status) === 1
    ) {
      return { category: "FATAL", reason: "live_studio_access_recalled" };
    }

    const combinedText = [
      extractTextFromField(dialog.title),
      extractTextFromField(dialog.subTitle),
      extractTextFromField(payload.toast),
      extractTextFromField(payload.floatText),
      extractTextFromField(payload.title),
      extractTextFromField(payload.subTitle),
      punishType,
      punishReason,
      String(punishInfo.showReason || "")
    ].join(" ");

    const textCheck = classifyDomText(combinedText, filterMode, timingOpts);
    if (textCheck.category === "IGNORE" && textCheck.reason.startsWith("restored_or_non_live:")) {
      return textCheck;
    }
    if (textCheck.category === "FATAL" && !textCheck.reason.startsWith("early_all_nr_appeal:")) {
      return textCheck;
    }

    // Account-level Account Health / BRIC Health strike (all_nr = LIVE visibility restricted across all rooms).
    // Within first 15s of LIVE -> FATAL & keep [Appeal]/[OK] popup open so user can appeal.
    // After >= 15s (mid-session, e.g. 10-50 min) -> RESTART (auto-click [OK], stop & restart LIVE normally).
    const isAccountAllNr =
      punishType === "all_nr" ||
      combinedText.toLowerCase().includes("ttlive_brichealth") ||
      (punishTypeId === 3 && /^\d+(?:\s*,\s*\d+)+$/.test(punishReason.trim())) ||
      textCheck.reason.startsWith("early_all_nr_appeal:") ||
      textCheck.reason.startsWith("mid_session_all_nr:");
    if (isAccountAllNr) {
      const isEarly = !timingOpts
        ? true
        : isWithinEarlyAppealWindow(
            timingOpts.liveStartedAt,
            timingOpts.nowMs,
            timingOpts.earlyAppealWindowMs,
            timingOpts.engineState
          );
      if (isEarly) {
        return {
          category: "FATAL",
          reason: "account_all_nr: Gậy trong 15s đầu (LIVE visibility restricted — giữ bảng để bấm Appeal kháng cáo)"
        };
      }
      return {
        category: "RESTART",
        reason: "account_all_nr_mid_session: Gậy sau 15s -> Bấm OK & tự phát LIVE lại"
      };
    }

    // 3. Check RESTART conditions
    // PunishTypeId: 70 = ViewerLimit, 3 = NR (Not Recommended)
    if (punishTypeId === 70 || punishTypeId === 3) {
      return {
        category: "RESTART",
        reason: `punishTypeId_${punishTypeId}_${punishReason || punishType || "viewer_limit"}`
      };
    }

    if (
      punishReason.includes("unoriginal") ||
      punishReason.includes("reproduce") ||
      punishReason.includes("low_image") ||
      punishReason.includes("static_image") ||
      punishReason.includes("viewer_limit") ||
      hasNrToken(punishReason) ||
      punishType.includes("viewer_limit") ||
      hasNrToken(punishType) ||
      punishType.includes("unoriginal")
    ) {
      return {
        category: "RESTART",
        reason: `punish_meta_${punishType}_${punishReason}`
      };
    }

    if (textCheck.category === "RESTART") {
      return textCheck;
    }

    if (filterMode === "all_warnings" && (punishInfo.punishId || punishType || punishReason)) {
      return {
        category: "RESTART",
        reason: `all_warnings_mode_${punishType || "warning"}_${punishReason || ""}`
      };
    }

    return { category: "IGNORE", reason: "unclassified_perception" };
  }

  class AutoRestartEngine {
    constructor(opts = {}) {
      this.config = Object.assign(
        {
          enabled: true,
          cooldown_min_sec: 30,
          cooldown_max_sec: 40,
          use_jitter: false,
          filter_mode: "strict_restriction",
          max_restarts_per_hour: 5,
          min_live_duration_sec: 60,
          video_rotation_enabled: false,
          video_library_dir: "",
          video_source_name: "",
          video_periodic_switch_enabled: false,
          video_periodic_interval_min: 40,
          video_switch_on_end_enabled: true,
          hidden_image_enabled: false,
          hidden_image_library_dir: "",
          hidden_image_source_name: "",
          disable_allow_gifts_before_live: true,
          enable_auto_post_before_live: true,
          auto_disable_preview_on_live: false,
          optimize_media_hw_decode: true,
          scheduled_restart_enabled: false,
          scheduled_restart_min_min: 30,
          scheduled_restart_max_min: 40,
          title_rotation_enabled: false
        },
        opts.config || {}
      );
      this.isLiveFn = opts.isLiveFn || (() => false);
      this.stopLiveFn = opts.stopLiveFn || (() => { });
      this.startLiveFn = opts.startLiveFn || (() => { });
      this.cancelActionsFn = opts.cancelActionsFn || (() => { });
      this.requestSwitchVideoFn = opts.requestSwitchVideoFn || (() => { });
      this.requestSwitchTitleFn = opts.requestSwitchTitleFn || (() => { });
      this.requestSwitchHiddenImageFn = opts.requestSwitchHiddenImageFn || (() => { });
      this.disableAllowGiftsFn = opts.disableAllowGiftsFn || (() => { });
      this.enableAutoPostFn = opts.enableAutoPostFn || (() => { });
      this.enterMainStudioBeforeStartFn =
        typeof opts.enterMainStudioBeforeStartFn === "function" ? opts.enterMainStudioBeforeStartFn : null;
      this.mainStudioSettleMs =
        opts.mainStudioSettleMs !== undefined && Number.isFinite(Number(opts.mainStudioSettleMs))
          ? Math.max(0, Number(opts.mainStudioSettleMs))
          : 1200;
      this.launchRetryIntervalMs =
        opts.launchRetryIntervalMs !== undefined && Number.isFinite(Number(opts.launchRetryIntervalMs))
          ? Math.max(50, Number(opts.launchRetryIntervalMs))
          : 1200;
      this.ensureVideoBeforeStartFn =
        typeof opts.ensureVideoBeforeStartFn === "function" ? opts.ensureVideoBeforeStartFn : null;
      this.ensureHiddenImageBeforeStartFn =
        typeof opts.ensureHiddenImageBeforeStartFn === "function" ? opts.ensureHiddenImageBeforeStartFn : null;
      this.videoPreloadDelayMs =
        opts.videoPreloadDelayMs !== undefined && Number.isFinite(Number(opts.videoPreloadDelayMs))
          ? Math.max(0, Number(opts.videoPreloadDelayMs))
          : 1200;
      this.eofDebounceMs =
        opts.eofDebounceMs !== undefined && Number.isFinite(Number(opts.eofDebounceMs))
          ? Math.max(0, Number(opts.eofDebounceMs))
          : 3000;
      this.videoSwitchDelayMs = opts.videoSwitchDelayMs !== undefined ? Number(opts.videoSwitchDelayMs) : null;
      this.periodicVideoIntervalOverrideMs =
        opts.periodicVideoIntervalOverrideMs !== undefined ? Number(opts.periodicVideoIntervalOverrideMs) : null;
      this.scheduledRestartOverrideMs =
        opts.scheduledRestartOverrideMs !== undefined ? Number(opts.scheduledRestartOverrideMs) : null;
      this.domGraceOverrideMs = opts.domGraceOverrideMs !== undefined ? Number(opts.domGraceOverrideMs) : null;
      this.onStateChange = opts.onStateChange || (() => { });
      this.onLogEvent = opts.onLogEvent || (() => { });

      this.state = "IDLE"; // IDLE | LIVE | STOPPING | WAITING_COOLDOWN | STARTING | PAUSED_BREAKER | PAUSED_FATAL
      this.countdownRemaining = 0;
      this.restartCountTotal = 0;
      this.restartTimestamps = [];
      this.consecutiveShortStreams = 0;
      this.liveStartedAt = 0;
      this.domGraceUntilTs = 0;
      this.lastViolationReason = "";
      this.lastTriggerTs = 0;
      this.lastIgnoredPerceptionTs = 0;
      this.currentVideoName = "";
      this.currentLiveTitle = "";
      this.lastVideoSwitchError = "";
      this.nextVideoSwitchAtTs = 0;
      this.nextScheduledRestartAtTs = 0;
      this.startRetryCount = 0;
      this._cooldownTimer = null;
      this._verifyStartTimer = null;
      this._switchVideoTimer = null;
      this._switchTitleTimer = null;
      this._switchHiddenImageTimer = null;
      this._periodicVideoTimer = null;
      this._scheduledRestartTimer = null;
      this._giftAuthTimer = null;
      this._preStartVideoTimer = null;
      this._manualStartToken = 0;
      this._lastEofSwitchTs = 0;
    }

    updateConfig(newCfg) {
      if (!newCfg || typeof newCfg !== "object") return;
      const prevPeriodicEnabled = Boolean(this.config.video_periodic_switch_enabled);
      const prevPeriodicMin = Number(this.config.video_periodic_interval_min) || 40;
      const prevSchedEnabled = Boolean(this.config.scheduled_restart_enabled);
      const prevSchedMin = Number(this.config.scheduled_restart_min_min) || 30;
      const prevSchedMax = Number(this.config.scheduled_restart_max_min) || 40;
      let changed = false;
      for (const k of Object.keys(newCfg)) {
        if (this.config[k] !== newCfg[k]) {
          changed = true;
          break;
        }
      }
      if (!changed) return;
      this.config = Object.assign({}, this.config, newCfg);
      const nowPeriodicEnabled = Boolean(this.config.video_periodic_switch_enabled);
      const nowPeriodicMin = Number(this.config.video_periodic_interval_min) || 40;
      if (prevPeriodicEnabled !== nowPeriodicEnabled || prevPeriodicMin !== nowPeriodicMin) {
        if (nowPeriodicEnabled && this.state === "LIVE") {
          this.resetPeriodicVideoTimer();
        } else {
          this._clearPeriodicVideoTimer();
        }
      }
      const nowSchedEnabled = Boolean(this.config.scheduled_restart_enabled);
      const nowSchedMin = Number(this.config.scheduled_restart_min_min) || 30;
      const nowSchedMax = Number(this.config.scheduled_restart_max_min) || 40;
      if (
        prevSchedEnabled !== nowSchedEnabled ||
        prevSchedMin !== nowSchedMin ||
        prevSchedMax !== nowSchedMax
      ) {
        if (nowSchedEnabled && this.state === "LIVE") {
          this.resetScheduledRestartTimer();
        } else {
          this._clearScheduledRestartTimer();
        }
      }
      this._emitState();
    }

    _computePeriodicVideoDelayMs() {
      if (this.periodicVideoIntervalOverrideMs !== null && Number.isFinite(this.periodicVideoIntervalOverrideMs)) {
        return Math.max(10, this.periodicVideoIntervalOverrideMs);
      }
      const mins = Math.max(1, Number(this.config.video_periodic_interval_min) || 40);
      return Math.round(mins * 60 * 1000);
    }

    _clearPeriodicVideoTimer() {
      if (this._periodicVideoTimer) {
        clearTimeout(this._periodicVideoTimer);
        this._periodicVideoTimer = null;
      }
      this.nextVideoSwitchAtTs = 0;
    }

    resetPeriodicVideoTimer() {
      this._clearPeriodicVideoTimer();
      if (this.state !== "LIVE" || !this.config.video_periodic_switch_enabled) {
        return;
      }
      const delayMs = this._computePeriodicVideoDelayMs();
      this.nextVideoSwitchAtTs = Date.now() + delayMs;
      this._periodicVideoTimer = setTimeout(() => {
        this._periodicVideoTimer = null;
        if (this.state !== "LIVE" || !this.config.video_periodic_switch_enabled) {
          this.nextVideoSwitchAtTs = 0;
          return;
        }
        const mins = Math.max(1, Number(this.config.video_periodic_interval_min) || 40);
        this.onLogEvent(
          "VIDEO_PERIODIC_SWITCH",
          `Đủ chu kỳ ${mins} phút đang LIVE -> Tự động đổi sang video ngẫu nhiên tiếp theo trong kho (giữ nguyên phiên LIVE).`,
          { interval_min: mins }
        );
        try {
          this.requestSwitchVideoFn();
        } catch (_) { }
        this.resetPeriodicVideoTimer();
        this._emitState();
      }, delayMs);
    }

    _computeScheduledRestartDelayMs(randomFn) {
      if (this.scheduledRestartOverrideMs !== null && Number.isFinite(this.scheduledRestartOverrideMs)) {
        return Math.max(10, this.scheduledRestartOverrideMs);
      }
      const minMin = Math.max(5, Number(this.config.scheduled_restart_min_min) || 30);
      const maxMin = Math.max(minMin, Number(this.config.scheduled_restart_max_min) || 40);
      const rnd = typeof randomFn === "function" ? randomFn : Math.random;
      const r = Math.max(0, Math.min(0.9999999, Number(rnd()) || 0));
      const minMs = minMin * 60 * 1000;
      const maxMs = maxMin * 60 * 1000;
      return Math.round(minMs + r * (maxMs - minMs));
    }

    _clearScheduledRestartTimer() {
      if (this._scheduledRestartTimer) {
        clearTimeout(this._scheduledRestartTimer);
        this._scheduledRestartTimer = null;
      }
      this.nextScheduledRestartAtTs = 0;
    }

    resetScheduledRestartTimer() {
      this._clearScheduledRestartTimer();
      if (this.state !== "LIVE" || !this.config.scheduled_restart_enabled) {
        return;
      }
      const delayMs = this._computeScheduledRestartDelayMs();
      const plannedMins = Math.max(1, Math.round(delayMs / 60000));
      this.nextScheduledRestartAtTs = Date.now() + delayMs;
      this._scheduledRestartTimer = setTimeout(() => {
        this._scheduledRestartTimer = null;
        this.nextScheduledRestartAtTs = 0;
        if (this.state !== "LIVE" || !this.config.scheduled_restart_enabled) {
          return;
        }
        this.triggerScheduledRestart(plannedMins);
      }, delayMs);
    }

    triggerScheduledRestart(plannedMins) {
      if (this.state !== "LIVE") {
        return false;
      }
      const now = Date.now();
      this.lastTriggerTs = now;
      this.lastViolationReason = `Tự tắt & mở lại định kỳ an toàn (${plannedMins} phút)`;
      this.state = "STOPPING";
      const cooldownSec = this.computeCooldownSeconds();
      this.countdownRemaining = cooldownSec;

      this.onLogEvent(
        "SCHEDULED_RESTART",
        `Chủ động tắt & phát lại định kỳ an toàn (đã chạy ${plannedMins} phút) -> Nghỉ ${cooldownSec}s, đổi video & mở phòng mới.`,
        { planned_min: plannedMins, cooldown_sec: cooldownSec }
      );
      this._emitState();

      try {
        this.stopLiveFn();
      } catch (err) {
        this.onLogEvent("ERROR", "Lỗi khi gọi hàm tắt LIVE (định kỳ): " + (err && err.message ? err.message : String(err)), {});
      }

      // Pass isManualTest=true so planned proactive restarts NEVER consume violation Circuit Breaker quota!
      this._startCooldownLoop(cooldownSec, true);
      return true;
    }

    computeCooldownSeconds() {
      const minSec = Math.max(5, Number(this.config.cooldown_min_sec) || 30);
      if (!this.config.use_jitter) {
        return minSec;
      }
      const maxSec = Math.max(minSec, Number(this.config.cooldown_max_sec) || minSec + 10);
      return Math.floor(minSec + Math.random() * (maxSec - minSec + 1));
    }

    syncLiveStatus(currentlyLive) {
      if (this.state === "PAUSED_BREAKER" || this.state === "PAUSED_FATAL" || this.state === "PAUSED_GOAL") {
        return;
      }
      if (currentlyLive) {
        if (this.state === "IDLE" || this.state === "STARTING") {
          const prev = this.state;
          this.state = "LIVE";
          this.liveStartedAt = Date.now();
          const graceMs =
            this.domGraceOverrideMs !== null && Number.isFinite(this.domGraceOverrideMs)
              ? Math.max(0, this.domGraceOverrideMs)
              : Math.max(0, Number(this.config.dom_grace_sec !== undefined ? this.config.dom_grace_sec : 20)) * 1000;
          this.domGraceUntilTs = this.liveStartedAt + graceMs;
          this.startRetryCount = 0;
          if (this._verifyStartTimer) {
            clearTimeout(this._verifyStartTimer);
            this._verifyStartTimer = null;
          }
          if (prev === "STARTING") {
            this.onLogEvent("RESTART_SUCCESS", "Đã phát LIVE lại thành công!", {
              total_restarts: this.restartCountTotal
            });
          }
          this.resetPeriodicVideoTimer();
          this.resetScheduledRestartTimer();
          this._emitState();
        }
      } else {
        // Not live
        if (this.state === "LIVE") {
          // User manually ended the stream! Protect manual stop: go to IDLE, never auto-restart.
          this._clearPeriodicVideoTimer();
          this._clearScheduledRestartTimer();
          this.state = "IDLE";
          this.onLogEvent("MANUAL_STOP", "Phát hiện tắt LIVE thủ công -> Chuyển về IDLE (Không tự bật lại).", {});
          this._emitState();
        }
      }
    }

    recordIgnoredPerception(_reason) {
      this.lastIgnoredPerceptionTs = Date.now();
      this._emitState();
    }

    triggerFatal(reason) {
      this._clearTimers();
      this.lastViolationReason = reason;
      this.state = "PAUSED_FATAL";
      this.onLogEvent(
        "FATAL_STOP",
        `DỪNG KHẨN CẤP (${reason}): Phát hiện Captcha hoặc khóa LIVE. Không tự phát lại để bảo vệ tài khoản!`,
        { reason }
      );
      this._emitState();
    }

    triggerGoalStop(reason, meta = null) {
      this._clearTimers();
      this.countdownRemaining = 0;
      this.startRetryCount = 0;
      const cleanReason = reason || "Đã đạt mục tiêu Follow";
      this.lastViolationReason = cleanReason;
      this.state = "PAUSED_GOAL";
      let liveNow = false;
      try {
        liveNow = Boolean(this.isLiveFn());
      } catch (_) { }
      if (liveNow) {
        try {
          this.stopLiveFn();
        } catch (err) {
          this.onLogEvent(
            "ERROR",
            "Lỗi khi tắt LIVE sau khi đạt mục tiêu Follow: " + (err && err.message ? err.message : String(err)),
            {}
          );
        }
      }
      this.onLogEvent(
        "FOLLOWER_GOAL_REACHED",
        `🎯 ĐẠT MỤC TIÊU FOLLOW (${cleanReason}) -> Đã tắt LIVE và dừng tự động phát lại!`,
        Object.assign({ reason: cleanReason }, meta || {})
      );
      this._emitState();
      return true;
    }

    triggerRestriction(reason, isManualTest = false, meta = null) {
      if (!this.config.enabled && !isManualTest) {
        return false;
      }
      if (
        !isManualTest &&
        meta &&
        meta.source === "dom" &&
        this.domGraceUntilTs > 0 &&
        Date.now() < this.domGraceUntilTs
      ) {
        return false;
      }
      if (
        !isManualTest &&
        (this.state === "STOPPING" ||
          this.state === "WAITING_COOLDOWN" ||
          this.state === "STARTING" ||
          this.state === "PAUSED_BREAKER" ||
          this.state === "PAUSED_FATAL" ||
          this.state === "PAUSED_GOAL")
      ) {
        return false;
      }

      const now = Date.now();
      if (!isManualTest && now - this.lastTriggerTs < 5000) {
        return false;
      }

      // Check Circuit Breaker (unless manual test or disabled with max_restarts_per_hour === 0)
      if (!isManualTest) {
        const oneHourAgo = now - 3600 * 1000;
        this.restartTimestamps = this.restartTimestamps.filter((ts) => ts > oneHourAgo);
        const rawMax = this.config.max_restarts_per_hour;
        const parsedMax = rawMax === "" || rawMax === null || rawMax === undefined ? 5 : Number(rawMax);
        const maxPerHour = Number.isFinite(parsedMax) ? Math.max(0, parsedMax) : 5;

        if (maxPerHour > 0) {
          if (this.restartTimestamps.length >= maxPerHour) {
            this._clearTimers();
            this.lastViolationReason = `Chạm giới hạn Cầu chì (${this.restartTimestamps.length}/${maxPerHour} lần/giờ)`;
            this.state = "PAUSED_BREAKER";
            try {
              this.stopLiveFn();
            } catch (_) { }
            this.onLogEvent(
              "CIRCUIT_BREAKER",
              `CẦU CHÌ NGẮT MẠCH: Đã tắt/bật lại ${this.restartTimestamps.length} lần trong 1 giờ qua. Tự động tạm dừng để tránh khóa LIVE!`,
              { reason, restarts_last_hour: this.restartTimestamps.length }
            );
            this._emitState();
            return false;
          }

          const rawMinDur = this.config.min_live_duration_sec;
          const parsedMinDur = rawMinDur === "" || rawMinDur === null || rawMinDur === undefined ? 60 : Number(rawMinDur);
          const minDurMs = (Number.isFinite(parsedMinDur) ? Math.max(0, parsedMinDur) : 60) * 1000;
          if (minDurMs > 0 && this.liveStartedAt > 0 && now - this.liveStartedAt < minDurMs) {
            this.consecutiveShortStreams += 1;
          } else {
            this.consecutiveShortStreams = 0;
          }

          if (this.consecutiveShortStreams >= 3) {
            this._clearTimers();
            this.lastViolationReason = "Bị hạn chế 3 lần liên tiếp ngay khi vừa lên sóng (< " + (minDurMs / 1000) + "s)";
            this.state = "PAUSED_BREAKER";
            try {
              this.stopLiveFn();
            } catch (_) { }
            this.onLogEvent(
              "CIRCUIT_BREAKER",
              `CẦU CHÌ NGẮT MẠCH: Bị hạn chế 3 lần liên tiếp ngay khi vừa phát LIVE. Đã tắt LIVE và tạm dừng bảo vệ kênh!`,
              { reason }
            );
            this._emitState();
            return false;
          }
        }
      }

      this.lastTriggerTs = now;
      this.lastViolationReason = reason;
      this.state = "STOPPING";
      const cooldownSec = this.computeCooldownSeconds();
      this.countdownRemaining = cooldownSec;

      this.onLogEvent(
        isManualTest ? "TEST_TRIGGER" : "RESTRICTION_DETECTED",
        `${isManualTest ? "[TEST] " : ""}Phát hiện hạn chế (${reason}) -> Tắt LIVE ngay & nghỉ ${cooldownSec}s trước khi phát lại.`,
        { reason, cooldown_sec: cooldownSec }
      );
      this._emitState();

      try {
        this.stopLiveFn();
      } catch (err) {
        this.onLogEvent("ERROR", "Lỗi khi gọi hàm tắt LIVE: " + (err && err.message ? err.message : String(err)), {});
      }

      this._startCooldownLoop(cooldownSec, isManualTest);
      return true;
    }

    setVideoSwitchResult(videoName, errorMsg = "") {
      if (videoName) {
        this.currentVideoName = String(videoName);
      }
      this.lastVideoSwitchError = String(errorMsg || "");
      this._emitState();
    }

    setTitleSwitchResult(title) {
      if (title) {
        this.currentLiveTitle = String(title);
      }
      this._emitState();
    }

    handleVideoEnded(sourceId) {
      if (this.state !== "LIVE") return false;
      if (this.config.video_switch_on_end_enabled === false) return false;
      if (!String(this.config.video_library_dir || "").trim()) return false;
      const now = Date.now();
      if (this._lastEofSwitchTs > 0 && now - this._lastEofSwitchTs < this.eofDebounceMs) {
        return false;
      }
      this._lastEofSwitchTs = now;
      this.onLogEvent(
        "VIDEO_EOF_SWITCH",
        "Video hiện tại đã chiếu hết -> Tự động chuyển sang video tiếp theo trong kho (giữ nguyên phiên LIVE)...",
        { source_id: sourceId || "" }
      );
      try {
        this.requestSwitchVideoFn();
      } catch (_) { }
      if (this.config.video_periodic_switch_enabled) {
        this.resetPeriodicVideoTimer();
      }
      this._emitState();
      return true;
    }

    _startCooldownLoop(seconds, isManualTest) {
      this._clearTimers();
      this.state = "WAITING_COOLDOWN";
      this.countdownRemaining = seconds;
      this._emitState();

      if (this.config.video_rotation_enabled) {
        const delayMs =
          this.videoSwitchDelayMs !== null && Number.isFinite(this.videoSwitchDelayMs)
            ? Math.max(0, this.videoSwitchDelayMs)
            : Math.min(2500, Math.max(500, Math.floor(seconds * 300)));
        this._switchVideoTimer = setTimeout(() => {
          this._switchVideoTimer = null;
          if (this.state !== "WAITING_COOLDOWN") return;
          try {
            this.requestSwitchVideoFn();
          } catch (_) { }
        }, delayMs);
      }

      if (this.config.title_rotation_enabled) {
        const titleDelayMs =
          this.videoSwitchDelayMs !== null && Number.isFinite(this.videoSwitchDelayMs)
            ? Math.max(0, this.videoSwitchDelayMs)
            : Math.min(2200, Math.max(400, Math.floor(seconds * 250)));
        this._switchTitleTimer = setTimeout(() => {
          this._switchTitleTimer = null;
          if (this.state !== "WAITING_COOLDOWN") return;
          try {
            this.requestSwitchTitleFn();
          } catch (_) { }
        }, titleDelayMs);
      }

      if (this.config.hidden_image_enabled && String(this.config.hidden_image_library_dir || "").trim()) {
        const imgDelayMs =
          this.videoSwitchDelayMs !== null && Number.isFinite(this.videoSwitchDelayMs)
            ? Math.max(0, this.videoSwitchDelayMs)
            : Math.min(2600, Math.max(450, Math.floor(seconds * 320)));
        this._switchHiddenImageTimer = setTimeout(() => {
          this._switchHiddenImageTimer = null;
          if (this.state !== "WAITING_COOLDOWN") return;
          try {
            this.requestSwitchHiddenImageFn();
          } catch (_) { }
        }, imgDelayMs);
      }

      if (this.config.disable_allow_gifts_before_live || this.config.enable_auto_post_before_live) {
        const preLiveDelayMs = Math.min(2800, Math.max(500, Math.floor(seconds * 350)));
        this._giftAuthTimer = setTimeout(() => {
          this._giftAuthTimer = null;
          if (this.state !== "WAITING_COOLDOWN") return;
          if (this.config.disable_allow_gifts_before_live) {
            try {
              this.disableAllowGiftsFn();
            } catch (_) { }
          }
          if (this.config.enable_auto_post_before_live) {
            try {
              this.enableAutoPostFn();
            } catch (_) { }
          }
        }, preLiveDelayMs);
      }

      this._cooldownTimer = setInterval(() => {
        this.countdownRemaining -= 1;
        if (this.countdownRemaining <= 0) {
          clearInterval(this._cooldownTimer);
          this._cooldownTimer = null;
          this._executeStartLive(isManualTest);
        } else {
          this._emitState();
        }
      }, 1000);
    }

    _executeStartLive(isManualTest) {
      this.state = "STARTING";
      this.liveStartedAt = 0;
      this.countdownRemaining = 0;
      this.restartCountTotal += 1;
      if (!isManualTest) {
        this.restartTimestamps.push(Date.now());
      }
      this.onLogEvent("STARTING_LIVE", `Hết thời gian nghỉ -> Đang tự động bấm Phát LIVE lại (Lần #${this.restartCountTotal})...`, {
        attempt: this.startRetryCount + 1
      });
      this._emitState();

      if (this.config.disable_allow_gifts_before_live) {
        try {
          this.disableAllowGiftsFn();
        } catch (_) { }
      }
      if (this.config.enable_auto_post_before_live) {
        try {
          this.enableAutoPostFn();
        } catch (_) { }
      }

      try {
        this.startLiveFn();
      } catch (err) {
        this.onLogEvent("ERROR", "Lỗi khi gọi hàm Phát LIVE: " + (err && err.message ? err.message : String(err)), {});
      }

      this._armVerifyStartTimer(isManualTest);
    }

    _armVerifyStartTimer(isManualTest) {
      if (this._verifyStartTimer) clearTimeout(this._verifyStartTimer);
      this._verifyStartTimer = setTimeout(() => {
        if (this.state !== "STARTING") return;
        let liveNow = false;
        try {
          liveNow = Boolean(this.isLiveFn());
        } catch (_) { }
        if (liveNow) {
          this.syncLiveStatus(true);
        } else if (this.startRetryCount < 2) {
          this.startRetryCount += 1;
          this.onLogEvent(
            "RETRY_START",
            `Chưa thấy lên sóng sau 12s -> Thử bấm Phát LIVE lại lần ${this.startRetryCount + 1}/3...`,
            { retry: this.startRetryCount }
          );
          try {
            this.startLiveFn();
          } catch (_) { }
          this._armVerifyStartTimer(isManualTest);
        } else {
          this.triggerFatal("Không thể tự phát LIVE lại sau 3 lần thử");
        }
      }, 12000);
    }

    cancelCooldown() {
      this._clearTimers();
      this.countdownRemaining = 0;
      this.startRetryCount = 0;
      this.state = this.isLiveFn() ? "LIVE" : "IDLE";
      this.onLogEvent("CANCELLED", "Đã hủy đếm ngược tự động phát lại theo yêu cầu người dùng.", {});
      this._emitState();
    }

    resetBreaker() {
      this._clearTimers();
      this.restartTimestamps = [];
      this.consecutiveShortStreams = 0;
      this.startRetryCount = 0;
      this.state = this.isLiveFn() ? "LIVE" : "IDLE";
      this.onLogEvent("BREAKER_RESET", "Đã mở khóa Cầu chì / Reset trạng thái bảo vệ.", {});
      this._emitState();
    }

    manualStartLive() {
      this._clearTimers();
      this.countdownRemaining = 0;
      this.startRetryCount = 0;
      this.consecutiveShortStreams = 0;
      let liveNow = false;
      try {
        liveNow = Boolean(this.isLiveFn());
      } catch (_) { }
      if (liveNow) {
        this.state = "LIVE";
        this.onLogEvent("MANUAL_START_LIVE", "Phòng hiện đang phát LIVE rồi.", {});
        this._emitState();
        return false;
      }
      this.state = "STARTING";
      this.liveStartedAt = 0;
      this._manualStartToken += 1;
      const myToken = this._manualStartToken;
      this.onLogEvent("MANUAL_START_LIVE", "Người dùng bấm Phát LIVE trên màn hình -> Đang bật phát LIVE...", {});
      this._emitState();

      const proceedStart = () => {
        if (this.state !== "STARTING" || this._manualStartToken !== myToken) return;
        try {
          this.startLiveFn();
        } catch (err) {
          this.onLogEvent("ERROR", "Lỗi khi gọi Phát LIVE thủ công: " + (err && err.message ? err.message : String(err)), {});
        }
        this._verifyStartTimer = setTimeout(() => {
          if (this.state !== "STARTING" || this._manualStartToken !== myToken) return;
          let isNowLive = false;
          try {
            isNowLive = Boolean(this.isLiveFn());
          } catch (_) { }
          if (isNowLive) {
            this.syncLiveStatus(true);
          } else {
            this.state = "IDLE";
            this._emitState();
          }
        }, 12000);
      };

      const afterMainReady = () => {
        if (this.state !== "STARTING" || this._manualStartToken !== myToken) return;
        if (this.config.disable_allow_gifts_before_live && typeof this.disableAllowGiftsFn === "function") {
          try {
            this.disableAllowGiftsFn();
          } catch (_) { }
        }
        if (this.config.enable_auto_post_before_live && typeof this.enableAutoPostFn === "function") {
          try {
            this.enableAutoPostFn();
          } catch (_) { }
        }
        const hasHiddenImgDir = Boolean(
          this.config.hidden_image_enabled && String(this.config.hidden_image_library_dir || "").trim()
        );
        const preStartTasks = [];
        let videoRes = { switched: false };

        if (hasHiddenImgDir) {
          if (this.ensureHiddenImageBeforeStartFn) {
            preStartTasks.push(
              new Promise((resolve) => {
                let done = false;
                const finish = (r) => {
                  if (done) return;
                  done = true;
                  resolve(r || { ok: false });
                };
                const t = setTimeout(() => finish({ ok: false, timeout: true }), 3500);
                try {
                  Promise.resolve(this.ensureHiddenImageBeforeStartFn())
                    .then((r) => {
                      clearTimeout(t);
                      finish(r);
                    })
                    .catch(() => {
                      clearTimeout(t);
                      finish({ ok: false });
                    });
                } catch (_) {
                  clearTimeout(t);
                  finish({ ok: false });
                }
              })
            );
          } else if (typeof this.requestSwitchHiddenImageFn === "function") {
            try {
              this.requestSwitchHiddenImageFn();
            } catch (_) { }
          }
        }

        const hasLibDir = Boolean(String(this.config.video_library_dir || "").trim());
        if (hasLibDir && this.ensureVideoBeforeStartFn) {
          preStartTasks.push(
            new Promise((resolve) => {
              let settled = false;
              const finishEnsure = (res) => {
                if (settled) return;
                settled = true;
                videoRes = res || { switched: false };
                resolve(videoRes);
              };
              const safetyTimer = setTimeout(() => finishEnsure({ switched: false, timeout: true }), 4000);
              try {
                Promise.resolve(this.ensureVideoBeforeStartFn())
                  .then((res) => {
                    clearTimeout(safetyTimer);
                    finishEnsure(res);
                  })
                  .catch(() => {
                    clearTimeout(safetyTimer);
                    finishEnsure({ switched: false });
                  });
              } catch (_) {
                clearTimeout(safetyTimer);
                finishEnsure({ switched: false });
              }
            })
          );
        }

        if (preStartTasks.length === 0) {
          proceedStart();
          return;
        }

        Promise.all(preStartTasks).then(() => {
          if (this.state !== "STARTING" || this._manualStartToken !== myToken) return;
          if (videoRes && videoRes.switched) {
            const vName = videoRes.videoName ? ` (${videoRes.videoName})` : "";
            this.onLogEvent(
              "AUTO_LOAD_VIDEO_BEFORE_LIVE",
              `Đã tự động nạp video từ kho trước khi phát LIVE${vName} -> Chờ ổn định hình ảnh rồi Phát LIVE...`,
              { video_name: videoRes.videoName || "" }
            );
            if (this.videoPreloadDelayMs > 0) {
              this._preStartVideoTimer = setTimeout(() => {
                this._preStartVideoTimer = null;
                proceedStart();
              }, this.videoPreloadDelayMs);
              return;
            }
          }
          proceedStart();
        });
      };

      if (this.enterMainStudioBeforeStartFn) {
        let mainSettled = false;
        const finishMain = (res) => {
          if (mainSettled) return;
          mainSettled = true;
          if (this.state !== "STARTING" || this._manualStartToken !== myToken) return;
          if (res && res.blocked) {
            const blk = String(res.blocked).toUpperCase();
            this.state = "IDLE";
            this.onLogEvent(
              `START_LIVE_BLOCKED_${blk}`,
              res.reason || `Không thể tự vào giao diện Studio chính (${blk}).`,
              { blocked: blk }
            );
            this._emitState();
            return;
          }
          afterMainReady();
        };
        const mainSafetyTimer = setTimeout(() => finishMain({ ok: false, blocked: 'LAUNCH_TIMEOUT', reason: 'Hết thời gian chờ vào giao diện Studio chính.' }), 35000);
        try {
          Promise.resolve(this.enterMainStudioBeforeStartFn())
            .then((res) => {
              clearTimeout(mainSafetyTimer);
              finishMain(res);
            })
            .catch(() => {
              clearTimeout(mainSafetyTimer);
              finishMain({ ok: true });
            });
        } catch (_) {
          clearTimeout(mainSafetyTimer);
          finishMain({ ok: true });
        }
      } else {
        afterMainReady();
      }
      return true;
    }

    manualStopLive() {
      this._clearTimers();
      this.countdownRemaining = 0;
      this.startRetryCount = 0;
      this.state = "IDLE";
      this.onLogEvent("MANUAL_STOP_LIVE", "Người dùng bấm Dừng LIVE trên màn hình -> Đang tắt phiên LIVE (không tự phát lại).", {});
      this._emitState();
      try {
        this.stopLiveFn();
      } catch (err) {
        this.onLogEvent("ERROR", "Lỗi khi gọi Dừng LIVE thủ công: " + (err && err.message ? err.message : String(err)), {});
      }
      return true;
    }

    _clearTimers() {
      if (this._cooldownTimer) {
        clearInterval(this._cooldownTimer);
        this._cooldownTimer = null;
      }
      if (this._verifyStartTimer) {
        clearTimeout(this._verifyStartTimer);
        this._verifyStartTimer = null;
      }
      if (this._switchVideoTimer) {
        clearTimeout(this._switchVideoTimer);
        this._switchVideoTimer = null;
      }
      if (this._switchTitleTimer) {
        clearTimeout(this._switchTitleTimer);
        this._switchTitleTimer = null;
      }
      if (this._switchHiddenImageTimer) {
        clearTimeout(this._switchHiddenImageTimer);
        this._switchHiddenImageTimer = null;
      }
      if (this._giftAuthTimer) {
        clearTimeout(this._giftAuthTimer);
        this._giftAuthTimer = null;
      }
      if (this._preStartVideoTimer) {
        clearTimeout(this._preStartVideoTimer);
        this._preStartVideoTimer = null;
      }
      this._manualStartToken += 1;
      this._clearPeriodicVideoTimer();
      this._clearScheduledRestartTimer();
      try {
        this.cancelActionsFn();
      } catch (_) { }
    }

    getStateSnapshot() {
      const oneHourAgo = Date.now() - 3600 * 1000;
      const recent = this.restartTimestamps.filter((ts) => ts > oneHourAgo);
      let isLiveNow = false;
      try {
        isLiveNow = Boolean(this.isLiveFn());
      } catch (_) { }
      return {
        status: this.state,
        is_live: isLiveNow,
        enabled: Boolean(this.config.enabled),
        countdown_remaining: this.countdownRemaining,
        restart_count_total: this.restartCountTotal,
        restarts_last_hour: recent.length,
        last_violation_reason: this.lastViolationReason,
        last_ignored_perception_ts: this.lastIgnoredPerceptionTs,
        current_video_name: this.currentVideoName,
        current_live_title: this.currentLiveTitle,
        last_video_switch_error: this.lastVideoSwitchError,
        next_video_switch_at_ts: this.nextVideoSwitchAtTs,
        next_scheduled_restart_at_ts: this.nextScheduledRestartAtTs,
        last_updated_ts: Date.now()
      };
    }

    _emitState() {
      try {
        this.onStateChange(this.getStateSnapshot());
      } catch (_) { }
    }
  }

  function isMainStudioWindow(argvList, currentHref) {
    try {
      const args = argvList || (typeof process !== "undefined" && process.argv ? process.argv : []);
      const arg = args.find((a) => typeof a === "string" && a.startsWith("--windowInjectedParams="));
      if (arg) {
        const parsed = JSON.parse(arg.slice("--windowInjectedParams=".length));
        const wName = String(parsed.winName || parsed.name || parsed.windowName || "").toLowerCase();
        if (wName && wName !== "main" && wName !== "win_main" && wName !== "main_window") {
          return false;
        }
      }
      const href = String(
        currentHref !== undefined
          ? currentHref
          : typeof location !== "undefined" && location.href
            ? location.href
            : ""
      ).toLowerCase();
      if (!href || href === "about:blank") {
        return false;
      }
      // Strict whitelist when running under TikTok LIVE Studio's /html/<windowName>/ layout:
      // ONLY /html/main/ is WIN_MAIN; all 40+ other windows (preview, notification, vibePanelFloat, etc.) are rejected!
      if (/[\\/]html[\\/]/i.test(href)) {
        return /[\\/]html[\\/]main(?:[\\/]|$)/i.test(href);
      }
      const excluded = [
        "service.html",
        "servicewindow",
        "pluginwindow",
        "livechatfloat",
        "livedatafloat",
        "multiguestfloat",
        "speffectfloat",
        "vibepanelfloat",
        "contextmenu",
        "errordialog",
        "maintransition",
        "projection",
        "preview",
        "notification",
        "anchortask",
        "popup",
        "modal",
        "float"
      ];
      for (const ex of excluded) {
        if (href.includes(ex)) return false;
      }
      return true;
    } catch (_) {
      return false;
    }
  }

  function createThrottledRunner(fn, delayMs = 350) {
    let lastRun = 0;
    let timer = null;
    let pending = false;

    function invoke() {
      lastRun = Date.now();
      pending = false;
      try {
        fn();
      } catch (_) { }
    }

    return {
      trigger() {
        const now = Date.now();
        const remaining = delayMs - (now - lastRun);
        if (remaining <= 0) {
          if (timer) {
            clearTimeout(timer);
            timer = null;
          }
          invoke();
        } else if (!pending) {
          pending = true;
          timer = setTimeout(() => {
            timer = null;
            invoke();
          }, remaining);
        }
      },
      cancel() {
        if (timer) {
          clearTimeout(timer);
          timer = null;
        }
        pending = false;
      }
    };
  }

  function selectNextVideoFromList(allFiles, prevState, randomFn) {
    const validFiles = Array.isArray(allFiles) ? allFiles.filter((f) => typeof f === "string" && f.length > 0) : [];
    if (validFiles.length === 0) {
      return { success: false, error: "Thư mục kho không có file video hợp lệ" };
    }
    const validSet = new Set(validFiles);
    const st = prevState && typeof prevState === "object" ? prevState : {};
    const playedRaw = Array.isArray(st.played_files) ? st.played_files : [];
    let played = [];
    for (const item of playedRaw) {
      if (validSet.has(item) && !played.includes(item)) {
        played.push(item);
      }
    }
    const lastCurrent = typeof st.current_video === "string" && validSet.has(st.current_video) ? st.current_video : "";
    let remaining = validFiles.filter((f) => !played.includes(f));
    let cycleReset = false;

    if (remaining.length === 0) {
      cycleReset = true;
      played = [];
      if (validFiles.length >= 2 && lastCurrent) {
        remaining = validFiles.filter((f) => f !== lastCurrent);
      } else {
        remaining = validFiles.slice();
      }
    }

    const rnd = typeof randomFn === "function" ? randomFn : Math.random;
    const rawIdx = Math.floor(Math.max(0, Math.min(0.9999999, Number(rnd()) || 0)) * remaining.length);
    const chosen = remaining[rawIdx] || remaining[0];
    played.push(chosen);
    const parts = chosen.split(/[\\/]/);
    const videoName = parts[parts.length - 1] || chosen;

    return {
      success: true,
      video_path: chosen,
      video_name: videoName,
      played_count: played.length,
      total_count: validFiles.length,
      cycle_reset: cycleReset,
      next_state: {
        library_dir: st.library_dir || "",
        played_files: played,
        current_video: chosen,
        last_switched_ts: Date.now()
      }
    };
  }

  function findTargetMediaSource(sceneSourcesMap, currentSceneId, preferredName) {
    if (!sceneSourcesMap || typeof sceneSourcesMap !== "object") return null;
    const sceneObj = currentSceneId ? sceneSourcesMap[currentSceneId] : null;
    const dataMap = sceneObj && sceneObj.data ? sceneObj.data : null;
    if (!dataMap || typeof dataMap !== "object") return null;

    const entries = Object.entries(dataMap).map(([key, src]) =>
      Object.assign({ id: key }, src || {})
    );
    const mediaCandidates = entries.filter((s) => {
      if (!s) return false;
      const t = String(s.type || "").toLowerCase();
      if (t === "media" || t === "video") return true;
      if (t) return false; // Strictly ignore non-video sources such as 'image', 'camera', 'browser', 'text'
      if (s.payload && typeof s.payload.file === "string") {
        return /\.(mp4|mov|mkv|flv|webm|avi|m4v|ts)$/i.test(s.payload.file);
      }
      return false;
    });
    if (mediaCandidates.length === 0) return null;

    const pref = String(preferredName || "").trim().toLowerCase();
    if (pref) {
      const exact = mediaCandidates.find((s) => String(s.name || "").trim().toLowerCase() === pref);
      if (exact) return exact;
      const partial = mediaCandidates.find((s) => String(s.name || "").trim().toLowerCase().includes(pref));
      if (partial) return partial;
    }

    const visible = mediaCandidates.find(
      (s) => s.visible !== false && (!s.payload || s.payload.visible !== false)
    );
    return visible || mediaCandidates[0];
  }

  function findTargetImageSource(sceneSourcesMap, currentSceneId, preferredName) {
    if (!sceneSourcesMap || typeof sceneSourcesMap !== "object") return null;
    const sceneObj = currentSceneId ? sceneSourcesMap[currentSceneId] : null;
    const dataMap = sceneObj && sceneObj.data ? sceneObj.data : null;
    if (!dataMap || typeof dataMap !== "object") return null;

    const entries = Object.entries(dataMap).map(([key, src]) =>
      Object.assign({ id: key }, src || {})
    );
    const imgCandidates = entries.filter((s) => s && String(s.type || "").toLowerCase() === "image");
    if (imgCandidates.length === 0) return null;

    const pref = String(preferredName || "").trim().toLowerCase();
    if (pref) {
      const exact = imgCandidates.find((s) => String(s.name || "").trim().toLowerCase() === pref);
      if (exact) return exact;
      const partial = imgCandidates.find((s) => String(s.name || "").trim().toLowerCase().includes(pref));
      if (partial) return partial;
    }

    const namedImage = imgCandidates.find((s) => String(s.name || "").trim().toLowerCase() === "image");
    return namedImage || imgCandidates[0];
  }

  function selectNextImageFromList(allFiles, prevState, randomFn) {
    const st = prevState && typeof prevState === "object" ? Object.assign({}, prevState) : {};
    if (st.current_image && !st.current_video) {
      st.current_video = st.current_image;
    }
    const res = selectNextVideoFromList(allFiles, st, randomFn);
    if (!res.success) {
      return { success: false, error: "Thư mục kho không có file ảnh hợp lệ" };
    }
    const nextState = Object.assign({}, res.next_state, { current_image: res.video_path });
    return {
      success: true,
      image_path: res.video_path,
      image_name: res.video_name,
      used_count: res.played_count,
      total_count: res.total_count,
      cycle_reset: res.cycle_reset,
      next_state: nextState
    };
  }

  function isVideoFileInsideLibrary(filePath, libraryDir) {
    const rawDir = String(libraryDir || "").trim();
    if (!rawDir) return true;
    const rawFile = String(filePath || "").trim().replace(/^file:\/\/\//i, "");
    if (!rawFile) return false;
    const normDir = rawDir.split("\\").join("/").replace(/\/+$/, "").toLowerCase();
    const normFile = rawFile.split("\\").join("/").toLowerCase();
    if (!normDir) return true;
    return normFile.startsWith(normDir + "/");
  }

  function computeVideoSourceLoopFlag(opts) {
    const o = opts && typeof opts === "object" ? opts : {};
    const switchOnEnd = o.switchOnEndEnabled !== false;
    const hasLib = Boolean(o.hasLibraryDir);
    const total = Number(o.totalVideoCount) || 0;
    if (switchOnEnd && hasLib && total >= 2) {
      return false;
    }
    return true;
  }

  function buildOptimizedMediaPayload(basePayload, videoPath, opts) {
    const o = opts && typeof opts === "object" ? opts : {};
    const next = Object.assign({}, basePayload || {}, {
      file: videoPath,
      seek: 0,
      loop: o.shouldLoop !== undefined ? Boolean(o.shouldLoop) : true,
      replayAtStartLive: true
    });
    if (o.optimizeHwDecode !== false) {
      next.enableHW = true;
    }
    return next;
  }

  function extractViewerCountFromAudiencePayload(raw) {
    if (raw === null || raw === undefined) return null;
    const obj = raw && typeof raw === "object" && raw.payload && typeof raw.payload === "object" ? raw.payload : raw;
    if (!obj || typeof obj !== "object") return null;
    const candidates = [obj.total, obj.userCount, obj.viewerCount, obj.onlineAudienceCount];
    for (const val of candidates) {
      if (val === undefined || val === null || val === "") continue;
      const n = Number(val);
      if (Number.isFinite(n) && n >= 0) {
        return Math.floor(n);
      }
    }
    return null;
  }

  function computeHumanTypingDelayMs(text, randomFn) {
    const rnd = typeof randomFn === "function" ? randomFn : Math.random;
    const r = () => Math.max(0, Math.min(0.9999999, Number(rnd()) || 0));
    const str = String(text || "");
    const pauseMs = 600 + Math.floor(r() * 900); // 600..1500ms natural pause
    let charsMs = 0;
    for (let i = 0; i < str.length; i++) {
      charsMs += 80 + Math.floor(r() * 100); // 80..180ms per char
    }
    return Math.min(7000, Math.max(600, pauseMs + charsMs));
  }

  function pickNextChatMessage(messages, usedList, lastSent, randomFn) {
    const clean = Array.isArray(messages)
      ? messages.map((m) => String(m || "").trim()).filter(Boolean)
      : [];
    if (clean.length === 0) {
      return { text: "", nextUsed: [], cycleReset: false };
    }
    const validSet = new Set(clean);
    let used = Array.isArray(usedList)
      ? usedList.filter((x, idx, arr) => validSet.has(x) && arr.indexOf(x) === idx)
      : [];
    let remaining = clean.filter((m) => !used.includes(m));
    let cycleReset = false;

    if (remaining.length === 0) {
      cycleReset = true;
      used = [];
      if (clean.length >= 2 && lastSent && validSet.has(lastSent)) {
        remaining = clean.filter((m) => m !== lastSent);
      } else {
        remaining = clean.slice();
      }
    }

    const rnd = typeof randomFn === "function" ? randomFn : Math.random;
    const idx = Math.floor(Math.max(0, Math.min(0.9999999, Number(rnd()) || 0)) * remaining.length);
    const chosen = remaining[idx] || remaining[0];
    used.push(chosen);
    return { text: chosen, nextUsed: used, cycleReset };
  }

  class AutoChatEngine {
    constructor(opts = {}) {
      this.config = Object.assign(
        {
          auto_chat_enabled: false,
          auto_chat_greeting_enabled: true,
          auto_chat_greetings: ["Hi", "Hello"],
          auto_chat_interval_min_sec: 120,
          auto_chat_interval_max_sec: 360,
          auto_chat_messages: [],
          auto_chat_human_typing: true
        },
        opts.config || {}
      );
      this.sendChatFn = opts.sendChatFn || (async () => ({ success: false, error: "no_sender" }));
      this.onStateChange = opts.onStateChange || (() => { });
      this.onLogEvent = opts.onLogEvent || (() => { });
      this.randomFn = opts.randomFn || Math.random;
      this.greetingDelayOverrideMs = opts.greetingDelayOverrideMs !== undefined ? Number(opts.greetingDelayOverrideMs) : null;
      this.periodicDelayOverrideMs = opts.periodicDelayOverrideMs !== undefined ? Number(opts.periodicDelayOverrideMs) : null;

      this.isLive = false;
      this.sentCount = 0;
      this.lastChatText = "";
      this.lastChatError = "";
      this.nextChatAtTs = 0;
      this._usedPeriodic = [];
      this._lastPeriodicSent = "";
      this._greetingTimer = null;
      this._periodicTimer = null;
      this._activeAbort = null;
      this._isSending = false;
    }

    _r() {
      return Math.max(0, Math.min(0.9999999, Number(this.randomFn()) || 0));
    }

    _computeGreetingDelayMs() {
      if (this.greetingDelayOverrideMs !== null && Number.isFinite(this.greetingDelayOverrideMs)) {
        return Math.max(0, this.greetingDelayOverrideMs);
      }
      return 6000 + Math.floor(this._r() * 8000); // 6..14 seconds after LIVE starts
    }

    _computePeriodicDelayMs() {
      if (this.periodicDelayOverrideMs !== null && Number.isFinite(this.periodicDelayOverrideMs)) {
        return Math.max(0, this.periodicDelayOverrideMs);
      }
      const minSec = Math.max(30, Number(this.config.auto_chat_interval_min_sec) || 120);
      const maxSec = Math.max(minSec, Number(this.config.auto_chat_interval_max_sec) || 360);
      const chosenSec = minSec + Math.floor(this._r() * (maxSec - minSec + 1));
      return chosenSec * 1000;
    }

    updateConfig(newCfg) {
      if (!newCfg || typeof newCfg !== "object") return;
      const wasEnabled = Boolean(this.config.auto_chat_enabled);
      this.config = Object.assign({}, this.config, newCfg);
      const nowEnabled = Boolean(this.config.auto_chat_enabled);

      if (!nowEnabled) {
        this.stopAllTimers();
      } else if (!wasEnabled && this.isLive) {
        this._scheduleNextPeriodic();
      }
    }

    onLiveStateChange(currentlyLive) {
      const nextLive = Boolean(currentlyLive);
      if (nextLive === this.isLive) return;
      this.isLive = nextLive;

      if (!nextLive) {
        this.stopAllTimers();
        return;
      }

      // Transitioned false -> true (new LIVE session started or restarted!)
      this.stopAllTimers();
      if (!this.config.auto_chat_enabled) return;

      const greetings = Array.isArray(this.config.auto_chat_greetings)
        ? this.config.auto_chat_greetings.map((x) => String(x || "").trim()).filter(Boolean)
        : ["Hi", "Hello"];

      if (this.config.auto_chat_greeting_enabled && greetings.length > 0) {
        const delayMs = this._computeGreetingDelayMs();
        this.nextChatAtTs = Date.now() + delayMs;
        this._emitState();
        this._greetingTimer = setTimeout(async () => {
          this._greetingTimer = null;
          if (!this.isLive || !this.config.auto_chat_enabled) return;
          const idx = Math.floor(this._r() * greetings.length);
          const greetText = greetings[idx] || greetings[0];
          await this._dispatchSend(greetText, "greeting");
          if (this.isLive && this.config.auto_chat_enabled) {
            this._scheduleNextPeriodic();
          }
        }, delayMs);
      } else {
        this._scheduleNextPeriodic();
      }
    }

    _scheduleNextPeriodic() {
      if (this._periodicTimer) {
        clearTimeout(this._periodicTimer);
        this._periodicTimer = null;
      }
      if (!this.isLive || !this.config.auto_chat_enabled) {
        this.nextChatAtTs = 0;
        this._emitState();
        return;
      }
      const pool = Array.isArray(this.config.auto_chat_messages)
        ? this.config.auto_chat_messages.map((x) => String(x || "").trim()).filter(Boolean)
        : [];
      if (pool.length === 0) {
        this.nextChatAtTs = 0;
        this._emitState();
        return;
      }
      const delayMs = this._computePeriodicDelayMs();
      this.nextChatAtTs = Date.now() + delayMs;
      this._emitState();
      this._periodicTimer = setTimeout(async () => {
        this._periodicTimer = null;
        if (!this.isLive || !this.config.auto_chat_enabled) return;
        const latestPool = Array.isArray(this.config.auto_chat_messages)
          ? this.config.auto_chat_messages.map((x) => String(x || "").trim()).filter(Boolean)
          : [];
        if (latestPool.length > 0) {
          const picked = pickNextChatMessage(latestPool, this._usedPeriodic, this._lastPeriodicSent, this.randomFn);
          if (picked.text) {
            this._usedPeriodic = picked.nextUsed;
            this._lastPeriodicSent = picked.text;
            await this._dispatchSend(picked.text, "periodic");
          }
        }
        if (this.isLive && this.config.auto_chat_enabled) {
          this._scheduleNextPeriodic();
        }
      }, delayMs);
    }

    async sendManualTest(explicitText) {
      let text = String(explicitText || "").trim();
      if (!text) {
        const pool = Array.isArray(this.config.auto_chat_messages)
          ? this.config.auto_chat_messages.map((x) => String(x || "").trim()).filter(Boolean)
          : [];
        const greetings = Array.isArray(this.config.auto_chat_greetings)
          ? this.config.auto_chat_greetings.map((x) => String(x || "").trim()).filter(Boolean)
          : ["Hi", "Hello"];
        const srcPool = pool.length > 0 ? pool : greetings;
        if (srcPool.length > 0) {
          const picked = pickNextChatMessage(srcPool, this._usedPeriodic, this._lastPeriodicSent, this.randomFn);
          text = picked.text;
        }
      }
      if (!text) text = "Hi";
      return this._dispatchSend(text, "manual_test");
    }

    async _dispatchSend(text, kind) {
      if (!text || this._isSending) return { success: false, error: "busy_or_empty" };
      this._isSending = true;
      const abortSignal = { aborted: false };
      this._activeAbort = abortSignal;
      try {
        const res = await this.sendChatFn(text, {
          kind,
          humanTyping: Boolean(this.config.auto_chat_human_typing),
          abortSignal
        });
        if (abortSignal.aborted) {
          return { success: false, aborted: true };
        }
        if (res && res.success) {
          this.sentCount += 1;
          this.lastChatText = text;
          this.lastChatError = "";
          this._emitState();
          return res;
        }
        this.lastChatError = (res && res.error) ? String(res.error) : "Không gửi được bình luận";
        this._emitState();
        return res || { success: false, error: this.lastChatError };
      } catch (err) {
        this.lastChatError = err && err.message ? err.message : String(err);
        this._emitState();
        return { success: false, error: this.lastChatError };
      } finally {
        if (this._activeAbort === abortSignal) {
          this._activeAbort = null;
        }
        this._isSending = false;
      }
    }

    stopAllTimers() {
      if (this._greetingTimer) {
        clearTimeout(this._greetingTimer);
        this._greetingTimer = null;
      }
      if (this._periodicTimer) {
        clearTimeout(this._periodicTimer);
        this._periodicTimer = null;
      }
      if (this._activeAbort) {
        this._activeAbort.aborted = true;
        this._activeAbort = null;
      }
      this.nextChatAtTs = 0;
      this._emitState();
    }

    getSnapshot() {
      return {
        chat_sent_count: this.sentCount,
        last_chat_text: this.lastChatText,
        next_chat_at_ts: this.nextChatAtTs,
        last_chat_error: this.lastChatError
      };
    }

    _emitState() {
      try {
        this.onStateChange(this.getSnapshot());
      } catch (_) { }
    }
  }

  class ViewerImageFlashController {
    constructor(opts = {}) {
      this.config = Object.assign(
        {
          image_flash_on_viewers_enabled: false,
          image_flash_viewer_threshold: 50,
          image_flash_duration_sec: 5,
          image_flash_cooldown_min: 10
        },
        opts.config || {}
      );
      this.showImageFn = typeof opts.showImageFn === "function" ? opts.showImageFn : () => false;
      this.hideImageFn = typeof opts.hideImageFn === "function" ? opts.hideImageFn : () => false;
      this.onLogEvent = typeof opts.onLogEvent === "function" ? opts.onLogEvent : () => { };
      this.onStateChange = typeof opts.onStateChange === "function" ? opts.onStateChange : () => { };
      this.nowFn = typeof opts.nowFn === "function" ? opts.nowFn : () => Date.now();

      this.isShowing = false;
      this.manualShowing = false;
      this.flashCount = 0;
      this.lastTriggeredAtTs = 0;
      this.cooldownUntilTs = 0;
      this._hideTimer = null;
      this._flashToken = 0;
    }

    updateConfig(newCfg) {
      if (!newCfg || typeof newCfg !== "object") return;
      this.config = Object.assign({}, this.config, newCfg);
    }

    onLiveStateChange(isLive) {
      if (!isLive && (this.isShowing || this.manualShowing)) {
        this._cancelFlash(true);
      }
    }

    evaluateViewers(isLive, viewerCount) {
      if (!isLive) return false;
      if (!this.config.image_flash_on_viewers_enabled) return false;
      if (this.isShowing || this.manualShowing) return false;
      if (viewerCount === null || viewerCount === undefined || viewerCount === "") return false;
      const vNum = Number(viewerCount);
      if (!Number.isFinite(vNum) || vNum < 0) return false;

      const threshold = Math.max(1, Number(this.config.image_flash_viewer_threshold) || 50);
      if (vNum < threshold) return false;

      const now = this.nowFn();
      if (this.cooldownUntilTs > 0 && now < this.cooldownUntilTs) {
        return false;
      }

      const rawDur = Number(this.config.image_flash_duration_sec);
      const durSec = Number.isFinite(rawDur) && rawDur > 0 ? Math.min(300, Math.max(0.01, rawDur)) : 5;
      const rawCd = this.config.image_flash_cooldown_min;
      const parsedCd = rawCd === "" || rawCd === null || rawCd === undefined ? 10 : Number(rawCd);
      const cdMin = Number.isFinite(parsedCd) ? Math.max(0, parsedCd) : 10;

      this.lastTriggeredAtTs = now;
      this.cooldownUntilTs = cdMin > 0 ? now + Math.round(cdMin * 60 * 1000) : 0;
      this.flashCount += 1;

      this._startFlash(durSec, false, {
        viewers: Math.floor(vNum),
        threshold,
        duration_sec: durSec,
        cooldown_min: cdMin
      });
      return true;
    }

    triggerManualTest(durationOverrideSec) {
      const rawDur =
        durationOverrideSec !== undefined && durationOverrideSec !== null && durationOverrideSec !== ""
          ? Number(durationOverrideSec)
          : Number(this.config.image_flash_duration_sec);
      const durSec = Number.isFinite(rawDur) && rawDur > 0 ? Math.min(300, Math.max(0.01, rawDur)) : 5;
      this._startFlash(durSec, true, { duration_sec: durSec });
      return true;
    }

    setManualVisible(visible) {
      const wantShow = Boolean(visible);
      if (this._hideTimer) {
        clearTimeout(this._hideTimer);
        this._hideTimer = null;
      }
      this._flashToken += 1;
      const token = this._flashToken;
      this.isShowing = false;
      this.manualShowing = wantShow;
      this.onLogEvent(
        wantShow ? "IMAGE_MANUAL_SHOW" : "IMAGE_MANUAL_HIDE",
        wantShow
          ? "🖼️ Người dùng chủ động BẬT hiện Ảnh full màn hình (giữ nguyên tới khi bấm ẩn)."
          : "🙈 Người dùng chủ động ẨN Ảnh full màn hình.",
        { visible: wantShow }
      );
      this._emitState();

      let opRes;
      try {
        opRes = wantShow ? this.showImageFn() : this.hideImageFn();
      } catch (_) {
        opRes = false;
      }

      const finish = (ok) => {
        if (token !== this._flashToken) return;
        if (wantShow && ok === false) {
          this.manualShowing = false;
        }
        this._emitState();
      };
      if (opRes && typeof opRes.then === "function") {
        opRes.then((ok) => finish(ok)).catch(() => finish(false));
      } else {
        finish(opRes);
      }
      return true;
    }

    _startFlash(durSec, isTest, meta) {
      if (this._hideTimer) {
        clearTimeout(this._hideTimer);
        this._hideTimer = null;
      }
      this._flashToken += 1;
      const token = this._flashToken;
      this.isShowing = true;
      const durLabel = Number.isInteger(durSec) ? String(durSec) : String(Number(durSec.toFixed(1)));
      if (isTest) {
        this.onLogEvent("IMAGE_FLASH_SHOW", `[TEST] Hiện thử Ảnh full màn hình trong ${durLabel}s...`, meta || {});
      } else {
        const vStr = meta && meta.viewers !== undefined ? meta.viewers : "";
        const tStr = meta && meta.threshold !== undefined ? meta.threshold : "";
        const cdStr = meta && meta.cooldown_min !== undefined ? meta.cooldown_min : 0;
        this.onLogEvent(
          "IMAGE_FLASH_SHOW",
          `👁 Chạm mốc ${vStr}/${tStr} người xem -> Hiện Ảnh trong ${durLabel}s (nghỉ chống trùng ${cdStr} phút)!`,
          meta || {}
        );
      }
      this._emitState();

      let showResult;
      try {
        showResult = this.showImageFn();
      } catch (_) {
        showResult = false;
      }

      const armHideTimer = (shown) => {
        if (token !== this._flashToken || !this.isShowing) return;
        if (shown === false) {
          this.isShowing = false;
          this._emitState();
          return;
        }
        this._hideTimer = setTimeout(() => {
          this._hideTimer = null;
          if (token !== this._flashToken || !this.isShowing) return;
          this.isShowing = false;
          try {
            this.hideImageFn();
          } catch (_) { }
          this.onLogEvent("IMAGE_FLASH_HIDE", `🙈 Đã tự động ẩn lại Ảnh sau ${durLabel}s.`, { duration_sec: durSec });
          this._emitState();
        }, Math.round(durSec * 1000));
      };

      if (showResult && typeof showResult.then === "function") {
        showResult.then((ok) => armHideTimer(ok)).catch(() => armHideTimer(false));
      } else {
        armHideTimer(showResult);
      }
    }

    _cancelFlash(shouldHide) {
      if (this._hideTimer) {
        clearTimeout(this._hideTimer);
        this._hideTimer = null;
      }
      this._flashToken += 1;
      this.isShowing = false;
      this.manualShowing = false;
      if (shouldHide) {
        try {
          this.hideImageFn();
        } catch (_) { }
      }
      this._emitState();
    }

    getSnapshot() {
      return {
        image_flash_showing: this.isShowing,
        image_manual_showing: this.manualShowing,
        image_flash_count: this.flashCount,
        image_flash_cooldown_until_ts: this.cooldownUntilTs
      };
    }

    _emitState() {
      try {
        this.onStateChange(this.getSnapshot());
      } catch (_) { }
    }
  }

  const DIALOG_CONTAINER_SELECTOR =
    '[class*="Dialog"], [class*="dialog" i], [class*="Modal"], [class*="modal" i], [role="dialog"], [role="alertdialog"], [class*="Popup"], [class*="popup" i]';
  const VIOLATION_NODE_SELECTOR =
    '[class*="Dialog"], [class*="dialog" i], [class*="Modal"], [class*="modal" i], [class*="Toast"], [class*="toast" i], [role="dialog"], [role="alertdialog"], [role="alert"]';
  const DISMISS_BTN_LABELS = new Set([
    "ok",
    "đã hiểu",
    "got it",
    "đóng",
    "close",
    "i understand",
    "understand",
    "confirm",
    "xác nhận",
    "dismiss"
  ]);

  function dismissBlockingDialogsInDoc(doc, opts) {
    let clickedCount = 0;
    try {
      if (!doc || typeof doc.querySelectorAll !== "function") return 0;
      const preserveAppeal = !opts || opts.preserveAppealModals !== false;
      const clickedSet = new Set();
      const skippedContainers = [];
      const containers = doc.querySelectorAll(DIALOG_CONTAINER_SELECTOR);
      for (const container of containers) {
        if (!container || typeof container.querySelectorAll !== "function") continue;
        const cTextLower = String(container.textContent || container.innerText || "").toLowerCase();
        const isHardFatal = FATAL_KEYWORDS.some((kw) => cTextLower.includes(kw));
        const isAppealableStrike =
          preserveAppeal && APPEALABLE_STRIKE_KEYWORDS.some((kw) => cTextLower.includes(kw));
        if (isHardFatal || isAppealableStrike) {
          skippedContainers.push(container);
          continue;
        }
        const btns = container.querySelectorAll('button, [role="button"]');
        for (const btn of btns) {
          if (!btn || clickedSet.has(btn) || typeof btn.click !== "function") continue;
          const label = String(btn.textContent || btn.innerText || "").trim().toLowerCase();
          if (DISMISS_BTN_LABELS.has(label)) {
            clickedSet.add(btn);
            try {
              btn.click();
              clickedCount += 1;
            } catch (_) { }
          }
        }
      }
      // Fallback: standalone close icon buttons inside dialogs/overlays
      const iconBtns = doc.querySelectorAll('[class*="closeButton"], [class*="close-btn"], [aria-label="Close"], [aria-label="Đóng"]');
      for (const btn of iconBtns) {
        if (!btn || clickedSet.has(btn) || typeof btn.click !== "function") continue;
        if (skippedContainers.some((c) => c && typeof c.contains === "function" && c.contains(btn))) continue;
        const label = String(btn.textContent || btn.innerText || "").trim().toLowerCase();
        if (label && !DISMISS_BTN_LABELS.has(label) && label !== "×" && label !== "x") continue;
        clickedSet.add(btn);
        try {
          btn.click();
          clickedCount += 1;
        } catch (_) { }
      }
    } catch (_) { }
    return clickedCount;
  }

  const OVERLAY_HINT_RE = /dialog|modal|toast|popup|alert|captcha|bdturing|secsdk|verify/i;

  function isMutationLikelyOverlay(mutation, docBody) {
    if (!mutation || !mutation.addedNodes || mutation.addedNodes.length === 0) return false;
    const target = mutation.target;
    if (docBody && target === docBody) return true;
    if (target && target.nodeType === 1) {
      const tCls = String(target.className || "");
      const tRole = typeof target.getAttribute === "function" ? String(target.getAttribute("role") || "") : "";
      if (OVERLAY_HINT_RE.test(tCls) || OVERLAY_HINT_RE.test(tRole)) return true;
    }
    for (let i = 0; i < mutation.addedNodes.length; i++) {
      const node = mutation.addedNodes[i];
      if (!node || node.nodeType !== 1) continue;
      if (docBody && node.parentNode === docBody) return true;
      const tag = String(node.tagName || "").toUpperCase();
      if (tag === "IFRAME" || tag === "WEBVIEW") return true;
      const cls = String(node.className || "");
      const idStr = String(node.id || "");
      const role = typeof node.getAttribute === "function" ? String(node.getAttribute("role") || "") : "";
      if (OVERLAY_HINT_RE.test(cls) || OVERLAY_HINT_RE.test(idStr) || OVERLAY_HINT_RE.test(role)) {
        return true;
      }
    }
    return false;
  }

  function createStateWriteGate(heartbeatIntervalMs = 4000, nowFn) {
    const hbMs = Math.max(500, Number(heartbeatIntervalMs) || 4000);
    const getNow = typeof nowFn === "function" ? nowFn : () => Date.now();
    let lastSig = "";
    let lastWriteTs = 0;

    function computeSignature(snap) {
      if (!snap || typeof snap !== "object") return "";
      const ls = snap.live_stats && typeof snap.live_stats === "object" ? snap.live_stats : {};
      const ch = snap.channel_info && typeof snap.channel_info === "object" ? snap.channel_info : {};
      const ra = snap.restriction_alert && typeof snap.restriction_alert === "object" ? snap.restriction_alert : null;
      const vs = snap.violation_summary && typeof snap.violation_summary === "object" ? snap.violation_summary : null;
      return JSON.stringify([
        snap.status || "",
        Boolean(snap.is_live),
        Boolean(snap.enabled),
        snap.countdown_remaining || 0,
        snap.restart_count_total || 0,
        snap.restarts_last_hour || 0,
        snap.last_violation_reason || "",
        snap.last_ignored_perception_ts || 0,
        snap.current_video_name || "",
        snap.current_live_title || "",
        snap.last_video_switch_error || "",
        snap.next_video_switch_at_ts || 0,
        snap.next_scheduled_restart_at_ts || 0,
        snap.chat_sent_count || 0,
        snap.last_chat_text || "",
        snap.next_chat_at_ts || 0,
        snap.last_chat_error || "",
        Boolean(snap.image_flash_showing),
        Boolean(snap.image_manual_showing),
        Boolean(snap.hidden_image_visible),
        snap.image_flash_count || 0,
        snap.image_flash_cooldown_until_ts || 0,
        snap.canvas_preview_on === undefined ? null : Boolean(snap.canvas_preview_on),
        ls.viewers === undefined ? null : ls.viewers,
        ls.peak_viewers === undefined ? null : ls.peak_viewers,
        ch.unique_id || "",
        ch.nickname || "",
        ch.follower_count === undefined ? null : ch.follower_count,
        ra ? [Boolean(ra.active), ra.severity || "", ra.reason || ""] : null,
        vs ? vs.tiktok_record_count : null
      ]);
    }

    return {
      shouldWrite(snap, force) {
        const now = getNow();
        const sig = computeSignature(snap);
        if (force || lastWriteTs === 0 || sig !== lastSig || now - lastWriteTs >= hbMs) {
          lastSig = sig;
          lastWriteTs = now;
          return true;
        }
        return false;
      },
      reset() {
        lastSig = "";
        lastWriteTs = 0;
      }
    };
  }

  function createDomViolationScanner(classifyFn, onFatal, onRestart) {
    const handledNodes = new WeakSet();

    function safeQuery(doc) {
      if (!doc || typeof doc.querySelectorAll !== "function") return [];
      try {
        return Array.from(doc.querySelectorAll(VIOLATION_NODE_SELECTOR));
      } catch (_) {
        // Fallback if a mock/older engine doesn't support case-insensitive attribute flag "i"
        try {
          return Array.from(doc.querySelectorAll('[class*="Dialog"], [class*="Modal"], [class*="Toast"], [role="dialog"], [role="alert"]'));
        } catch (__) {
          return [];
        }
      }
    }

    return {
      markExistingAsStale(doc) {
        const nodes = safeQuery(doc);
        for (const node of nodes) {
          if (node && typeof node === "object") {
            handledNodes.add(node);
          }
        }
      },
      scan(doc) {
        const nodes = safeQuery(doc);
        for (const node of nodes) {
          if (!node || typeof node !== "object") continue;
          if (handledNodes.has(node)) continue;
          const txt = String(node.textContent || node.innerText || "");
          if (!txt || txt.length < 15) continue;
          const res = classifyFn(txt);
          if (res && res.category === "FATAL") {
            handledNodes.add(node);
            onFatal(res.reason);
            break;
          } else if (res && res.category === "RESTART") {
            handledNodes.add(node);
            onRestart(res.reason);
            break;
          }
        }
      }
    };
  }

  function pickNextLiveTitle(titles, usedList, lastUsed, randomFn) {
    const res = pickNextChatMessage(titles, usedList, lastUsed, randomFn);
    return {
      title: res.text,
      text: res.text,
      nextUsed: res.nextUsed,
      cycleReset: res.cycleReset
    };
  }

  function resolveIpcDirFromEnvAndArgv(env, argv, pathMod) {
    const pMod = pathMod || require("path");
    if (env && env.TT_AUTO_RESTART_IPC_DIR && String(env.TT_AUTO_RESTART_IPC_DIR).trim()) {
      return String(env.TT_AUTO_RESTART_IPC_DIR).trim();
    }
    if (Array.isArray(argv)) {
      const udArg = argv.find((a) => typeof a === "string" && a.startsWith("--user-data-dir="));
      if (udArg) {
        const ud = udArg.slice("--user-data-dir=".length).replace(/^"|"$/g, "").trim();
        if (ud) {
          return pMod.join(ud, "auto_restart");
        }
      }
    }
    const appDataBase =
      (env && env.APPDATA) ||
      pMod.join((env && env.USERPROFILE) || "", "AppData", "Roaming");
    return pMod.join(appDataBase, "TikTok LIVE Studio", "auto_restart");
  }

  function _normDirForCompare(p) {
    return String(p || "")
      .trim()
      .replace(/^["']+|["']+$/g, "")
      .replace(/\\/g, "/")
      .replace(/\/+$/, "")
      .toLowerCase();
  }

  function _extractUserDataDirFromArgv(argv) {
    if (!Array.isArray(argv)) return "";
    for (let i = 0; i < argv.length; i++) {
      const a = argv[i];
      if (typeof a !== "string") continue;
      if (a.startsWith("--user-data-dir=")) {
        return a.slice("--user-data-dir=".length).replace(/^["']+|["']+$/g, "").trim();
      }
      if (a === "--user-data-dir" && i + 1 < argv.length && typeof argv[i + 1] === "string") {
        return argv[i + 1].replace(/^["']+|["']+$/g, "").trim();
      }
    }
    return "";
  }

  function detectProfileSessionLeak(env, argv) {
    const rawId = env && env.TT_AUTO_RESTART_PROFILE_ID ? String(env.TT_AUTO_RESTART_PROFILE_ID).trim() : "";
    const profileId = Number(rawId);
    if (!rawId || !Number.isFinite(profileId) || profileId <= 0) {
      return { leaked: false, profileId: 0 };
    }
    let expectedDir =
      env && env.TT_AUTO_RESTART_USER_DATA_DIR ? String(env.TT_AUTO_RESTART_USER_DATA_DIR).trim() : "";
    if (!expectedDir && env && env.TT_AUTO_RESTART_IPC_DIR) {
      const ipcNorm = String(env.TT_AUTO_RESTART_IPC_DIR).trim().replace(/[\\/]+$/, "");
      expectedDir = ipcNorm.replace(/[\\/]auto_restart$/i, "");
    }
    if (!expectedDir) {
      return { leaked: false, profileId };
    }
    const actualDir = _extractUserDataDirFromArgv(argv);
    if (!actualDir || _normDirForCompare(actualDir) !== _normDirForCompare(expectedDir)) {
      return {
        leaked: true,
        profileId,
        expectedUserDataDir: expectedDir,
        actualUserDataDir: actualDir,
        ipcDir: env && env.TT_AUTO_RESTART_IPC_DIR ? String(env.TT_AUTO_RESTART_IPC_DIR).trim() : "",
        reason: actualDir ? "mismatched_user_data_dir" : "missing_user_data_dir_after_relaunch"
      };
    }
    return { leaked: false, profileId, expectedUserDataDir: expectedDir, actualUserDataDir: actualDir };
  }

  function extractCommandsFromDoc(rawDoc) {
    if (!rawDoc || typeof rawDoc !== "object") return [];
    if (Array.isArray(rawDoc.queue)) {
      return rawDoc.queue.filter((item) => item && typeof item === "object" && item.cmd);
    }
    if (rawDoc.cmd) {
      return [rawDoc];
    }
    return [];
  }

  function trimJsonlText(rawText, maxLines = 400) {
    const limit = Math.max(1, Number(maxLines) || 400);
    const lines = String(rawText || "")
      .split(/\r?\n/)
      .filter((ln) => ln.trim().length > 0);
    const kept = lines.length > limit ? lines.slice(-limit) : lines;
    return kept.length > 0 ? kept.join("\n") + "\n" : "";
  }

  return {
    HOOK_VERSION,
    resolveIpcDirFromEnvAndArgv,
    classifyPerceptionPayload,
    classifyDomText,
    isWithinEarlyAppealWindow,
    EARLY_APPEAL_WINDOW_MS,
    isMainStudioWindow,
    createThrottledRunner,
    selectNextVideoFromList,
    selectNextImageFromList,
    findTargetMediaSource,
    findTargetImageSource,
    isVideoFileInsideLibrary,
    computeVideoSourceLoopFlag,
    buildOptimizedMediaPayload,
    extractViewerCountFromAudiencePayload,
    computeHumanTypingDelayMs,
    pickNextChatMessage,
    pickNextLiveTitle,
    dismissBlockingDialogsInDoc,
    isMutationLikelyOverlay,
    createStateWriteGate,
    createDomViolationScanner,
    extractCommandsFromDoc,
    trimJsonlText,
    detectProfileSessionLeak,
    AutoChatEngine,
    AutoRestartEngine,
    ViewerImageFlashController
  };
}

const core = createCoreModule();

if (typeof module !== "undefined" && module.exports) {
  module.exports = Object.assign({}, core, { createCoreModule });
}
