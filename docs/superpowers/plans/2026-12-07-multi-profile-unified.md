# TikTok LIVE Manager v3.0 — Unified Multi-Profile Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Nâng cấp `C:\Users\pc\Desktop\tiktok_live` thành công cụ **TikTok LIVE Manager v3.0 Unified Multi-Profile** kết hợp quản lý đa profile, Proxy HTTP/SOCKS5 riêng, tiện ích cửa sổ/hotkey/hẹn giờ, quét CAPTCHA đa lớp với toàn bộ tính năng xoay Video, xoay Tiêu đề, Auto-Chat, Marquee Overlay và Auto-Update qua GitHub.

**Architecture:** Mở rộng gói `core/` bằng 6 module đa luồng thuần thư viện chuẩn Python 3 (không cài thêm thư viện ngoài), nâng cấp `video_library.py` & `title_rotation.py` với khóa chống trùng xuyên profile, nâng cấp `marquee_overlay.py` thành 1 HTTP server dùng chung theo `/marquee/<profile_id>`, hợp nhất `hook/auto_restart_hook.js` lên `v3.0.0` có định tuyến IPC theo từng profile, và nâng cấp giao diện `tiktok_auto_restart.py` sang Dashboard 2 cột Dark `ttk`.

**Tech Stack:** Python 3.12+ (100% Standard Library: `tkinter`, `ttk`, `socket`, `urllib.request`, `ctypes`, `winreg`, `subprocess`, `threading`, `http.server`, `json`, `pathlib`, `re`, `unittest`) + Electron Preload/Main-World JavaScript (Node.js verified).

## Global Constraints

