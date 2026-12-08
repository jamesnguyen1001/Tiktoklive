"use strict";

const HOOK_VERSION = "3.0.0";

/**
 * TikTok LIVE Studio Auto-Restart Hook (v3.0.0 - Unified Multi-Profile + Content Rotation + CAPTCHA + Hotkey)
 *
 * Works in 2 environments:
 * 1) Node.js test environment (`require('./hook/auto_restart_hook.js')`) -> exports classifiers & AutoRestartEngine.
 * 2) Electron Preload (`servicePreload.js`) -> checks window identity (`WIN_MAIN`), sets up 4-file atomic IPC
 *    in `%APPDATA%\TikTok LIVE Studio\auto_restart\`, and injects Main-World controller via `webFrame.executeJavaScript`.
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

  function classifyDomText(rawText, filterMode) {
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

  function classifyPerceptionPayload(payload, filterMode) {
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

    const textCheck = classifyDomText(combinedText, filterMode);
    if (textCheck.category === "IGNORE" && textCheck.reason.startsWith("restored_or_non_live:")) {
      return textCheck;
    }
    if (textCheck.category === "FATAL") {
      return textCheck;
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
          disable_allow_gifts_before_live: true,
          enable_auto_post_before_live: true,
          scheduled_restart_enabled: false,
          scheduled_restart_min_min: 30,
          scheduled_restart_max_min: 40,
          title_rotation_enabled: false
        },
        opts.config || {}
      );
      this.isLiveFn = opts.isLiveFn || (() => false);
      this.stopLiveFn = opts.stopLiveFn || (() => {});
      this.startLiveFn = opts.startLiveFn || (() => {});
      this.cancelActionsFn = opts.cancelActionsFn || (() => {});
      this.requestSwitchVideoFn = opts.requestSwitchVideoFn || (() => {});
      this.requestSwitchTitleFn = opts.requestSwitchTitleFn || (() => {});
      this.disableAllowGiftsFn = opts.disableAllowGiftsFn || (() => {});
      this.enableAutoPostFn = opts.enableAutoPostFn || (() => {});
      this.videoSwitchDelayMs = opts.videoSwitchDelayMs !== undefined ? Number(opts.videoSwitchDelayMs) : null;
      this.periodicVideoIntervalOverrideMs =
        opts.periodicVideoIntervalOverrideMs !== undefined ? Number(opts.periodicVideoIntervalOverrideMs) : null;
      this.scheduledRestartOverrideMs =
        opts.scheduledRestartOverrideMs !== undefined ? Number(opts.scheduledRestartOverrideMs) : null;
      this.domGraceOverrideMs = opts.domGraceOverrideMs !== undefined ? Number(opts.domGraceOverrideMs) : null;
      this.onStateChange = opts.onStateChange || (() => {});
      this.onLogEvent = opts.onLogEvent || (() => {});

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
      this._periodicVideoTimer = null;
      this._scheduledRestartTimer = null;
      this._giftAuthTimer = null;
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
        } catch (_) {}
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
      } catch (_) {}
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
            } catch (_) {}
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
            } catch (_) {}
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
          } catch (_) {}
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
          } catch (_) {}
        }, titleDelayMs);
      }

      if (this.config.disable_allow_gifts_before_live || this.config.enable_auto_post_before_live) {
        const preLiveDelayMs = Math.min(2800, Math.max(500, Math.floor(seconds * 350)));
        this._giftAuthTimer = setTimeout(() => {
          this._giftAuthTimer = null;
          if (this.state !== "WAITING_COOLDOWN") return;
          if (this.config.disable_allow_gifts_before_live) {
            try {
              this.disableAllowGiftsFn();
            } catch (_) {}
          }
          if (this.config.enable_auto_post_before_live) {
            try {
              this.enableAutoPostFn();
            } catch (_) {}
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
        } catch (_) {}
      }
      if (this.config.enable_auto_post_before_live) {
        try {
          this.enableAutoPostFn();
        } catch (_) {}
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
        } catch (_) {}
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
          } catch (_) {}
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
      } catch (_) {}
      if (liveNow) {
        this.state = "LIVE";
        this.onLogEvent("MANUAL_START_LIVE", "Phòng hiện đang phát LIVE rồi.", {});
        this._emitState();
        return false;
      }
      if (this.config.disable_allow_gifts_before_live && typeof this.disableAllowGiftsFn === "function") {
        try {
          this.disableAllowGiftsFn();
        } catch (_) {}
      }
      if (this.config.enable_auto_post_before_live && typeof this.enableAutoPostFn === "function") {
        try {
          this.enableAutoPostFn();
        } catch (_) {}
      }
      this.state = "STARTING";
      this.onLogEvent("MANUAL_START_LIVE", "Người dùng bấm Phát LIVE trên màn hình -> Đang bật phát LIVE...", {});
      this._emitState();
      try {
        this.startLiveFn();
      } catch (err) {
        this.onLogEvent("ERROR", "Lỗi khi gọi Phát LIVE thủ công: " + (err && err.message ? err.message : String(err)), {});
      }
      this._verifyStartTimer = setTimeout(() => {
        if (this.state !== "STARTING") return;
        let isNowLive = false;
        try {
          isNowLive = Boolean(this.isLiveFn());
        } catch (_) {}
        if (isNowLive) {
          this.syncLiveStatus(true);
        } else {
          this.state = "IDLE";
          this._emitState();
        }
      }, 12000);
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
      if (this._giftAuthTimer) {
        clearTimeout(this._giftAuthTimer);
        this._giftAuthTimer = null;
      }
      this._clearPeriodicVideoTimer();
      this._clearScheduledRestartTimer();
      try {
        this.cancelActionsFn();
      } catch (_) {}
    }

    getStateSnapshot() {
      const oneHourAgo = Date.now() - 3600 * 1000;
      const recent = this.restartTimestamps.filter((ts) => ts > oneHourAgo);
      let isLiveNow = false;
      try {
        isLiveNow = Boolean(this.isLiveFn());
      } catch (_) {}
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
      } catch (_) {}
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
      } catch (_) {}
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
      this.onStateChange = opts.onStateChange || (() => {});
      this.onLogEvent = opts.onLogEvent || (() => {});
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
      } catch (_) {}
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

  function dismissBlockingDialogsInDoc(doc) {
    let clickedCount = 0;
    try {
      if (!doc || typeof doc.querySelectorAll !== "function") return 0;
      const clickedSet = new Set();
      const containers = doc.querySelectorAll(DIALOG_CONTAINER_SELECTOR);
      for (const container of containers) {
        if (!container || typeof container.querySelectorAll !== "function") continue;
        const btns = container.querySelectorAll('button, [role="button"]');
        for (const btn of btns) {
          if (!btn || clickedSet.has(btn) || typeof btn.click !== "function") continue;
          const label = String(btn.textContent || btn.innerText || "").trim().toLowerCase();
          if (DISMISS_BTN_LABELS.has(label)) {
            clickedSet.add(btn);
            try {
              btn.click();
              clickedCount += 1;
            } catch (_) {}
          }
        }
      }
      // Fallback: standalone close icon buttons inside dialogs/overlays
      const iconBtns = doc.querySelectorAll('[class*="closeButton"], [class*="close-btn"], [aria-label="Close"], [aria-label="Đóng"]');
      for (const btn of iconBtns) {
        if (!btn || clickedSet.has(btn) || typeof btn.click !== "function") continue;
        const label = String(btn.textContent || btn.innerText || "").trim().toLowerCase();
        if (label && !DISMISS_BTN_LABELS.has(label) && label !== "×" && label !== "x") continue;
        clickedSet.add(btn);
        try {
          btn.click();
          clickedCount += 1;
        } catch (_) {}
      }
    } catch (_) {}
    return clickedCount;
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

  return {
    HOOK_VERSION,
    resolveIpcDirFromEnvAndArgv,
    classifyPerceptionPayload,
    classifyDomText,
    isMainStudioWindow,
    createThrottledRunner,
    selectNextVideoFromList,
    findTargetMediaSource,
    computeHumanTypingDelayMs,
    pickNextChatMessage,
    pickNextLiveTitle,
    dismissBlockingDialogsInDoc,
    createDomViolationScanner,
    AutoChatEngine,
    AutoRestartEngine
  };
}

const core = createCoreModule();

if (typeof module !== "undefined" && module.exports) {
  module.exports = core;
}

// ============================================================================
// ELECTRON PRELOAD & MAIN-WORLD INJECTION
// ============================================================================
if (typeof process !== "undefined" && process.versions && process.versions.electron) {
  (function initElectronPreloadHook() {
    let electron, fs, path;
    try {
      electron = require("electron");
      fs = require("fs");
      path = require("path");
    } catch (e) {
      return;
    }

    // Handle floating overlay & custom notification toast windows if hide_floating_overlay is enabled
    const _curHref = (typeof location !== "undefined" && location.href ? String(location.href) : "").toLowerCase();
    const _isFloatingOverlay =
      _curHref.includes("livechatfloat") ||
      _curHref.includes("livedatafloat") ||
      _curHref.includes("interactive-notice") ||
      _curHref.includes("custom-notification") ||
      (Array.isArray(process.argv) &&
        process.argv.some((a) => typeof a === "string" && /livechatfloat|livedatafloat|interactive-notice/i.test(a)));

    if (_isFloatingOverlay) {
      const ipcDirOv = core.resolveIpcDirFromEnvAndArgv(process.env, process.argv, path);
      const cfgPathOv = path.join(ipcDirOv, "config.json");
      const checkAndHideOverlay = () => {
        try {
          if (fs.existsSync(cfgPathOv)) {
            const cfgOv = JSON.parse(fs.readFileSync(cfgPathOv, "utf8"));
            if (cfgOv && cfgOv.hide_floating_overlay === false) return;
          }
          if (typeof window !== "undefined") {
            window.close();
          }
        } catch (_) {}
      };
      setTimeout(checkAndHideOverlay, 300);
      setInterval(checkAndHideOverlay, 2500);
      return;
    }

    // Detect if TikTok LIVE Studio opened a dedicated Electron BrowserWindow for CAPTCHA / VerifyCenter
    const _isCaptchaPopupWindow =
      /captcha|bdturing|secsdk|verify[-_.][^/]*tiktok|tiktok[^/]*\/verify/i.test(_curHref);
    if (_isCaptchaPopupWindow) {
      try {
        const ipcDirCap = core.resolveIpcDirFromEnvAndArgv(process.env, process.argv, path);
        if (!fs.existsSync(ipcDirCap)) fs.mkdirSync(ipcDirCap, { recursive: true });
        const alertPath = path.join(ipcDirCap, "captcha_window_alert.json");
        const tmp = `${alertPath}.${process.pid}.tmp`;
        const payload = JSON.stringify(
          {
            active: true,
            severity: "CAPTCHA",
            reason: "captcha_window:" + _curHref.slice(0, 140),
            detected_at: Date.now()
          },
          null,
          2
        );
        fs.writeFileSync(tmp, payload, "utf8");
        fs.renameSync(tmp, alertPath);
      } catch (_) {}
      return;
    }

    // Wait until DOMContentLoaded so location.href is committed before checking WIN_MAIN identity,
    // ensuring secondary windows NEVER attach IPC listeners, poll commands.json, or overwrite state.json!
    if (typeof window === "undefined") {
      return;
    }

    let preloadBooted = false;
    const bootIfMainWindow = () => {
      if (preloadBooted) return;
      if (!core.isMainStudioWindow()) return;
      preloadBooted = true;

      const ipcDir = core.resolveIpcDirFromEnvAndArgv(process.env, process.argv, path);
      const configPath = path.join(ipcDir, "config.json");
      const statePath = path.join(ipcDir, "state.json");
      const commandsPath = path.join(ipcDir, "commands.json");
      const eventsPath = path.join(ipcDir, "events.jsonl");
      const videoStatePath = path.join(ipcDir, "video_state.json");
      const titleStatePath = path.join(ipcDir, "title_state.json");
      const liveCommentsPath = path.join(ipcDir, "live_comments.json");
      const VIDEO_EXTS = new Set([".mp4", ".mkv", ".mov", ".webm", ".flv", ".avi", ".m4v"]);

      function pickNextTitleInPreload() {
        const cfg = safeReadJsonSync(configPath, {});
        const pool = Array.isArray(cfg.live_title_pool)
          ? cfg.live_title_pool.map((x) => String(x || "").trim()).filter(Boolean)
          : [];
        if (pool.length === 0) {
          return { success: false, error: "Danh sách Tiêu đề LIVE đang trống" };
        }
        const prev = safeReadJsonSync(titleStatePath, {});
        const used = Array.isArray(prev.used_titles) ? prev.used_titles : [];
        const lastCur = typeof prev.current_title === "string" ? prev.current_title : "";
        const picked = core.pickNextLiveTitle(pool, used, lastCur);
        if (!picked || !picked.text) {
          return { success: false, error: "Không chọn được tiêu đề tiếp theo" };
        }
        atomicWriteJsonSync(titleStatePath, {
          used_titles: picked.nextUsed,
          current_title: picked.text,
          last_switched_ts: Date.now()
        });
        return {
          success: true,
          title: picked.text,
          playedCount: picked.nextUsed.length,
          totalCount: pool.length,
          cycleReset: Boolean(picked.cycleReset)
        };
      }

      function pickNextVideoInPreload() {
        const cfg = safeReadJsonSync(configPath, {});
        const libDir = String(cfg.video_library_dir || "").trim();
        const sourceName = String(cfg.video_source_name || "").trim();
        if (!libDir || !fs.existsSync(libDir)) {
          return { success: false, error: "Chưa chọn hoặc không tìm thấy thư mục kho video" };
        }
        let entries = [];
        try {
          entries = fs.readdirSync(libDir, { withFileTypes: true });
        } catch (err) {
          return { success: false, error: "Không đọc được thư mục kho video: " + String(err) };
        }
        const allFiles = [];
        for (const ent of entries) {
          if (!ent.isFile()) continue;
          if (ent.name.startsWith(".") || ent.name.startsWith("~")) continue;
          const ext = path.extname(ent.name).toLowerCase();
          if (VIDEO_EXTS.has(ext)) {
            allFiles.push(path.resolve(libDir, ent.name));
          }
        }
        allFiles.sort((a, b) => path.basename(a).toLowerCase().localeCompare(path.basename(b).toLowerCase()));
        const normLib = path.resolve(libDir);
        const prevRaw = safeReadJsonSync(videoStatePath, {});
        const prevState =
          prevRaw && prevRaw.library_dir === normLib
            ? prevRaw
            : { library_dir: normLib, played_files: [], current_video: "", last_switched_ts: 0 };

        const picked = core.selectNextVideoFromList(allFiles, prevState);
        if (!picked.success) {
          return picked;
        }
        picked.next_state.library_dir = normLib;
        atomicWriteJsonSync(videoStatePath, picked.next_state);
        return {
          success: true,
          videoPath: picked.video_path,
          videoName: picked.video_name,
          sourceName,
          playedCount: picked.played_count,
          totalCount: picked.total_count,
          cycleReset: picked.cycle_reset
        };
      }

      function ensureIpcDir() {
        try {
          if (!fs.existsSync(ipcDir)) {
            fs.mkdirSync(ipcDir, { recursive: true });
          }
        } catch (_) {}
      }

      function atomicWriteJsonSync(filePath, obj) {
        ensureIpcDir();
        const tmp = `${filePath}.${process.pid}.tmp`;
        const data = JSON.stringify(obj, null, 2);
        for (let i = 0; i < 4; i++) {
          try {
            fs.writeFileSync(tmp, data, "utf8");
            fs.renameSync(tmp, filePath);
            return;
          } catch (_) {}
        }
        try {
          if (fs.existsSync(tmp)) fs.unlinkSync(tmp);
        } catch (_) {}
      }

      function safeReadJsonSync(filePath, fallback) {
        try {
          if (!fs.existsSync(filePath)) return fallback;
          const txt = fs.readFileSync(filePath, "utf8");
          if (!txt.trim()) return fallback;
          return JSON.parse(txt);
        } catch (_) {
          return fallback;
        }
      }

      function appendEventLogSync(type, message, extra) {
        ensureIpcDir();
        const rec = {
          ts: Date.now(),
          time_str: new Date().toLocaleTimeString("vi-VN", { hour12: false }),
          type,
          message,
          extra: extra || {}
        };
        try {
          fs.appendFileSync(eventsPath, JSON.stringify(rec) + "\n", "utf8");
        } catch (_) {}
      }

      let lastConfigMtimeMs = -1;

      window.addEventListener("message", (event) => {
        const msg = event && event.data;
        if (!msg || msg.__source !== "TT_AUTO_RESTART_MAIN_WORLD") return;
        if (msg.type === "WRITE_STATE") {
          atomicWriteJsonSync(statePath, msg.payload);
        } else if (msg.type === "WRITE_LIVE_COMMENTS") {
          atomicWriteJsonSync(liveCommentsPath, msg.payload);
        } else if (msg.type === "APPEND_EVENT") {
          appendEventLogSync(msg.payload.eventType, msg.payload.message, msg.payload.extra);
          if (msg.payload && msg.payload.eventType === "HOOK_READY") {
            lastConfigMtimeMs = -1;
          }
        } else if (msg.type === "SAVE_CONFIG_FROM_PILL") {
          const cur = safeReadJsonSync(configPath, {});
          atomicWriteJsonSync(configPath, Object.assign({}, cur, msg.payload));
          lastConfigMtimeMs = -1;
        } else if (msg.type === "REQUEST_NEXT_VIDEO") {
          const res = pickNextVideoInPreload();
          if (res.success) {
            window.postMessage(
              { __source: "TT_AUTO_RESTART_PRELOAD", type: "APPLY_VIDEO_SWITCH", payload: res },
              "*"
            );
          } else {
            appendEventLogSync("VIDEO_SWITCH_ERROR", "Không thể đổi video kho: " + (res.error || "Lỗi không xác định"), {});
            window.postMessage(
              { __source: "TT_AUTO_RESTART_PRELOAD", type: "VIDEO_SWITCH_FAILED", payload: { error: res.error || "" } },
              "*"
            );
          }
        } else if (msg.type === "REQUEST_NEXT_TITLE") {
          const res = pickNextTitleInPreload();
          if (res.success) {
            window.postMessage(
              { __source: "TT_AUTO_RESTART_PRELOAD", type: "APPLY_TITLE_SWITCH", payload: res },
              "*"
            );
          } else {
            appendEventLogSync("TITLE_SWITCH_ERROR", "Không thể đổi Tiêu đề LIVE: " + (res.error || "Lỗi không xác định"), {});
          }
        }
      });

      // Poll config.json (only when mtimeMs changed) and commands.json every 1s in preload (WIN_MAIN only!)
      setInterval(() => {
        try {
          if (fs.existsSync(configPath)) {
            const st = fs.statSync(configPath);
            if (st.mtimeMs !== lastConfigMtimeMs) {
              const cfg = safeReadJsonSync(configPath, null);
              if (cfg) {
                lastConfigMtimeMs = st.mtimeMs;
                window.postMessage(
                  { __source: "TT_AUTO_RESTART_PRELOAD", type: "SYNC_CONFIG", payload: cfg },
                  "*"
                );
              }
            }
          }
          if (fs.existsSync(commandsPath)) {
            const cmdObj = safeReadJsonSync(commandsPath, null);
            try {
              fs.unlinkSync(commandsPath);
            } catch (_) {}
            if (cmdObj && cmdObj.cmd) {
              window.postMessage(
                { __source: "TT_AUTO_RESTART_PRELOAD", type: "EXEC_COMMAND", payload: cmdObj },
                "*"
              );
            }
          }
        } catch (_) {}
      }, 1000);

      // Inject Main-World Script once DOM is ready
      const injectToMainWorld = () => {
        if (!core.isMainStudioWindow()) return;

        const mainWorldScript = `
          (function() {
            if (window.__TT_AUTO_RESTART_INSTALLED__) return;
            const createCoreModule = ${createCoreModule.toString()};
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
            function closeAnyBlockingDialogs() {
              try {
                core.dismissBlockingDialogsInDoc(document);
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
                    message: \`[\${kindLabel} - Gõ DOM] Đã nhắn: "\${text}"\`,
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
                    message: \`[\${kindLabel} - Ngầm] Đã nhắn: "\${text}"\`,
                    extra: { text, kind, method: 'room_chat_api', room_id: String(roomId), ui_echoed: uiEchoed }
                  });
                  return { success: true, method: 'room_chat_api', ui_echoed: uiEchoed };
                }
                const promptErr = (resp && resp.data && resp.data.prompts) || \`status_code=\${resp ? resp.status_code : 'unknown'}\`;
                postToPreload('APPEND_EVENT', {
                  eventType: 'AUTO_CHAT_ERROR',
                  message: \`TikTok từ chối gửi chat ("\${text}"): \${promptErr}\`,
                  extra: { text, kind, status_code: resp && resp.status_code }
                });
                return { success: false, error: String(promptErr) };
              } catch (err) {
                const errMsg = err && err.message ? err.message : String(err);
                postToPreload('APPEND_EVENT', {
                  eventType: 'AUTO_CHAT_ERROR',
                  message: \`Lỗi gửi chat ("\${text}"): \${errMsg}\`,
                  extra: { text, kind }
                });
                return { success: false, error: errMsg };
              }
            }

            async function switchMediaSourceVideo(videoPath, preferredSourceName, meta) {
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
                const nextPayload = Object.assign({}, target.payload || {}, { file: videoPath, seek: 0 });
                const replaceSpec = Object.assign({}, target, { payload: nextPayload });
                let switchMethod = 'replaceSource';
                if (typeof svc.source.replaceSource === 'function') {
                  const switchRes = await svc.source.replaceSource(target.id, replaceSpec, { recordHistory: false });
                  if (switchRes && switchRes.result === false) {
                    const errMsg = 'TikTok LIVE Studio từ chối đổi file video: ' + (switchRes.message || 'replaceSource failed');
                    engine.setVideoSwitchResult('', errMsg);
                    postToPreload('APPEND_EVENT', { eventType: 'VIDEO_SWITCH_ERROR', message: errMsg, extra: { source_id: target.id, video_path: videoPath } });
                    return false;
                  }
                } else {
                  switchMethod = 'updateSource';
                  await svc.source.updateSource(target.id, { payload: nextPayload });
                }
                const parts = String(videoPath || '').split(/[\\\\/]/);
                const videoName = (meta && meta.videoName) || parts[parts.length - 1] || videoPath;
                const progress = meta && meta.totalCount ? \` (\${meta.playedCount}/\${meta.totalCount}\${meta.cycleReset ? ' - Vòng mới' : ''})\` : '';
                engine.setVideoSwitchResult(videoName, '');
                postToPreload('APPEND_EVENT', {
                  eventType: 'VIDEO_SWITCHED',
                  message: \`Đã đổi nguồn Video '\${target.name || target.id}' sang: \${videoName}\${progress}\`,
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

            let chatEngine = null;
            function buildCombinedSnapshot(baseSnap) {
              const snap = baseSnap || engine.getStateSnapshot();
              return Object.assign({}, snap, chatEngine ? chatEngine.getSnapshot() : {});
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
                const progress = meta && meta.totalCount ? \` (\${meta.playedCount}/\${meta.totalCount}\${meta.cycleReset ? ' - Vòng mới' : ''})\` : '';
                postToPreload('APPEND_EVENT', {
                  eventType: 'TITLE_SWITCHED',
                  message: \`Đã đổi Tiêu đề LIVE sang: "\${cleanTitle}"\${progress}\`,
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
              disableAllowGiftsFn: () => {
                disableAllowGiftsIfNeeded(true);
              },
              enableAutoPostFn: () => {
                enableAutoPostIfNeeded(true);
              },
              onStateChange: (snap) => {
                if (snap.status === 'LIVE' && lastObservedStatus !== 'LIVE') {
                  closeAnyBlockingDialogs();
                }
                lastObservedStatus = snap.status;
                if (chatEngine) {
                  chatEngine.onLiveStateChange(snap.status === 'LIVE');
                }
                const merged = buildCombinedSnapshot(snap);
                postToPreload('WRITE_STATE', merged);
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
                postToPreload('WRITE_STATE', buildCombinedSnapshot());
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

            // Layer 1A: Hook console.log for "【viewer limit】msg perception"
            const origConsoleLog = console.log;
            console.log = function(...args) {
              try {
                if (args[0] === '【viewer limit】msg perception' && args[1]) {
                  const res = core.classifyPerceptionPayload(args[1], engine.config.filter_mode);
                  if (res.category === 'FATAL') {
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
                        const res = core.classifyPerceptionPayload(params || {}, engine.config.filter_mode);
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
            domScanner = core.createDomViolationScanner(
              (txt) => core.classifyDomText(txt, engine.config.filter_mode),
              (reason) => {
                closeAnyBlockingDialogs();
                engine.triggerFatal(reason);
              },
              (reason) => {
                closeAnyBlockingDialogs();
                engine.triggerRestriction(reason, false, { source: 'dom' });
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
              for (const m of mutations) {
                if (m.addedNodes && m.addedNodes.length > 0) {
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

            // Periodic heartbeat & live status sync every 1.5s
            setInterval(() => {
              hookCollectEvent();
              const liveNow = checkIsCurrentlyLive();
              engine.syncLiveStatus(liveNow);
              if (liveNow) {
                harvestLiveCommentsIfNeeded();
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
                }
              }
              chatEngine.onLiveStateChange(engine.state === 'LIVE');
              scanDomForCaptcha();
              const mergedSnap = buildCombinedSnapshot();
              mergedSnap.hook_version = '${HOOK_VERSION}';
              mergedSnap.channel_info = readChannelInfo();
              refreshTikTokViolationRecord(mergedSnap.channel_info.unique_id);
              mergedSnap.violation_summary = Object.assign({}, cachedViolationSummary);
              mergedSnap.live_stats = readLiveStats(engine.state === 'LIVE', engine.liveStartedAt);
              if (activeRestrictionAlert) mergedSnap.restriction_alert = activeRestrictionAlert;
              postToPreload('WRITE_STATE', mergedSnap);
            }, 1500);

            let activeRestrictionAlert = null;
            let cachedChannelInfo = { unique_id: '', nickname: '', follower_count: null };
            let cachedViolationSummary = { tiktok_record_count: null, unique_id: '', last_fetch_ts: 0 };
            let lastPassportFetchTs = 0;
            let lastCaptchaDomTriggerTs = 0;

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
              let duration = '--:--:--';
              if (isLive && liveStartedAt) {
                const sec = Math.max(0, Math.floor((Date.now() - liveStartedAt) / 1000));
                const h = String(Math.floor(sec / 3600)).padStart(2, '0');
                const m = String(Math.floor((sec % 3600) / 60)).padStart(2, '0');
                const s = String(sec % 60).padStart(2, '0');
                duration = h + ':' + m + ':' + s;
              }
              return { duration, viewers: null, followers: null, likes: null };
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
                engine.updateConfig(msg.payload);
                chatEngine.updateConfig(msg.payload);
              } else if (msg.type === 'APPLY_VIDEO_SWITCH' && msg.payload && msg.payload.videoPath) {
                switchMediaSourceVideo(msg.payload.videoPath, msg.payload.sourceName || engine.config.video_source_name || '', msg.payload);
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
                } else if (cmd === 'SWITCH_TITLE' && msg.payload.title) {
                  applyLiveRoomTitle(msg.payload.title, {
                    playedCount: msg.payload.played_count || 0,
                    totalCount: msg.payload.total_count || 0,
                    cycleReset: Boolean(msg.payload.cycle_reset)
                  });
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

              pill.innerHTML = \`
                <span id="tt-ar-dot" style="width:9px;height:9px;border-radius:50%;background:#00f2ea;display:inline-block;"></span>
                <span id="tt-ar-text" style="font-weight:600;">Auto-Restart: ĐANG BẬT (30s)</span>
                <button id="tt-ar-test-btn" style="background:#fe2c55;color:#fff;border:none;border-radius:6px;padding:3px 8px;font-size:11px;cursor:pointer;font-weight:600;">Test 30s</button>
                <button id="tt-ar-cancel-btn" style="background:#3a3d4a;color:#fff;border:none;border-radius:6px;padding:3px 8px;font-size:11px;cursor:pointer;display:none;">Hủy</button>
              \`;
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
                txt.textContent = \`Đang nghỉ chờ phát lại: \${snap.countdown_remaining}s (Đã phát lại: \${snap.restart_count_total})\`;
                cancelBtn.textContent = 'Hủy đếm ngược';
                cancelBtn.style.display = 'inline-block';
              } else if (snap.status === 'STARTING') {
                dot.style.background = '#00f2ea';
                txt.textContent = \`Đang bật lại LIVE... (Lần #\${snap.restart_count_total})\`;
                cancelBtn.style.display = 'none';
              } else if (snap.status === 'PAUSED_GOAL') {
                dot.style.background = '#00e676';
                txt.textContent = \`🎯 ĐẠT MỤC TIÊU: \${snap.last_violation_reason}\`;
                cancelBtn.textContent = 'Mở khóa';
                cancelBtn.style.display = 'inline-block';
              } else if (snap.status === 'PAUSED_BREAKER' || snap.status === 'PAUSED_FATAL') {
                dot.style.background = '#ff3b5c';
                txt.textContent = \`TẠM DỪNG BẢO VỆ: \${snap.last_violation_reason}\`;
                cancelBtn.textContent = 'Mở khóa';
                cancelBtn.style.display = 'inline-block';
              } else if (snap.status === 'LIVE') {
                dot.style.background = '#00e676';
                txt.textContent = \`Đang canh LIVE (Nghỉ \${cd}s | Đã phát lại: \${snap.restart_count_total})\`;
                cancelBtn.style.display = 'none';
              } else {
                dot.style.background = '#00f2ea';
                txt.textContent = \`Auto-Restart Sẵn sàng (Nghỉ \${cd}s | Đã phát lại: \${snap.restart_count_total})\`;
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
          })();
        `;

        try {
          if (electron.webFrame && typeof electron.webFrame.executeJavaScript === "function") {
            electron.webFrame.executeJavaScript(mainWorldScript).catch((err) => {
              appendEventLogSync(
                "HOOK_INJECT_ERROR",
                "Lỗi nạp Main-World Hook: " + (err && err.message ? err.message : String(err)),
                {}
              );
            });
          }
        } catch (err) {
          appendEventLogSync(
            "HOOK_INJECT_ERROR",
            "Lỗi ngoại lệ nạp Main-World Hook: " + (err && err.message ? err.message : String(err)),
            {}
          );
        }
      };

      injectToMainWorld();
    };

    if (document.readyState === "loading") {
      window.addEventListener("DOMContentLoaded", bootIfMainWindow);
    } else {
      setTimeout(bootIfMainWindow, 100);
    }
  })();
}
