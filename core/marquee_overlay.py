"""Transparent English Live Commenter Marquee Overlay Server & Positive Comment Filter.

Zero third-party dependencies (Python 3 stdlib only).
Serves a transparent 60fps HTML5 scrolling marquee for TikTok LIVE Studio Browser/Link sources,
filtering out toxic/spam/fake-live accusations and randomly interleaving clearly positive
viewer comments with 'Welcome @user for commenting!' banners.
"""

from __future__ import annotations

import http.server
import json
import random
import re
import socketserver
import threading
import time
from pathlib import Path
from typing import Any, Callable

from core.manager_core import safe_read_json

DEFAULT_MARQUEE_PORT = 18765
DEFAULT_MARQUEE_TEMPLATE = "✨ Welcome {user} for commenting!"
DEFAULT_MARQUEE_IDLE_TEXT = "✨ Welcome to the LIVE! Drop a comment to see your name here ✨"

# Strictly blocked words: profanity (EN/VN), spam links, hate speech, and fake-live/bot accusations
_TOXIC_REGEX = re.compile(
    r"(?:"
    r"https?://|www\.|\.(?:com|net|org|xyz|io|gg|me)\b|t\.me/|"
    r"\b(?:"
    r"fake|bot|bots|recorded|prerecorded|pre-recorded|reupload|re-upload|loop|looping|looped|"
    r"scam|scammer|report|reported|reporting|ban|banned|spam|spammer|"
    r"fuck|fucking|fucked|fucker|shit|shitty|bitch|asshole|bastard|dick|cock|pussy|cunt|slut|whore|"
    r"wtf|stfu|idiot|stupid|dumb|moron|loser|trash|garbage|ugly|disgusting|cringe|boring|hate|"
    r"kill|die|suicide|nazi|racist|nigger|faggot|retard|retarded|"
    r"dm|dkm|dcm|vcl|vl|clm|cc|cmm|ngu|oc\s*cho|rac|lua\s*dao|bao\s*cao|do\s*deu|mat\s*day"
    r")\b|"
    r"shut\s+up|lừa\s*đảo|báo\s*cáo|đồ\s*ngu|óc\s*chó|vãi\s*l|địt|đụ|lồn|cặc"
    r")",
    re.IGNORECASE,
)

# Clearly positive words/phrases (English + common friendly Vietnamese)
_POSITIVE_WORD_REGEX = re.compile(
    r"\b(?:"
    r"hi|hello|hey|heyy|hii|hiii|yo|sup|morning|good\s*morning|good\s*night|good\s*evening|"
    r"nice|good|great|love|loved|loving|lovely|awesome|amazing|cool|cute|funny|haha|hahaha|hehe|hihi|"
    r"lol|lmao|wow|woah|yes|yeah|yep|yay|thanks|thank|thx|ty|best|fire|lit|beautiful|gorgeous|"
    r"super|happy|support|supporting|follow|followed|following|like|liked|enjoy|enjoying|fun|"
    r"perfect|bravo|king|queen|goat|sweet|wonderful|fantastic|respect|pro|clean|chill|vibe|vibes|"
    r"favorite|favourite|entertaining|epic|legend|cutee|adorable|wholesome|brilliant|excellent|"
    r"hay|dep|xinh|tuyet|thich|yeu|dinh|ung\s*ho"
    r")\b|"
    r"keep\s+going|good\s+job|well\s+done|so\s+good|love\s+it|love\s+this|so\s+cool|so\s+funny|"
    r"đẹp|xinh|tuyệt|thích|yêu|dễ\s*thương|đỉnh|xuất\s*sắc|ủng\s*hộ",
    re.IGNORECASE,
)

_POSITIVE_EMOJIS = (
    "❤", "♥", "🔥", "👏", "😍", "🥰", "😊", "😁", "😂", "🤣",
    "👍", "✨", "🎉", "💯", "🙌", "💖", "💕", "🤩", "🥳", "🫶", "⭐", "🌟", "💜", "💙", "🧡",
)


def _clean_text(raw: Any, max_len: int = 120) -> str:
    s = re.sub(r"[\r\n\t]+", " ", str(raw or "")).strip()
    s = re.sub(r"\s{2,}", " ", s)
    if len(s) > max_len:
        s = s[: max_len - 1].rstrip() + "…"
    return s


def is_toxic_comment(text: str) -> bool:
    """Return True if text contains profanity, spam links, or fake-live/bot accusations."""
    s = _clean_text(text, max_len=300)
    if not s:
        return False
    return bool(_TOXIC_REGEX.search(s))


