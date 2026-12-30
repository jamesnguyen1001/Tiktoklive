"use strict";

const HOOK_VERSION = "3.0.0";

/**
 * TikTok LIVE Studio Auto-Restart Hook (v3.0.0 - Unified Multi-Profile Preload Entry)
 *
 * Modular layout:
 * - hook/hook_core.js        : Pure testable classifiers, state machines & selectors
 * - hook/main_world.js       : Native Main-World controller (PubSub, Video/Image, DOM, HUD)
 * - hook/auto_restart_hook.js: Electron Preload IPC bridge + Node.js test facade
 */

const coreExports = require("./hook_core.js");
const { createCoreModule } = coreExports;
const core = createCoreModule();

function buildMainWorldScript(mainWorldPath) {
  const fsMod = require("fs");
  const pathMod = require("path");
  const mwPath = mainWorldPath || pathMod.join(__dirname, "main_world.js");
  const mwSource = fsMod.readFileSync(mwPath, "utf8");
  return `(function(){\n${mwSource}\nrunMainWorldHook(${createCoreModule.toString()});\n})();`;
}

function readFullHookSource() {
  const fsMod = require("fs");
  const pathMod = require("path");
  return ["hook_core.js", "main_world.js", "auto_restart_hook.js"]
    .map((f) => fsMod.readFileSync(pathMod.join(__dirname, f), "utf8"))
    .join("\n");
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = Object.assign({}, core, { createCoreModule, buildMainWorldScript, readFullHookSource });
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

    // Guard against TikTok auto-updater relaunching a clone profile without --user-data-dir
    // (which silently falls back to Studio Gốc's %APPDATA%\TikTok LIVE Studio account!).
    const _sessionLeak = core.detectProfileSessionLeak(process.env, process.argv);
    if (_sessionLeak && _sessionLeak.leaked) {
      try {
        const leakIpc = _sessionLeak.ipcDir || core.resolveIpcDirFromEnvAndArgv(process.env, process.argv, path);
        if (leakIpc) {
          if (!fs.existsSync(leakIpc)) fs.mkdirSync(leakIpc, { recursive: true });
          const alertPath = path.join(leakIpc, "relaunch_leak_alert.json");
          const tmp = `${alertPath}.${process.pid}.tmp`;
          fs.writeFileSync(
            tmp,
            JSON.stringify(
              {
                leaked: true,
                profile_id: _sessionLeak.profileId,
                expected_user_data_dir: _sessionLeak.expectedUserDataDir || "",
                actual_user_data_dir: _sessionLeak.actualUserDataDir || "",
                reason: _sessionLeak.reason || "missing_user_data_dir_after_relaunch",
                pid: process.pid,
                detected_at: Date.now()
              },
              null,
              2
            ),
            "utf8"
          );
          fs.renameSync(tmp, alertPath);
          const evPath = path.join(leakIpc, "events.jsonl");
          const rec = {
            ts: Date.now(),
            time_str: new Date().toLocaleTimeString("vi-VN", { hour12: false }),
            type: "PROFILE_LEAK_BLOCKED",
            message:
              "Phát hiện TikTok tự cập nhật làm rơi --user-data-dir (suýt dính acc Studio Gốc) -> Đã chặn & yêu cầu Tool tự mở lại đúng Profile!",
            extra: { profile_id: _sessionLeak.profileId, reason: _sessionLeak.reason }
          };
          fs.appendFileSync(evPath, JSON.stringify(rec) + "\n", "utf8");
        }
      } catch (_) { }
      try {
        if (typeof window !== "undefined" && typeof window.close === "function") {
          setTimeout(() => {
            try { window.close(); } catch (_) { }
          }, 50);
        }
      } catch (_) { }
      return;
    }

    // Handle floating overlay & desktop toast windows if hide_floating_overlay is enabled.
    // TikTok's in-app Notification Center (bell icon -> System) is unaffected and still shows all strikes for appeal.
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
        } catch (_) { }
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
      } catch (_) { }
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
      const imageStatePath = path.join(ipcDir, "image_state.json");
      const titleStatePath = path.join(ipcDir, "title_state.json");
      const liveCommentsPath = path.join(ipcDir, "live_comments.json");
      const VIDEO_EXTS = new Set([".mp4", ".mkv", ".mov", ".webm", ".flv", ".avi", ".m4v"]);
      const IMAGE_EXTS = new Set([".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"]);

      function pickNextImageInPreload() {
        const cfg = safeReadJsonSync(configPath, {});
        const libDir = String(cfg.hidden_image_library_dir || "").trim();
        const sourceName = String(cfg.hidden_image_source_name || "").trim();
        if (!libDir || !fs.existsSync(libDir)) {
          return { success: false, error: "Chưa chọn hoặc không tìm thấy thư mục kho ảnh" };
        }
        let entries = [];
        try {
          entries = fs.readdirSync(libDir, { withFileTypes: true });
        } catch (err) {
          return { success: false, error: "Không đọc được thư mục kho ảnh: " + String(err) };
        }
        const allFiles = [];
        for (const ent of entries) {
          if (!ent.isFile()) continue;
          if (ent.name.startsWith(".") || ent.name.startsWith("~")) continue;
          const ext = path.extname(ent.name).toLowerCase();
          if (IMAGE_EXTS.has(ext)) {
            allFiles.push(path.resolve(libDir, ent.name));
          }
        }
        allFiles.sort((a, b) => path.basename(a).toLowerCase().localeCompare(path.basename(b).toLowerCase()));
        const normLib = path.resolve(libDir);
        const prevRaw = safeReadJsonSync(imageStatePath, {});
        const prevState =
          prevRaw && prevRaw.library_dir === normLib
            ? prevRaw
            : { library_dir: normLib, played_files: [], current_image: "", last_switched_ts: 0 };

        const picked = core.selectNextImageFromList(allFiles, prevState);
        if (!picked.success) {
          return picked;
        }
        picked.next_state.library_dir = normLib;
        atomicWriteJsonSync(imageStatePath, picked.next_state);
        return {
          success: true,
          imagePath: picked.image_path,
          imageName: picked.image_name,
          sourceName,
          usedCount: picked.used_count,
          totalCount: picked.total_count,
          cycleReset: picked.cycle_reset
        };
      }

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

      let lastVideoPickRollbackState = null;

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
        lastVideoPickRollbackState = {
          videoPath: picked.video_path,
          prevState: Object.assign({}, prevState, {
            played_files: Array.isArray(prevState.played_files) ? prevState.played_files.slice() : []
          })
        };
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
        } catch (_) { }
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
          } catch (_) { }
        }
        try {
          if (fs.existsSync(tmp)) fs.unlinkSync(tmp);
        } catch (_) { }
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
          const st = fs.statSync(eventsPath);
          if (st && st.size > 256 * 1024) {
            const raw = fs.readFileSync(eventsPath, "utf8");
            const trimmed = core.trimJsonlText(raw, 400);
            const tmpEv = `${eventsPath}.${process.pid}.trim.tmp`;
            fs.writeFileSync(tmpEv, trimmed, "utf8");
            fs.renameSync(tmpEv, eventsPath);
          }
        } catch (_) { }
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
        } else if (msg.type === "ENSURE_VIDEO_FOR_LIBRARY") {
          const reqId = (msg.payload && msg.payload.reqId) || "";
          const currentFile = String((msg.payload && msg.payload.currentFile) || "").trim();
          const cfg = safeReadJsonSync(configPath, {});
          const libDir = String(cfg.video_library_dir || "").trim();
          if (!libDir || !fs.existsSync(libDir)) {
            window.postMessage(
              {
                __source: "TT_AUTO_RESTART_PRELOAD",
                type: "ENSURE_VIDEO_RESULT",
                payload: {
                  reqId,
                  needsSwitch: false,
                  alreadyValid: false,
                  error: libDir ? "Không tìm thấy thư mục kho video" : ""
                }
              },
              "*"
            );
            return;
          }
          let isCurrentValid = false;
          if (currentFile && core.isVideoFileInsideLibrary(currentFile, libDir)) {
            try {
              isCurrentValid = fs.existsSync(currentFile) && fs.statSync(currentFile).isFile();
            } catch (_) {
              isCurrentValid = false;
            }
          }
          if (isCurrentValid) {
            let totalCount = 0;
            try {
              const ents = fs.readdirSync(libDir, { withFileTypes: true });
              for (const ent of ents) {
                if (!ent.isFile() || ent.name.startsWith(".") || ent.name.startsWith("~")) continue;
                if (VIDEO_EXTS.has(path.extname(ent.name).toLowerCase())) totalCount += 1;
              }
            } catch (_) { }
            window.postMessage(
              {
                __source: "TT_AUTO_RESTART_PRELOAD",
                type: "ENSURE_VIDEO_RESULT",
                payload: { reqId, needsSwitch: false, alreadyValid: true, totalCount }
              },
              "*"
            );
            return;
          }
          const picked = pickNextVideoInPreload();
          if (picked.success) {
            window.postMessage(
              {
                __source: "TT_AUTO_RESTART_PRELOAD",
                type: "ENSURE_VIDEO_RESULT",
                payload: Object.assign({ reqId, needsSwitch: true }, picked)
              },
              "*"
            );
          } else {
            window.postMessage(
              {
                __source: "TT_AUTO_RESTART_PRELOAD",
                type: "ENSURE_VIDEO_RESULT",
                payload: { reqId, needsSwitch: false, error: picked.error || "" }
              },
              "*"
            );
          }
        } else if (msg.type === "REQUEST_NEXT_HIDDEN_IMAGE") {
          const reqId = (msg.payload && msg.payload.reqId) || "";
          const res = pickNextImageInPreload();
          if (res.success) {
            window.postMessage(
              { __source: "TT_AUTO_RESTART_PRELOAD", type: "APPLY_HIDDEN_IMAGE_SWITCH", payload: Object.assign({ reqId }, res) },
              "*"
            );
          } else {
            appendEventLogSync("HIDDEN_IMAGE_ERROR", "Không thể thêm/đổi ảnh ẩn: " + (res.error || "Lỗi không xác định"), {});
            if (reqId) {
              window.postMessage(
                { __source: "TT_AUTO_RESTART_PRELOAD", type: "HIDDEN_IMAGE_SWITCH_FAILED", payload: { reqId, error: res.error || "" } },
                "*"
              );
            }
          }
        } else if (msg.type === "VIDEO_SWITCH_ROLLBACK") {
          const failedPath = msg.payload && msg.payload.videoPath ? String(msg.payload.videoPath) : "";
          if (lastVideoPickRollbackState && (!failedPath || lastVideoPickRollbackState.videoPath === failedPath)) {
            atomicWriteJsonSync(videoStatePath, lastVideoPickRollbackState.prevState);
            lastVideoPickRollbackState = null;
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
            const claimPath = path.join(ipcDir, `commands.claiming.${process.pid}.json`);
            let claimed = false;
            try {
              fs.renameSync(commandsPath, claimPath);
              claimed = true;
            } catch (_) { }
            const readTarget = claimed ? claimPath : commandsPath;
            const cmdDoc = safeReadJsonSync(readTarget, null);
            try {
              if (fs.existsSync(readTarget)) fs.unlinkSync(readTarget);
            } catch (_) { }
            const cmdList = core.extractCommandsFromDoc(cmdDoc);
            for (const cmdObj of cmdList) {
              window.postMessage(
                { __source: "TT_AUTO_RESTART_PRELOAD", type: "EXEC_COMMAND", payload: cmdObj },
                "*"
              );
            }
          }
        } catch (_) { }
      }, 1000);

      // Inject Main-World Script once DOM is ready
      const injectToMainWorld = () => {
        if (!core.isMainStudioWindow()) return;

        const mainWorldScript = buildMainWorldScript();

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