- **Zero Third-Party Dependencies:** Không import `psutil`, `requests`, `customtkinter` hay bất kỳ package `pip` nào ngoài stdlib Python 3.
- **Backward Compatibility:** Studio Gốc (`p_id = 0`, `%APPDATA%\TikTok LIVE Studio\auto_restart\`) và toàn bộ 56 unit test hiện có trong `tests/` phải tiếp tục chạy xanh (hoặc được cập nhật có kiểm soát cho UI mới).
- **Auto-Updater Compatibility:** Mọi file runtime mới đều nằm trong `core/*.py`, `hook/*.js` và `tiktok_auto_restart.py` để `core/updater.py` tự động đóng gói và cập nhật qua GitHub.
- **OS Target:** Windows 10/11 64-bit (`nt`), nhưng unit test phải cô lập được phần Win32/Registry khi chạy test tự động.
- **Working Directory:** `C:\Users\pc\Desktop\tiktok_live`.

---

### Task 1: `core/paths.py` — Multi-Profile AppData, Long-Path Removal & Auto-Resolve Studio Version

**Files:**
- Create: `core/paths.py`
- Test: `tests/test_paths.py`

**Interfaces:**
- Consumes: `core.manager_core.discover_tiktok_studio_paths`, `core.manager_core.safe_read_json`
- Produces:
  - `APP_DATA_FOLDER_NAME = "TikTokLiveMultiManager"`
  - `app_data_dir(custom_appdata: str | Path | None = None) -> Path`
  - `profiles_root_dir(custom_appdata: str | Path | None = None) -> Path`
  - `default_studio_data_dir(custom_appdata: str | Path | None = None) -> Path`
  - `long_path(path: str | Path) -> str`
  - `force_remove(path: str | Path, tries: int = 4, wait: float = 0.2) -> bool`
  - `resolve_current_studio_exe(install_dir: str | Path | None, fallback_exe: str | Path | None = None) -> tuple[Path | None, str | None]`

- [ ] **Step 1: Write failing tests in `tests/test_paths.py`**

```python
import json
import tempfile
import unittest
from pathlib import Path

from core.paths import (
    app_data_dir,
    default_studio_data_dir,
    force_remove,
    long_path,
    profiles_root_dir,
    resolve_current_studio_exe,
)


class TestPaths(unittest.TestCase):
    def test_app_and_profile_dirs_created(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ad = app_data_dir(base)
            pr = profiles_root_dir(base)
            ds = default_studio_data_dir(base)
            self.assertEqual(ad, base / "TikTokLiveMultiManager")
            self.assertTrue(ad.is_dir())
            self.assertEqual(pr, ad / "profiles")
            self.assertTrue(pr.is_dir())
            self.assertEqual(ds, base / "TikTok LIVE Studio")

    def test_force_remove_deletes_readonly_nested_tree(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "nested" / "sub"
            target.mkdir(parents=True)
            f = target / "locked.txt"
            f.write_text("hello", encoding="utf-8")
            f.chmod(0o444)
            ok = force_remove(Path(td) / "nested")
            self.assertTrue(ok)
            self.assertFalse((Path(td) / "nested").exists())

    def test_resolve_current_studio_exe_follows_launcher_config_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "TikTok LIVE Studio"
            v_old = root / "1.40.2"
            v_new = root / "1.41.2"
            v_old.mkdir(parents=True)
            v_new.mkdir(parents=True)
            exe_new = v_new / "TikTok LIVE Studio.exe"
            exe_new.write_bytes(b"MZ")
            (root / "launcher_config.json").write_text(
                json.dumps({"cur_path": "1.41.2"}), encoding="utf-8"
            )
            exe, ver = resolve_current_studio_exe(root, v_old / "TikTok LIVE Studio.exe")
            self.assertEqual(exe, exe_new)
            self.assertEqual(ver, "1.41.2")
            self.assertTrue(long_path(exe_new).endswith("TikTok LIVE Studio.exe"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_paths.py -v`  
Expected: FAIL with `ModuleNotFoundError: No module named 'core.paths'`

- [ ] **Step 3: Implement `core/paths.py`**

Implement `app_data_dir`, `profiles_root_dir`, `default_studio_data_dir`, `long_path` (adds `\\?\` on `os.name == "nt"`), `force_remove` (handles `S_IWRITE` on error + retries), and `resolve_current_studio_exe` (reads `launcher_config.json` -> `cur_path`, falls back to scanning version subdirectories sorted descending by version tuple, then `fallback_exe` if it exists).

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests/test_paths.py -v`  
Expected: 3 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add core/paths.py tests/test_paths.py
git commit -m "feat(paths): add multi-profile paths and auto-resolve Studio version"
```

---

### Task 2: `core/shutdown_timer.py` — Per-Profile Scheduled Shutdown Timer

**Files:**
- Create: `core/shutdown_timer.py`
- Test: `tests/test_shutdown_timer.py`

**Interfaces:**
- Consumes: none (stdlib only)
- Produces:
  - `WARN_BEFORE_S = 60`
  - `parse_when(text: str, now: float | None = None) -> float | None`
  - `format_remaining(seconds: float) -> str`
  - `class ShutdownTimers` with `.set(p_id, deadline)`, `.cancel(p_id)`, `.get(p_id)`, `.remaining(p_id, now)`, `.active_ids()`, `.pop_due(now)`, `.pop_warn(now)`

- [ ] **Step 1: Write failing tests in `tests/test_shutdown_timer.py`**

```python
import datetime as dt
import unittest

from core.shutdown_timer import ShutdownTimers, format_remaining, parse_when


class TestShutdownTimer(unittest.TestCase):
    def test_parse_when_durations_and_clock(self):
        base = dt.datetime(2026, 12, 7, 20, 0, 0).timestamp()
        self.assertEqual(parse_when("90p", now=base), base + 90 * 60)
        self.assertEqual(parse_when("1h30", now=base), base + 90 * 60)
        self.assertEqual(parse_when("2h", now=base), base + 120 * 60)
        self.assertEqual(parse_when("22:30", now=base), dt.datetime(2026, 12, 7, 22, 30, 0).timestamp())
        # Earlier clock rolls to tomorrow
        self.assertEqual(parse_when("07:05", now=base), dt.datetime(2026, 12, 8, 7, 5, 0).timestamp())
        self.assertIsNone(parse_when("abc", now=base))

    def test_format_remaining_and_pop_due_warn(self):
        self.assertEqual(format_remaining(3665), "1h01p")
        self.assertEqual(format_remaining(125), "2p05s")
        timers = ShutdownTimers()
        timers.set(1, 1000.0)
        self.assertEqual(timers.pop_warn(now=900.0), [])
        self.assertEqual(timers.pop_warn(now=950.0), [1])
        self.assertEqual(timers.pop_warn(now=960.0), [])  # warned once
        self.assertEqual(timers.pop_due(now=999.0), [])
        self.assertEqual(timers.pop_due(now=1000.0), [1])
        self.assertIsNone(timers.get(1))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_shutdown_timer.py -v`  
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `core/shutdown_timer.py`**

Implement `parse_when` (minutes `"90"`, `"90p"`, `"45m"`, hours+minutes `"2h"`, `"1h30"`, `"1g 30p"`, clock `"HH:MM"`), `format_remaining`, and `ShutdownTimers`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests/test_shutdown_timer.py -v`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add core/shutdown_timer.py tests/test_shutdown_timer.py
git commit -m "feat(timer): add per-profile scheduled shutdown timers"
```

---

### Task 3: `core/proxy_helper.py` — Pure Stdlib HTTP & SOCKS5 Proxy Forwarder

**Files:**
- Create: `core/proxy_helper.py`
- Test: `tests/test_proxy_helper.py`

**Interfaces:**
- Consumes: none (stdlib `socket`, `threading`, `base64`, `struct`, `urllib.request`, `urllib.parse`)
- Produces:
  - `class ParsedProxy(scheme, host, port, username="", password="")`
  - `parse_proxy(raw: str, default_scheme: str = "http") -> ParsedProxy | None`
  - `class LocalAuthProxyForwarder(target: ParsedProxy, local_port: int = 0)` with `.start() -> int`, `.stop()`
  - `ensure_chromium_proxy_arg(profile_id: int, raw_proxy: str) -> str | None`
  - `stop_proxy_forwarder(profile_id: int) -> None`
  - `stop_all_proxy_forwarders() -> None`
  - `check_proxy_connection(raw_proxy: str, timeout: float = 8.0) -> tuple[bool, str, str | None]`

- [ ] **Step 1: Write failing tests in `tests/test_proxy_helper.py`**

```python
import socket
import threading
import unittest

from core.proxy_helper import (
    LocalAuthProxyForwarder,
    ensure_chromium_proxy_arg,
    parse_proxy,
    stop_all_proxy_forwarders,
)


class TestProxyHelper(unittest.TestCase):
    def tearDown(self):
        stop_all_proxy_forwarders()

    def test_parse_proxy_formats(self):
        p1 = parse_proxy("1.2.3.4:8080")
        self.assertEqual((p1.scheme, p1.host, p1.port, p1.username, p1.password), ("http", "1.2.3.4", 8080, "", ""))
        p2 = parse_proxy("1.2.3.4:8080:user:pass")
        self.assertEqual((p2.scheme, p2.host, p2.port, p2.username, p2.password), ("http", "1.2.3.4", 8080, "user", "pass"))
        p3 = parse_proxy("socks5://alice:secret@5.6.7.8:1080")
        self.assertTrue(p3.is_socks5)
        self.assertTrue(p3.has_auth)
        self.assertEqual((p3.host, p3.port, p3.username, p3.password), ("5.6.7.8", 1080, "alice", "secret"))
        self.assertIsNone(parse_proxy("not-a-proxy"))

    def test_local_forwarder_injects_proxy_authorization_header(self):
        received = []
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        upstream_port = srv.getsockname()[1]

        def accept_once():
            conn, _ = srv.accept()
            data = conn.recv(4096)
            received.append(data)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK")
            conn.close()
            srv.close()

        t = threading.Thread(target=accept_once, daemon=True)
        t.start()

        target = parse_proxy(f"http://u1:p1@127.0.0.1:{upstream_port}")
        fwd = LocalAuthProxyForwarder(target)
        local_port = fwd.start()
        try:
            with socket.create_connection(("127.0.0.1", local_port), timeout=3) as cli:
                cli.sendall(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n")
                resp = cli.recv(4096)
            self.assertIn(b"200 OK", resp)
            t.join(timeout=2)
            self.assertTrue(received)
            self.assertIn(b"Proxy-Authorization: Basic dTE6cDE=", received[0])
        finally:
            fwd.stop()

    def test_ensure_chromium_proxy_arg_direct_vs_local_forwarder(self):
        self.assertEqual(ensure_chromium_proxy_arg(1, "1.2.3.4:8080"), "http://1.2.3.4:8080")
        arg_auth = ensure_chromium_proxy_arg(2, "http://u:p@1.2.3.4:8080")
        self.assertTrue(arg_auth.startswith("http://127.0.0.1:"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_proxy_helper.py -v`  
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `core/proxy_helper.py`**

Implement `ParsedProxy`, `parse_proxy`, `open_socks5_tunnel` (RFC 1928 + RFC 1929 user/pass auth), `LocalAuthProxyForwarder` (handles `CONNECT` & plain HTTP requests, strips inbound `Proxy-Authorization` and injects upstream Basic auth or opens SOCKS5 tunnel), `ensure_chromium_proxy_arg`, `stop_proxy_forwarder`, `stop_all_proxy_forwarders`, and `check_proxy_connection` using `urllib.request.ProxyHandler` + `build_opener`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests/test_proxy_helper.py -v`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add core/proxy_helper.py tests/test_proxy_helper.py
git commit -m "feat(proxy): add stdlib HTTP/SOCKS5 local proxy forwarder and tester"
```

---

### Task 4: `core/window_manager.py` & `core/channel_info.py` (Pure Stdlib)

**Files:**
- Create: `core/window_manager.py`
- Create: `core/channel_info.py`
- Test: `tests/test_window_and_channel.py`

**Interfaces:**
- Consumes: none (stdlib `ctypes`, `winreg`, `urllib.request`, `re`, `json`, `threading`, `time`)
- Produces:
  - `core/window_manager.py`: `WinInfo`, `tiktok_windows(min_size=200)`, `tile_studio_windows() -> tuple[int, str]`, `hide_floating_overlays() -> int`, `restore_hidden_overlays() -> int`, `set_studio_windows_notifications(enabled: bool) -> bool`
  - `core/channel_info.py`: `clean_unique_id(raw)`, `channel_url(unique_id)`, `parse_channel_stats_from_html(html, fallback_uid="")`, `fetch_tiktok_channel_stats(unique_id, timeout=8.0)`, `ChannelStatsCache(ttl_seconds=90.0)`

- [ ] **Step 1: Write failing tests in `tests/test_window_and_channel.py`**

```python
import unittest

from core.channel_info import (
    ChannelStatsCache,
    channel_url,
    clean_unique_id,
    parse_channel_stats_from_html,
)
from core.window_manager import WinInfo


class TestWindowAndChannel(unittest.TestCase):
    def test_clean_unique_id_and_url(self):
        self.assertEqual(clean_unique_id("  @shop_live_1 "), "shop_live_1")
        self.assertEqual(channel_url("@shop_live_1"), "https://www.tiktok.com/@shop_live_1")
        self.assertEqual(channel_url(""), "")

    def test_parse_channel_stats_from_html(self):
        html = (
            '<html><script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">'
            '{"__DEFAULT_SCOPE__":{"webapp.user-detail":{"userInfo":{'
            '"user":{"uniqueId":"demo_live","nickname":"Demo Shop"},'
            '"stats":{"followerCount":12345,"heartCount":98765}}}}}'
            "</script></html>"
        )
        stats = parse_channel_stats_from_html(html)
        self.assertEqual(stats["unique_id"], "demo_live")
        self.assertEqual(stats["nickname"], "Demo Shop")
        self.assertEqual(stats["follower_count"], 12345)
        self.assertEqual(stats["heart_count"], 98765)

    def test_win_info_dimensions_and_cache_empty(self):
        w = WinInfo(hwnd=1, pid=2, exe="tiktok live studio.exe", title="T", left=10, top=20, right=810, bottom=620)
        self.assertEqual((w.width, w.height), (800, 600))
        cache = ChannelStatsCache(ttl_seconds=90.0)
        self.assertIsNone(cache.get_cached("unknown_user"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_window_and_channel.py -v`  
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `core/window_manager.py` and `core/channel_info.py`**

- In `core/window_manager.py`, resolve process exe name from `pid` using Win32 `kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` + `QueryFullProcessImageNameW` (100% pure `ctypes`, zero `psutil`!). Implement `tiktok_windows`, `tile_studio_windows`, `hide_floating_overlays`, `restore_hidden_overlays`, `set_studio_windows_notifications`.
- In `core/channel_info.py`, implement `clean_unique_id`, `channel_url`, `parse_channel_stats_from_html` (JSON rehydration + regex fallback), `fetch_tiktok_channel_stats` (using `urllib.request.Request` + `urlopen`), and `ChannelStatsCache`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests/test_window_and_channel.py -v`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add core/window_manager.py core/channel_info.py tests/test_window_and_channel.py
git commit -m "feat(win-channel): add stdlib window manager and TikTok channel stats cache"
```

---

### Task 5: `core/clone_manager.py` — Multi-Profile Lifecycle & Auto-Version Resolve

**Files:**
- Create: `core/clone_manager.py`
- Test: `tests/test_clone_manager.py`

**Interfaces:**
- Consumes: `core.paths`, `core.proxy_helper`, `core.manager_core.discover_tiktok_studio_paths`
- Produces:
  - `BASE_DEBUG_PORT = 9333`
  - `class StudioProfile(id, name, proxy="", port=0, auto_restart_enabled=True, notes="")`
  - `class CloneManager(config_file=None, profiles_dir=None, exe_path=None, install_dir=None)` with `.load()`, `.save()`, `.add_profile()`, `.update_profile()`, `.get_profile()`, `.refresh_studio_exe()`, `.get_running_status_snapshot()`, `.launch_profile(p_id)`, `.launch_profiles_staggered(p_ids, delay_sec=3.5)`, `.stop_profile(p_id)`, `.stop_all()`, `.wipe_profile_data(p_id)`, `.delete_profile(p_id)`, `.launch_original_studio()`, `.stop_original_studio()`

- [ ] **Step 1: Write failing tests in `tests/test_clone_manager.py`**

```python
import json
import tempfile
import unittest
from pathlib import Path

from core.clone_manager import CloneManager, StudioProfile


class TestCloneManager(unittest.TestCase):
    def test_crud_and_port_allocation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mgr = CloneManager(
                config_file=root / "profiles_config.json",
                profiles_dir=root / "profiles",
                exe_path="",
                install_dir="",
            )
            self.assertEqual(len(mgr.profiles), 1)
            p2 = mgr.add_profile("Shop 2", proxy="1.2.3.4:8080", notes="ca toi")
            self.assertEqual(p2.id, 2)
            self.assertNotEqual(p2.port, mgr.profiles[0].port)
            mgr.update_profile(2, name="Shop 2 VIP", proxy="socks5://1.2.3.4:1080")
            self.assertEqual(mgr.get_profile(2).name, "Shop 2 VIP")

            # Reload from disk
            mgr2 = CloneManager(
                config_file=root / "profiles_config.json",
                profiles_dir=root / "profiles",
            )
            self.assertEqual(len(mgr2.profiles), 2)
            self.assertEqual(mgr2.get_profile(2).name, "Shop 2 VIP")

    def test_refresh_studio_exe_updates_stale_version_path(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            studio = root / "Studio"
            (studio / "1.41.2").mkdir(parents=True)
            exe_new = studio / "1.41.2" / "TikTok LIVE Studio.exe"
            exe_new.write_bytes(b"MZ")
            (studio / "launcher_config.json").write_text(
                json.dumps({"cur_path": "1.41.2"}), encoding="utf-8"
            )
            cfg = root / "profiles_config.json"
            cfg.write_text(
                json.dumps({
                    "exe_path": str(studio / "1.40.2" / "TikTok LIVE Studio.exe"),
                    "install_dir": str(studio),
                    "profiles": [{"id": 1, "name": "P1", "proxy": "", "port": 9334}],
                }),
                encoding="utf-8",
            )
            mgr = CloneManager(config_file=cfg, profiles_dir=root / "profiles")
            resolved = mgr.refresh_studio_exe()
            self.assertEqual(resolved, exe_new)
            self.assertEqual(Path(mgr.exe_path), exe_new)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_clone_manager.py -v`  
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `core/clone_manager.py`**

Implement `StudioProfile`, `CloneManager`, single-pass process query via `powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name LIKE 'TikTok LIVE Studio%'\" | Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"` (with `CREATE_NO_WINDOW`, timeout 4s, zero `psutil`!), `_prepare_launch_exe` returning `(Path | None, needs_admin: bool)` so lack of write permission to `Program Files` never silently falls back to conflicting single-instance exe, and `launch_profiles_staggered`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m unittest tests/test_clone_manager.py -v`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add core/clone_manager.py tests/test_clone_manager.py
git commit -m "feat(clone): add stdlib CloneManager with auto-version resolve and staggered launch"
```

---

### Task 6: Cross-Profile Anti-Duplicate Content & Shared Multi-Profile Marquee Server

**Files:**
- Modify: `core/video_library.py`
- Modify: `core/title_rotation.py`
- Modify: `core/marquee_overlay.py`
- Test: `tests/test_multi_profile_content.py`

**Interfaces:**
- Produces:
  - `pick_next_video(..., profile_key: str = "p_0", shared_claims_path: Path | None = None)`
  - `pick_next_title(..., profile_key: str = "p_0", shared_claims_path: Path | None = None)`
  - `MarqueeOverlayServer`: add `.register_profile(profile_key: str, ipc_dir: Path, config_getter)` and routes `GET /marquee/<profile_key>` & `GET /api/items/<profile_key>` (keeping `/` and `/api/items` mapped to `"p_0"`).

- [ ] **Step 1: Write failing tests in `tests/test_multi_profile_content.py`**

```python
import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from core.marquee_overlay import MarqueeOverlayServer
from core.title_rotation import pick_next_title
from core.video_library import pick_next_video


class TestMultiProfileContent(unittest.TestCase):
    def test_video_cross_profile_claims_avoid_duplicates(self):
        with tempfile.TemporaryDirectory() as td:
            vdir = Path(td) / "videos"
            vdir.mkdir()
            for name in ("a.mp4", "b.mp4", "c.mp4"):
                (vdir / name).write_bytes(b"0")
            claims = Path(td) / "video_claims.json"
            picked = set()
            for idx in range(3):
                res = pick_next_video(
                    vdir,
                    Path(td) / f"state_{idx}.json",
                    profile_key=f"p_{idx}",
                    shared_claims_path=claims,
                )
                picked.add(res["video_path"])
            self.assertEqual(len(picked), 3)

    def test_title_cross_profile_claims_avoid_duplicates(self):
        with tempfile.TemporaryDirectory() as td:
            titles = ["T1", "T2", "T3"]
            claims = Path(td) / "title_claims.json"
            picked = set()
            for idx in range(3):
                res = pick_next_title(
                    titles,
                    Path(td) / f"tstate_{idx}.json",
                    profile_key=f"p_{idx}",
                    shared_claims_path=claims,
                )
                picked.add(res["title"])
            self.assertEqual(len(picked), 3)

    def test_shared_marquee_server_isolates_profiles(self):
        with tempfile.TemporaryDirectory() as td:
            p0 = Path(td) / "p0"
            p1 = Path(td) / "p1"
            p0.mkdir()
            p1.mkdir()
            (p0 / "state.json").write_text(
                json.dumps({"recent_comments": [{"user": "alice", "text": "awesome live!"}]}),
                encoding="utf-8",
            )
            (p1 / "state.json").write_text(
                json.dumps({"recent_comments": [{"user": "bob", "text": "great stream!"}]}),
                encoding="utf-8",
            )
            srv = MarqueeOverlayServer(ipc_dir=p0, config_getter=lambda: {}, port=0)
            srv.register_profile("p_1", p1, lambda: {})
            srv.start()
            try:
                port = srv.port
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/items/p_1", timeout=3) as r:
                    data = json.loads(r.read().decode("utf-8"))
                joined = " ".join(str(x) for x in data.get("items", []))
                self.assertIn("bob", joined.lower())
                self.assertNotIn("alice", joined.lower())
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_multi_profile_content.py -v`  
Expected: FAIL (`TypeError: unexpected keyword argument 'profile_key'` / missing `register_profile`).

- [ ] **Step 3: Implement cross-profile claims and multi-profile Marquee routing**

Update `core/video_library.py`, `core/title_rotation.py`, and `core/marquee_overlay.py` while keeping all existing default parameter values and routes unchanged.

- [ ] **Step 4: Run new + existing content tests**

Run: `python -m unittest tests/test_multi_profile_content.py tests/test_video_library.py tests/test_title_rotation.py tests/test_marquee_overlay.py -v`  
Expected: ALL PASS.

- [ ] **Step 5: Commit**

```bash
git add core/video_library.py core/title_rotation.py core/marquee_overlay.py tests/test_multi_profile_content.py
git commit -m "feat(content): add cross-profile anti-duplicate claims and shared multi-profile marquee server"
```

---

### Task 7: Upgrade `core/manager_core.py` & `core/monitor_service.py` for Multi-Profile

**Files:**
- Modify: `core/manager_core.py`
- Modify: `core/monitor_service.py`
- Test: `tests/test_multi_monitor.py`

**Interfaces:**
- Produces in `core/manager_core.py`:
  - `get_hook_version(js_path: Path) -> str`
  - `is_hook_up_to_date(preload_path: Path, hook_js_path: Path) -> bool`
  - `clear_event_log(ipc_dir: Path) -> bool`
  - `set_studio_disable_hotkeys(user_data_dir: Path, disabled: bool = True) -> bool`
  - Add `"hide_floating_overlay": True` to `default_config()`
- Produces in `core/monitor_service.py`:
  - `LogWatcher(..., profile_label: str = "")` handling `captcha_window_alert.json` & `restriction_alert`
  - `class MultiProfileMonitor(hook_js_path: Path | None = None)` with `.get_watcher(key, label, ipc_dir, logs_dir)` and `.check_auto_rehook(enabled, preload_files)`

- [ ] **Step 1: Write failing tests in `tests/test_multi_monitor.py`**

```python
import json
import tempfile
import unittest
from pathlib import Path

from core.manager_core import clear_event_log, get_hook_version, set_studio_disable_hotkeys
from core.monitor_service import MultiProfileMonitor


class TestMultiMonitor(unittest.TestCase):
    def test_hook_version_and_disable_hotkeys(self):
        with tempfile.TemporaryDirectory() as td:
            js = Path(td) / "hook.js"
            js.write_text('const HOOK_VERSION = "3.0.0";\n', encoding="utf-8")
            self.assertEqual(get_hook_version(js), "3.0.0")

            ud = Path(td) / "user_data"
            (ud / "TTStore").mkdir(parents=True)
            (ud / "TTStore" / "services.json").write_text("{}", encoding="utf-8")
            self.assertTrue(set_studio_disable_hotkeys(ud, True))
            saved = json.loads((ud / "TTStore" / "services.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["StreamSetting"]["state"]["disableHotkeys"])

            ipc = ud / "auto_restart"
            ipc.mkdir(parents=True)
            (ipc / "events.jsonl").write_text('{"a":1}\n', encoding="utf-8")
            self.assertTrue(clear_event_log(ipc))
            self.assertEqual((ipc / "events.jsonl").read_text(encoding="utf-8"), "")

    def test_multi_profile_monitor_detects_captcha_window_alert(self):
        with tempfile.TemporaryDirectory() as td:
            ipc = Path(td) / "ipc"
            logs = Path(td) / "logs"
            ipc.mkdir()
            logs.mkdir()
            (ipc / "captcha_window_alert.json").write_text(
                json.dumps({"active": True, "severity": "CAPTCHA", "reason": "captcha_window:verify", "detected_at": 12345}),
                encoding="utf-8",
            )
            mon = MultiProfileMonitor()
            w = mon.get_watcher("p_1", "#1 Shop 1", ipc, logs)
            w.poll_once({"enabled": True, "telegram_bot_token": "", "telegram_chat_id": ""})
            cmd = json.loads((ipc / "commands.json").read_text(encoding="utf-8"))
            self.assertEqual(cmd["cmd"], "PAUSE_CAPTCHA")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_multi_monitor.py -v`  
Expected: FAIL (`ImportError`).

- [ ] **Step 3: Implement upgrades in `core/manager_core.py` and `core/monitor_service.py`**

- [ ] **Step 4: Run new + existing core/monitor tests**

Run: `python -m unittest tests/test_multi_monitor.py tests/test_manager_core.py tests/test_monitor_service.py -v`  
Expected: ALL PASS.

- [ ] **Step 5: Commit**

```bash
git add core/manager_core.py core/monitor_service.py tests/test_multi_monitor.py
git commit -m "feat(monitor): add MultiProfileMonitor, CAPTCHA window alert, and hotkey persistence"
```

---

### Task 8: Merge `hook/auto_restart_hook.js` to v3.0.0

**Files:**
- Modify: `hook/auto_restart_hook.js`
- Modify: `tests/test_hook_logic.py`

**Interfaces:**
- Produces in `hook/auto_restart_hook.js`:
  - `HOOK_VERSION = "3.0.0"` (exported on `module.exports`)
  - `resolveIpcDirFromEnvAndArgv(env, argv, pathMod)` (exported on `module.exports`)
  - Preload: floating overlay auto-close, CAPTCHA popup window -> `captcha_window_alert.json`
  - Main world: `scanDomForCaptcha()`, `readChannelInfo()`, `readLiveStats()`, `setStudioHotkeysDisabled()`, commands `DISABLE_HOTKEYS` / `ENABLE_HOTKEYS` / `PAUSE_CAPTCHA` / `CLEAR_RESTRICTION_ALERT`, and per-profile Marquee URL `http://127.0.0.1:<port>/marquee/<profile_key>`

- [ ] **Step 1: Add failing test in `tests/test_hook_logic.py` for v3.0 multi-profile hook helpers**

Append a test method `test_v3_multi_profile_ipc_routing_and_hook_version` that runs Node.js against `hook/auto_restart_hook.js` and asserts:
- `core.HOOK_VERSION === "3.0.0"`
- `core.resolveIpcDirFromEnvAndArgv({ TT_AUTO_RESTART_IPC_DIR: "C:\\tmp\\p1\\auto_restart" }, [], path)` returns `"C:\\tmp\\p1\\auto_restart"`
- `core.resolveIpcDirFromEnvAndArgv({}, ["--user-data-dir=C:\\tmp\\p2\\user_data"], path)` ends with `auto_restart` inside `p2\user_data`
- `hook/auto_restart_hook.js` contains `scanDomForCaptcha`, `setStudioHotkeysDisabled`, `captcha_window_alert.json`, `readChannelInfo`, `readLiveStats`, and `/marquee/`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m unittest tests/test_hook_logic.py -v`  
Expected: FAIL on `test_v3_multi_profile_ipc_routing_and_hook_version`.

- [ ] **Step 3: Merge multi-profile features into `hook/auto_restart_hook.js`**

Integrate `HOOK_VERSION = "3.0.0"`, `resolveIpcDirFromEnvAndArgv`, floating overlay auto-close, CAPTCHA popup window detector, `scanDomForCaptcha`, `readChannelInfo`, `readLiveStats`, `setStudioHotkeysDisabled`, and per-profile Marquee URL while preserving 100% of existing video rotation, title rotation, auto-chat, gifts/auto-post, DOM grace period, and scheduled restart logic.

- [ ] **Step 4: Run all hook tests**

Run: `python -m unittest tests/test_hook_logic.py -v`  
Expected: ALL PASS (including all existing 15 tests + new v3 test).

- [ ] **Step 5: Commit**

```bash
git add hook/auto_restart_hook.js tests/test_hook_logic.py
git commit -m "feat(hook): unify auto_restart_hook.js v3.0.0 with multi-profile IPC, CAPTCHA scan, and hotkeys"
```

---

### Task 9: Unified Multi-Profile Dark `ttk` Dashboard (`tiktok_auto_restart.py`) & Final Verification

**Files:**
- Modify: `tiktok_auto_restart.py`
- Modify: `version.json` (`3.0.0`)
- Modify: existing GUI assertion tests if needed (preserving all feature checks)

**Interfaces:**
- Consumes: all `core/*` modules from Tasks 1–7
- Produces:
  - Dark `ttk` 2-column Multi-Profile Dashboard (`Studio Gốc` + `Profile #1..#N`)
  - Modal `ProfileDialog` (tạo/sửa tên, proxy HTTP/SOCKS5 + nút `Test Proxy`, ghi chú)
  - Modal `TimerDialog` (hẹn giờ tắt `90p` / `1h30` / `22:30`)
  - Top toolbar: Studio dir, Hook badge (`v3.0.0`), `Cài/Cập nhật Hook`, `Gỡ Hook`, `Tắt Hotkey tất cả`, `Xếp lưới`, `Mở tất cả`, `Đóng tất cả`, `Chạy Admin`, `Kiểm tra Update`
  - Right 3-tab `ttk.Notebook` for selected profile (+ `Lưu Profile này` & `Áp dụng tất cả`):
    1. **Auto-Restart & Bảo vệ** (Cooldown, Jitter, Cầu chì, Lọc, Lịch restart định kỳ, Auto-Rehook, Ẩn bảng nổi/Toast, Telegram toàn cục)
    2. **Nội dung & Tương tác** (Kho Video + chống trùng xuyên profile, Xoay Tiêu đề, Auto-Chat/Seeding, Tắt Quà/Auto-Post, Marquee Overlay `/marquee/<id>`)
    3. **Nhật ký sự kiện** (`events.jsonl` theo profile)

- [ ] **Step 1: Implement Unified Multi-Profile Dark `ttk` Dashboard in `tiktok_auto_restart.py` and bump `version.json` to `3.0.0`**

- [ ] **Step 2: Run full unit test suite**

Run: `python -m unittest discover -s tests -v`  
Expected: ALL tests PASS (0 failures, 0 errors).

- [ ] **Step 3: Run portable ZIP packager and live GUI smoke test**

Run:
1. `python -m core.updater package` -> Verify `dist\TikTok_LIVE_AutoRestart_v3.0.0.zip` builds cleanly and contains all new `core/*.py` modules + `hook/auto_restart_hook.js`.
2. Launch `python tiktok_auto_restart.py` for 5 seconds -> Verify window renders with 0 stderr/stdout errors, detects `1.41.2`, and exits cleanly.

- [ ] **Step 4: Commit**

```bash
git add tiktok_auto_restart.py version.json tests/
git commit -m "feat(ui): launch TikTok LIVE Manager v3.0 unified multi-profile dark dashboard"
```