def is_positive_comment(text: str) -> bool:
    """Return True ONLY when text is non-toxic and contains clear positive/friendly signals."""
    s = _clean_text(text, max_len=300)
    if not s or is_toxic_comment(s):
        return False
    if any(em in s for em in _POSITIVE_EMOJIS):
        return True
    return bool(_POSITIVE_WORD_REGEX.search(s))


def _format_user_handle(comment: dict[str, Any]) -> str:
    name = _clean_text(comment.get("nickname") or comment.get("display_id") or "", max_len=24)
    if not name:
        return ""
    return name if name.startswith("@") else f"@{name}"


def filter_comments_for_marquee(
    comments: list[dict[str, Any]],
    filter_mode: str = "block_toxic",
    anchor_user_ids: set[str] | None = None,
    max_items: int = 30,
) -> dict[str, Any]:
    """Filter raw viewer comments according to mode ('block_toxic' | 'strict_positive').

    Always excludes anchor's own comments and any toxic username/content.
    """
    anchor_norm = {str(x).strip().lower() for x in (anchor_user_ids or set()) if str(x).strip()}
    mode = str(filter_mode or "block_toxic").strip().lower()
    if mode not in ("block_toxic", "strict_positive"):
        mode = "block_toxic"

    safe_all: list[dict[str, Any]] = []
    positive_all: list[dict[str, Any]] = []
    blocked_count = 0

    for item in comments or []:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("user_id") or "").strip().lower()
        did = str(item.get("display_id") or "").strip().lower()
        if (uid and uid in anchor_norm) or (did and did in anchor_norm):
            continue

        nick = _clean_text(item.get("nickname") or item.get("display_id") or "", max_len=24)
        content = _clean_text(item.get("content") or "", max_len=120)
        if not nick or not content:
            continue

        if is_toxic_comment(nick) or is_toxic_comment(content):
            blocked_count += 1
            continue

        clean_rec = {
            "id": str(item.get("id") or ""),
            "user_id": str(item.get("user_id") or ""),
            "display_id": str(item.get("display_id") or ""),
            "nickname": nick,
            "handle": _format_user_handle({"nickname": nick}),
            "content": content,
            "ts": int(item.get("ts") or 0),
            "is_positive": is_positive_comment(content),
        }
        if clean_rec["is_positive"]:
            positive_all.append(clean_rec)
        if mode == "strict_positive":
            if clean_rec["is_positive"]:
                safe_all.append(clean_rec)
        else:
            safe_all.append(clean_rec)

    return {
        "safe_comments": safe_all[-max_items:],
        "positive_comments": positive_all[-max_items:],
        "blocked_count": blocked_count,
        "filter_mode": mode,
    }


def build_marquee_items(
    comments: list[dict[str, Any]],
    config: dict[str, Any] | None = None,
    anchor_user_ids: set[str] | None = None,
    rng: random.Random | None = None,
) -> list[dict[str, str]]:
    """Build ordered ticker items combining English Welcome banners + randomly interleaved positive quotes."""
    cfg = config or {}
    mode = str(cfg.get("marquee_filter_mode") or "block_toxic").strip().lower()
    template = str(cfg.get("marquee_template") or DEFAULT_MARQUEE_TEMPLATE).strip() or DEFAULT_MARQUEE_TEMPLATE
    idle_text = str(cfg.get("marquee_idle_text") or DEFAULT_MARQUEE_IDLE_TEXT).strip() or DEFAULT_MARQUEE_IDLE_TEXT
    interleave_pos = bool(cfg.get("marquee_interleave_positive", True))

    filtered = filter_comments_for_marquee(
        comments,
        filter_mode=mode,
        anchor_user_ids=anchor_user_ids,
        max_items=30,
    )
    safe_list = filtered["safe_comments"]
    pos_list = filtered["positive_comments"]

    if not safe_list:
        return [{"kind": "idle", "text": idle_text}]

    # Deduplicate Welcome banners by user handle (keeping newest order)
    seen_handles: set[str] = set()
    unique_welcomes: list[dict[str, Any]] = []
    for c in reversed(safe_list):
        h_low = c["handle"].lower()
        if h_low not in seen_handles:
            seen_handles.add(h_low)
            unique_welcomes.append(c)
    unique_welcomes.reverse()

    welcome_items: list[dict[str, str]] = []
    for c in unique_welcomes[-18:]:
        handle = c["handle"]
        rendered = template.replace("{user}", handle) if "{user}" in template else f"{template} {handle}"
        welcome_items.append({"kind": "welcome", "text": rendered, "user": handle})

    quote_items: list[dict[str, str]] = []
    if interleave_pos and pos_list:
        # Use stable 20s time-bucket seed when no explicit rng is given so the live ticker
        # rotates randomly over time without reshuffling wildly on every 2s poll!
        local_rng = rng if rng is not None else random.Random(int(time.time() // 20))
        pool = list(pos_list)
        local_rng.shuffle(pool)
        for c in pool[:8]:
            quote_text = _clean_text(c["content"], max_len=65)
            quote_items.append(
                {
                    "kind": "positive_quote",
                    "text": f'💬 {c["handle"]}: "{quote_text}"',
                    "user": c["handle"],
                }
            )

    if not quote_items:
        return welcome_items

    # Interleave: 1-2 Welcome banners, then 1 highlighted positive comment quote
    merged: list[dict[str, str]] = []
    q_idx = 0
    step = 2 if len(welcome_items) >= 3 else 1
    for i, w_item in enumerate(welcome_items):
        merged.append(w_item)
        if (i + 1) % step == 0 and q_idx < len(quote_items):
            merged.append(quote_items[q_idx])
            q_idx += 1
    while q_idx < len(quote_items) and len(merged) < 24:
        merged.append(quote_items[q_idx])
        q_idx += 1

    return merged


MARQUEE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>TikTok LIVE Marquee Overlay</title>
<style>
  html, body {
    margin: 0;
    padding: 0;
    width: 100%;
    height: 100%;
    background: transparent;
    overflow: hidden;
    font-family: "Segoe UI", "Inter", system-ui, -apple-system, sans-serif;
    user-select: none;
  }
  .bar {
    position: fixed;
    left: 0;
    right: 0;
    top: 50%;
    transform: translateY(-50%);
    display: flex;
    align-items: center;
    height: 64px;
    background: linear-gradient(90deg, rgba(12, 15, 24, 0.72), rgba(18, 22, 36, 0.58), rgba(12, 15, 24, 0.72));
    border-top: 1px solid rgba(0, 242, 234, 0.35);
    border-bottom: 1px solid rgba(254, 44, 85, 0.35);
    backdrop-filter: blur(4px);
    box-sizing: border-box;
    padding: 0 12px;
    transition: opacity 0.3s ease;
  }
  .bar.hidden {
    opacity: 0;
  }
  .clock-badge {
    flex: 0 0 auto;
    display: flex;
    align-items: center;
    gap: 6px;
    background: rgba(0, 242, 234, 0.16);
    border: 1px solid rgba(0, 242, 234, 0.55);
    color: #00f2ea;
    font-weight: 800;
    font-size: 18px;
    padding: 6px 12px;
    border-radius: 999px;
    margin-right: 14px;
    text-shadow: 0 2px 6px rgba(0,0,0,0.85);
    white-space: nowrap;
  }
  .live-dot {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: #fe2c55;
    box-shadow: 0 0 8px #fe2c55;
    animation: pulse 1.4s infinite;
  }
  @keyframes pulse {
    0%, 100% { opacity: 1; transform: scale(1); }
    50% { opacity: 0.45; transform: scale(0.8); }
  }
  .viewport {
    flex: 1 1 auto;
    overflow: hidden;
    position: relative;
    height: 100%;
    display: flex;
    align-items: center;
    mask-image: linear-gradient(90deg, transparent 0%, #000 3%, #000 97%, transparent 100%);
    -webkit-mask-image: linear-gradient(90deg, transparent 0%, #000 3%, #000 97%, transparent 100%);
  }
  .track {
    display: inline-flex;
    flex-wrap: nowrap;
    align-items: center;
    white-space: nowrap;
    will-change: transform;
  }
  .slot {
    flex: 0 0 auto;
    display: inline-flex;
    align-items: center;
    padding-right: 48px;
    margin: 0;
    box-sizing: border-box;
  }
  .item {
    display: inline-flex;
    align-items: center;
    font-weight: 700;
    letter-spacing: 0.2px;
    text-shadow: 0 2px 8px rgba(0, 0, 0, 0.95), 0 0 2px rgba(0, 0, 0, 1);
  }
  .item.welcome {
    color: #ffffff;
  }
  .item.positive_quote {
    color: #ffe066;
    background: rgba(254, 44, 85, 0.22);
    border: 1px solid rgba(255, 224, 102, 0.65);
    padding: 4px 16px;
    border-radius: 999px;
  }
  .item.idle {
    color: #e8faff;
  }
</style>
</head>
<body>
  <div id="bar" class="bar">
    <div class="clock-badge"><span class="live-dot"></span><span id="clock">00:00:00</span></div>
    <div id="viewport" class="viewport">
      <div id="track" class="track"></div>
    </div>
  </div>
<script>
  const barEl = document.getElementById('bar');
  const clockEl = document.getElementById('clock');
  const trackEl = document.getElementById('track');
  const viewportEl = document.getElementById('viewport');

  let cycleItems = [{ kind: 'idle', text: '✨ Welcome to the LIVE! Drop a comment to see your name here ✨' }];
  let cycleIndex = 0;
  let pendingNewQueue = [];
  let seenKeys = new Set();
  let seenOrder = [];
  let speedPxPerSec = 65;
  let fontSizePx = 26;
  let offsetX = 0;
  let lastFrameTs = performance.now();

  function updateClock() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    clockEl.textContent = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }
  updateClock();
  setInterval(updateClock, 1000);

  function rememberKey(key) {
    if (seenKeys.has(key)) return false;
    seenKeys.add(key);
    seenOrder.push(key);
    if (seenOrder.length > 220) {
      const oldest = seenOrder.shift();
      seenKeys.delete(oldest);
    }
    return true;
  }

  function dequeueNextItem() {
    if (pendingNewQueue.length > 0) {
      return pendingNewQueue.shift();
    }
    if (!cycleItems || cycleItems.length === 0) {
      return { kind: 'idle', text: '✨ Welcome to the LIVE! Drop a comment to see your name here ✨' };
    }
    const item = cycleItems[cycleIndex % cycleItems.length];
    cycleIndex = (cycleIndex + 1) % cycleItems.length;
    return item;
  }

  function createSlotElement(it) {
    const slot = document.createElement('span');
    slot.className = 'slot';
    const span = document.createElement('span');
    span.className = 'item ' + (it.kind || 'welcome');
    span.style.fontSize = fontSizePx + 'px';
    span.textContent = it.text || '';
    slot.appendChild(span);
    return slot;
  }

  // Non-destructive conveyor-belt fill: ONLY appends off-screen at the right edge; NEVER clears visible items!
  function ensureTrackFilled() {
    const targetRightBuffer = Math.max(viewportEl.clientWidth, 640) + 360;
    let added = 0;
    while ((trackEl.scrollWidth - offsetX) < targetRightBuffer && added < 12) {
      const nextIt = dequeueNextItem();
      trackEl.appendChild(createSlotElement(nextIt));
      added += 1;
    }
  }

  function pruneExitedLeftSlots() {
    let guard = 0;
    while (trackEl.firstElementChild && guard < 10) {
      const first = trackEl.firstElementChild;
      const slotW = first.offsetWidth;
      if (slotW > 0 && offsetX >= slotW) {
        trackEl.removeChild(first);
        offsetX -= slotW;
        guard += 1;
      } else {
        break;
      }
    }
  }

  const _pathMatch = window.location.pathname.match(/^\\/marquee\\/([^/?#]+)/);
  const _apiPath = _pathMatch ? ('/api/marquee/' + encodeURIComponent(_pathMatch[1])) : '/api/marquee';

  async function pollMarqueeData() {
    try {
      const resp = await fetch(_apiPath + '?t=' + Date.now(), { cache: 'no-store' });
      if (!resp.ok) return;
      const data = await resp.json();
      if (!data.enabled) {
        barEl.classList.add('hidden');
      } else {
        barEl.classList.remove('hidden');
      }
      speedPxPerSec = Math.max(30, Math.min(260, Number(data.speed_px) || 65));
      fontSizePx = Math.max(16, Math.min(54, Number(data.font_size) || 26));
      barEl.style.height = Math.max(54, fontSizePx + 32) + 'px';

      const items = Array.isArray(data.items) && data.items.length > 0 ? data.items : null;
      if (items) {
        const hadOnlyIdle = cycleItems.length === 1 && cycleItems[0].kind === 'idle';
        cycleItems = items;
        if (cycleIndex >= cycleItems.length) {
          cycleIndex = 0;
        }
        // Enqueue brand-new real comments smoothly at the right edge without interrupting current scroll!
        for (const it of items) {
          if (!it || it.kind === 'idle' || !it.text) continue;
          const key = (it.kind || '') + '|' + it.text;
          if (rememberKey(key)) {
            pendingNewQueue.push(it);
          }
        }
        if (pendingNewQueue.length > 30) {
          pendingNewQueue = pendingNewQueue.slice(-30);
        }
        if (hadOnlyIdle && items[0].kind !== 'idle') {
          cycleIndex = 0;
        }
      }
      ensureTrackFilled();
    } catch (_) {}
  }

  function animate(now) {
    const dt = Math.min(0.08, Math.max(0, (now - lastFrameTs) / 1000));
    lastFrameTs = now;
    offsetX += speedPxPerSec * dt;
    pruneExitedLeftSlots();
    ensureTrackFilled();
    trackEl.style.transform = `translate3d(${-offsetX}px, 0, 0)`;
    requestAnimationFrame(animate);
  }

  ensureTrackFilled();
  pollMarqueeData();
  setInterval(pollMarqueeData, 2500);
  requestAnimationFrame(animate);
</script>
</body>
</html>
"""


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class MarqueeOverlayServer:
    """Lightweight background HTTP server providing transparent /marquee overlay & /api/marquee JSON."""

    def __init__(
        self,
        ipc_dir: Path,
        config_getter: Callable[[], dict[str, Any]],
        port: int = DEFAULT_MARQUEE_PORT,
    ):
        self.ipc_dir = Path(ipc_dir)
        self.config_getter = config_getter
        self.requested_port = int(port)
        self.port: int = self.requested_port
        self._httpd: _ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._profiles: dict[str, tuple[Path, Callable[[], dict[str, Any]]]] = {
            "p_0": (self.ipc_dir, self.config_getter)
        }
        self._profiles_lock = threading.Lock()

    def register_profile(
        self,
        profile_key: str,
        ipc_dir: Path,
        config_getter: Callable[[], dict[str, Any]],
    ) -> None:
        with self._profiles_lock:
            self._profiles[str(profile_key)] = (Path(ipc_dir), config_getter)

    def marquee_url_for(self, profile_key: str = "p_0") -> str:
        if not profile_key or profile_key == "p_0":
            return self.marquee_url
        return f"http://127.0.0.1:{self.port}/marquee/{profile_key}"

    @property
    def marquee_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/marquee"

    @property
    def api_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/api/marquee"

    def get_current_payload(self, profile_key: str = "p_0") -> dict[str, Any]:
        with self._profiles_lock:
            entry = self._profiles.get(profile_key) or (self.ipc_dir, self.config_getter)
        ipc_dir, cfg_getter = entry
        cfg = cfg_getter() or {}
        comments_file = ipc_dir / "live_comments.json"
        raw_doc = safe_read_json(comments_file, default={})
        raw_comments = raw_doc.get("comments") if isinstance(raw_doc.get("comments"), list) else []

        anchor_ids: set[str] = set()
        for key in ("anchor_user_id", "anchor_display_id"):
            val = str(raw_doc.get(key) or "").strip()
            if val:
                anchor_ids.add(val)

        mode = str(cfg.get("marquee_filter_mode") or "block_toxic")
        filtered = filter_comments_for_marquee(
            raw_comments,
            filter_mode=mode,
            anchor_user_ids=anchor_ids,
        )
        items = build_marquee_items(
            raw_comments,
            config=cfg,
            anchor_user_ids=anchor_ids,
        )
        return {
            "enabled": bool(cfg.get("marquee_enabled", True)),
            "font_size": int(cfg.get("marquee_font_size", 26) or 26),
            "speed_px": int(cfg.get("marquee_speed_px", 65) or 65),
            "filter_mode": mode,
            "items": items,
            "stats": {
                "total_raw": len(raw_comments),
                "safe_count": len(filtered["safe_comments"]),
                "positive_count": len(filtered["positive_comments"]),
                "blocked_count": filtered["blocked_count"],
            },
        }

    def start(self) -> int:
        if self._httpd is not None:
            return self.port

        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                path_only = self.path.split("?", 1)[0]
                if path_only in ("/", "/marquee", "/marquee.html") or path_only.startswith("/marquee/"):
                    body = MARQUEE_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path_only == "/api/marquee" or path_only.startswith("/api/marquee/") or path_only.startswith("/api/items/"):
                    prof_key = "p_0"
                    if path_only.startswith("/api/marquee/"):
                        prof_key = path_only[len("/api/marquee/"):].strip("/") or "p_0"
                    elif path_only.startswith("/api/items/"):
                        prof_key = path_only[len("/api/items/"):].strip("/") or "p_0"
                    payload = json.dumps(owner.get_current_payload(prof_key), ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    self.send_response(404)
                    self.end_headers()

        ports_to_try = [self.requested_port]
        if self.requested_port > 0:
            ports_to_try.extend(range(self.requested_port + 1, self.requested_port + 10))
            ports_to_try.append(0)

        last_err: Exception | None = None
        for p in ports_to_try:
            try:
                self._httpd = _ThreadingHTTPServer(("127.0.0.1", p), Handler)
                self.port = int(self._httpd.server_address[1])
                break
            except OSError as exc:
                last_err = exc
        if self._httpd is None:
            raise RuntimeError(f"Không thể khởi động Marquee Overlay Server: {last_err}")

        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
            self._thread = None
