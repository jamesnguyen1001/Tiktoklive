# Thiết Kế Hệ Thống: TikTok LIVE Manager v3.0 — Unified Multi-Profile & Auto-Restart

**Ngày:** 2026-12-07  
**Phạm vi:** Hợp nhất các tính năng quản lý đa luồng (Multi-Profile, Proxy HTTP/SOCKS5, Tiện ích cửa sổ, Hẹn giờ tắt, Quét CAPTCHA nâng cao, Tắt Hotkey, Đọc chỉ số kênh) vào repo mã nguồn `C:\Users\pc\Desktop\tiktok_live`, giữ nguyên chuẩn **100% Python 3 Standard Library + Tkinter (`ttk` Dark Theme)** để bảo toàn khả năng chạy 0-dependency, đóng gói ZIP siêu nhẹ và Auto-Update qua GitHub.

---

## 1. Mục Tiêu & Nguyên Tắc Kiến Trúc

1. **Zero Third-Party Dependencies:** Toàn bộ module Python chỉ dùng thư viện chuẩn (`tkinter`, `ttk`, `socket`, `urllib.request`, `ctypes`, `winreg`, `subprocess`, `threading`, `json`, `http.server`, `pathlib`, `re`). Không yêu cầu `pip install` (`psutil`, `requests`, `customtkinter` không cần thiết).
2. **Tối Ưu Chạy 8–12 Luồng Bền Bỉ 24/7:**
   - **Single-pass process polling** (1 luồng nền quét tiến trình 1 lần mỗi 2 giây cho toàn bộ profile).
   - **Shared HTTP Marquee Server** (1 server duy nhất cho tất cả profile thay vì N server).
   - **Cross-Profile Anti-Duplicate** (tránh 2 profile bốc trùng Video hoặc Tiêu đề khi dùng chung kho nội dung).
   - **Auto-Resolve phiên bản TikTok LIVE Studio** trước mỗi lần khởi chạy (sửa triệt để lỗi kẹt đường dẫn sau khi TikTok tự update phiên bản mới như `1.40.2` → `1.41.2`).
3. **Tương Thích Ngược 100%:**
   - Studio Gốc (`p_id = 0`, dữ liệu tại `%APPDATA%\TikTok LIVE Studio\auto_restart\`) tiếp tục hoạt động y nguyên với cấu hình hiện có.
   - Bộ kiểm thử cũ trong `tests/` tiếp tục pass, đồng thời bổ sung test mới cho từng module đa luồng.

---

## 2. Cấu Trúc Thư Mục & Trách Nhiệm Từng Module

```text
tiktok_live/
├── tiktok_auto_restart.py          # Entry point + Dashboard 2 cột (Dark ttk) + --elevated-action
├── core/
│   ├── paths.py                    # [MỚI] AppData multi-profile, long-path remove, auto-discover version
│   ├── clone_manager.py            # [MỚI] StudioProfile, Clone EXE, launch/stop/wipe, staggered launch
│   ├── proxy_helper.py             # [MỚI] Parse HTTP/SOCKS5, LocalAuthProxyForwarder (stdlib socket), probe
│   ├── window_manager.py           # [MỚI] Win32 tile_studio_windows, hide_floating_overlays, Windows Toast
│   ├── shutdown_timer.py           # [MỚI] Per-profile scheduled shutdown timer (90p / 1h30 / 22:30)
│   ├── channel_info.py             # [MỚI] Fetch & cache TTL 90s public TikTok stats (stdlib urllib)
│   ├── manager_core.py             # [NÂNG CẤP] Thêm set_studio_disable_hotkeys, get_hook_version, is_hook_up_to_date
│   ├── monitor_service.py          # [NÂNG CẤP] MultiProfileMonitor + captcha_window_alert.json + Telegram toàn cục
│   ├── video_library.py            # [NÂNG CẤP] Hỗ trợ cross-profile lock (active_claims) chống trùng video
│   ├── title_rotation.py           # [NÂNG CẤP] Hỗ trợ cross-profile lock (active_claims) chống trùng tiêu đề
│   ├── chat_config.py              # [GIỮ NGUYÊN] Cấu hình Auto-Chat / Seeding theo từng profile
│   ├── marquee_overlay.py          # [NÂNG CẤP] 1 server đa luồng: /marquee/<profile_id>, /api/items/<profile_id>
│   └── updater.py                  # [GIỮ NGUYÊN] Đã tự whitelist mọi core/*.py & hook/*.js
└── hook/
    └── auto_restart_hook.js        # [HỢP NHẤT v3.0.0] Full Multi-Profile + Content Rotation + CAPTCHA + Hotkey
```

---

## 3. Thiết Kế Chi Tiết Từng Thành Phần

### 3.1. `core/paths.py` — Dữ Liệu & Tự Động Nhận Phiên Bản Studio Mới Nhất
- **Thư mục dữ liệu:**
  - AppData gốc của manager: `%APPDATA%\TikTokLiveMultiManager\`
  - File cấu hình danh sách profile: `%APPDATA%\TikTokLiveMultiManager\profiles_config.json`
  - Thư mục mỗi profile: `%APPDATA%\TikTokLiveMultiManager\profiles\TikTok_Profile_<id>\`
    - `user_data\` (truyền vào `--user-data-dir`)
    - `user_data\auto_restart\` (IPC 4 file: `config.json`, `state.json`, `commands.json`, `events.jsonl` + `captcha_window_alert.json`)
    - `user_data\logs\` (chứa `LS-renderer*.log`)
- **Tự động xử lý TikTok Update:**
  - Hàm `resolve_current_studio_exe(install_dir)` luôn đọc lại `launcher_config.json` (`cur_path`) để lấy đường dẫn `TikTok LIVE Studio.exe` thực tế đang tồn tại.
  - Nếu `profiles_config.json` đang giữ đường dẫn cũ đã bị xóa (vd `1.40.2`), `CloneManager` tự động cập nhật sang đường dẫn mới (`1.41.2`) và lưu lại.
- **Xóa dữ liệu an toàn trên Windows:** Hàm `force_remove(path)` dùng tiền tố `\\?\` (long path) và gỡ thuộc tính read-only trước khi xóa.

### 3.2. `core/clone_manager.py` — Quản Lý Đa Profile (Zero-Dependency)
- **Dataclass `StudioProfile`:**
  - `id: int`, `name: str`, `proxy: str`, `port: int` (mặc định từ `9334` tăng dần), `auto_restart_enabled: bool`, `notes: str`.
- **Clone Executable:**
  - Tạo bản sao `TikTok LIVE Studio TikTok_Profile_<id>.exe` ngay cạnh `TikTok LIVE Studio.exe` (trong thư mục phiên bản hiện tại).
  - Nếu gặp `PermissionError` (do nằm trong `C:\Program Files\` và tool chưa chạy quyền Admin), trả về mã `needs_admin=True` rõ ràng để giao diện nhắc nâng quyền Admin (`runas`) thay vì âm thầm chạy file gốc gây xung đột single-instance.
- **Quét tiến trình Single-Pass (không cần `psutil`):**
  - Dùng `subprocess` gọi PowerShell/CIM hoặc `ctypes` Windows API (`CreateToolhelp32Snapshot` + `NtQueryInformationProcess` / `wmic` fallback) theo cơ chế **1 lệnh duy nhất mỗi chu kỳ 2 giây** để lấy danh sách `(pid, name, cmdline)` của các tiến trình `TikTok LIVE Studio*`, phân loại thành `(original_running: bool, running_profile_ids: set[int])`.
- **Khởi chạy Profile (`launch_profile`):**
  - Tự gọi `resolve_current_studio_exe()` trước khi mở.
  - Truyền tham số Electron:
    - `--user-data-dir=<profile.user_data_dir>`
    - `--remote-debugging-port=<free_port>`
    - `--tt-profile-name=<profile.name>`
    - `--proxy-server=<local_fwd_or_direct>` (qua `proxy_helper`)
  - Truyền biến môi trường:
    - `TT_AUTO_RESTART_IPC_DIR=<profile.ipc_dir>`
    - `TT_AUTO_RESTART_PROFILE_NAME=<profile.name>`
    - `TT_AUTO_RESTART_PROFILE_ID=<profile.id>`
- **Staggered Batch Launch (`launch_profiles_staggered`):**
  - Hỗ trợ mở nhiều profile cùng lúc với độ trễ giãn cách 3–5 giây giữa mỗi lần mở để tránh nghẽn CPU/ổ đĩa.
- **Đóng tiến trình (`stop_profile`, `stop_all`, `stop_original_studio`):**
  - Dùng `taskkill /F /T /PID ...` (fallback `ShellExecuteW(..., "runas", "taskkill", ...)` nếu tiến trình Studio chạy quyền Admin) và tự động dừng `LocalAuthProxyForwarder` tương ứng.

### 3.3. `core/proxy_helper.py` — HTTP & SOCKS5 Local Forwarder (100% Stdlib)
- Hỗ trợ mọi định dạng phổ biến: `ip:port`, `ip:port:user:pass`, `user:pass@ip:port`, kèm tiền tố `http://` hoặc `socks5://`.
- `LocalAuthProxyForwarder` (thuần `socket` + `threading`): mở cổng cục bộ `127.0.0.1:<ephemeral_port>` để bridge Electron sang upstream HTTP (chèn `Proxy-Authorization: Basic`) hoặc upstream SOCKS5 (RFC 1928 / RFC 1929).
- `check_proxy_connection(raw_proxy, timeout=8.0)`: dùng `urllib.request` đi qua `LocalAuthProxyForwarder` gọi `http://ip-api.com/json/?fields=status,message,countryCode,query,isp` (fallback `https://api.ipify.org?format=json`) — tự thử lại dạng SOCKS5 nếu người dùng không ghi scheme.

### 3.4. `core/video_library.py` & `core/title_rotation.py` — Chống Trùng Xuyên Profile
- Mở rộng hàm `pick_next_video(..., profile_key="p_0", shared_claims_path=None)` và `pick_next_title(..., profile_key="p_0", shared_claims_path=None)`:
  - Duy trì 1 file claims nguyên tử (`active_claims.json`) lưu map `{profile_key: current_item}`.
  - Khi một profile cần bốc video/tiêu đề mới, bộ chọn ưu tiên loại trừ các item đang nằm trong `active_claims` của các profile khác (chỉ chấp nhận trùng nếu tổng số video/tiêu đề trong kho nhỏ hơn số profile đang chạy).
  - Giữ nguyên chữ ký mặc định để toàn bộ unit test cũ trong `tests/test_video_library.py` và `tests/test_title_rotation.py` tiếp tục pass 100%.

### 3.5. `core/marquee_overlay.py` — 1 HTTP Server Dùng Chung Đa Luồng
- Giữ nguyên tương thích ngược cho đường dẫn cũ `/` và `/api/items` (trỏ vào profile mặc định `p_0`).
- Bổ sung định tuyến theo profile:
  - `GET /marquee/<profile_id>` → trả trang HTML5 chữ chạy cho đúng profile đó.
  - `GET /api/items/<profile_id>` → đọc `state.json` (mục `recent_comments`) từ `ipc_dir` của đúng profile đó và lọc bình luận tích cực.
- Chỉ chạy **1 thread HTTPServer duy nhất** trên `127.0.0.1:18765`, tiêu tốn < 5 MB RAM cho cả 10 profile.

### 3.6. `core/monitor_service.py` — `MultiProfileMonitor`
- Giữ nguyên class `LogWatcher` (để tương thích ngược test cũ) và bổ sung:
  - Hỗ trợ `profile_label` trong tin nhắn Telegram (`[PC-LIVE | #1 Shop 1 | @kenh_a]`).
  - Đọc `captcha_window_alert.json` do hook ghi khi phát hiện cửa sổ CAPTCHA riêng → gửi lệnh `PAUSE_CAPTCHA` và báo Telegram ngay lập tức.
  - Đọc `restriction_alert` trong `state.json` (CAPTCHA / FATAL / 7D_SUSPEND) để cảnh báo không bỏ sót.
- Class `MultiProfileMonitor` quản lý map `{profile_key: LogWatcher}` cho Studio Gốc + tất cả Profile, đồng bộ Telegram fallback toàn cục và tự chạy `check_auto_rehook()` định kỳ.

### 3.7. `hook/auto_restart_hook.js` (v3.0.0 Hợp Nhất)
- Thêm `const HOOK_VERSION = "3.0.0";` và export ra `module.exports`.
- **Định tuyến IPC theo Profile (`resolveIpcDirFromEnvAndArgv`):**
  1. Ưu tiên `process.env.TT_AUTO_RESTART_IPC_DIR`.
  2. Fallback đọc tham số `--user-data-dir=...` trong `process.argv` + `\auto_restart`.
  3. Cuối cùng mới dùng `%APPDATA%\TikTok LIVE Studio\auto_restart`.
- **Cửa sổ phụ trong Preload:**
  - Nếu URL là floating overlay (`livechatfloat`, `livedatafloat`, `interactive-notice`, `custom-notification`) và `hide_floating_overlay !== false` → tự đóng cửa sổ.
  - Nếu URL là cửa sổ CAPTCHA riêng (`captcha|bdturing|secsdk|verify`) → ghi `captcha_window_alert.json` vào đúng `ipcDir` của profile đó.
- **Main World hợp nhất đủ 2 bộ năng lực:**
  - Phát hiện vi phạm 3 lớp + `scanDomForCaptcha()` (quét iframe/webview/DOM CAPTCHA).
  - Đọc `readChannelInfo()` (React Fiber + Passport fallback) và `readLiveStats()` (thời lượng, viewer, follower phiên, likes).
  - Xử lý lệnh IPC mới: `DISABLE_HOTKEYS`, `ENABLE_HOTKEYS`, `PAUSE_CAPTCHA`, `CLEAR_RESTRICTION_ALERT`, bên cạnh các lệnh cũ (`TEST_RESTART`, `TRIGGER_RESTART`, `CANCEL_COOLDOWN`, `RESET_BREAKER`, `SWITCH_VIDEO_NOW`, `SEND_CHAT_NOW`, `APPLY_MARQUEE_NOW`, `ROTATE_TITLE_NOW`).
  - Browser Source Marquee tự dùng URL theo đúng profile: `http://127.0.0.1:<port>/marquee/<profile_id>`.

### 3.8. Giao Diện `tiktok_auto_restart.py` (Dark Theme `ttk`, 2 Cột)
- **Tông màu:** Slate-Dark (`#0f1117` nền, `#1b1f2a` card, `#2563eb` nhấn chính, `#22c55e` xanh đang chạy, `#dc2626` đỏ cảnh báo CAPTCHA/Khóa).
- **Thanh Header:** Đường dẫn Studio (nút `Chọn...`) • Badge phiên bản Hook (`v3.0.0`) • `Cài/Cập nhật Hook` • `Gỡ Hook` • `Tắt Hotkey tất cả` • `Xếp lưới` • `Mở tất cả (giãn cách)` • `Đóng tất cả` • `Chạy Admin` • `Kiểm tra Update`.
- **Cột trái (PanedWindow có thể kéo giãn):**
  - Nút `＋ Thêm Profile`.
  - Danh sách cuộn gồm Card **Studio Gốc** + **Profile #1..#N**: trạng thái chạy, tên kênh `@id`, chỉ số LIVE (`⏱ • 👥 • ➕ FL • ❤`), dải cảnh báo đỏ nổi bật khi có CAPTCHA/Khóa LIVE (kèm nút `Xóa cảnh báo`), nhãn hẹn giờ tắt, hàng nút `Mở` / `Tắt` / `Reset LIVE` / `Mở kênh` / `Hẹn giờ` / `Sửa` / `Xóa Data` / `Xóa Profile`.
- **Cột phải (`ttk.Notebook` 3 Tab cho Profile đang chọn + nút `Lưu Profile này` & `Áp dụng tất cả`):**
  - **Tab 1 — Auto-Restart & Bảo vệ:** Công tắc bật/tắt, Cooldown, Jitter, Cầu chì, Chế độ lọc, Lịch hẹn restart định kỳ, Auto-Rehook, Ẩn bảng nổi & tắt Toast Windows, cấu hình Telegram toàn cục + nút `Test Telegram`.
  - **Tab 2 — Nội dung & Tương tác:** Thư mục Video xoay vòng (có công tắc chống trùng xuyên profile), Danh sách Tiêu đề xoay vòng, Auto Chat/Seeding (lời chào, câu mồi, khoảng cách phút), Tắt Quà tặng & Bật Auto-Post, công tắc Marquee Overlay (URL `/marquee/<id>` + nút chèn ngay).
  - **Tab 3 — Nhật ký sự kiện:** Hiển thị `events.jsonl` của profile đang chọn, nút `Làm mới` và `Xóa nhật ký`.

---

## 4. Xử Lý Lỗi & An Toàn Vận Hành

| Tình huống lỗi | Cách hệ thống xử lý |
| :--- | :--- |
| TikTok LIVE Studio tự cập nhật phiên bản mới | `resolve_current_studio_exe()` tự dò `cur_path` mới trước mỗi lần mở profile; `Auto-Rehook` tự gắn lại Hook (hoặc báo cần UAC nếu nằm trong `Program Files`). |
| Mở profile khi chưa có quyền Admin (không clone được `.exe` vào `Program Files`) | Không âm thầm fallback sang file gốc gây lỗi single-instance; hiện thông báo rõ ràng kèm nút 1-click khởi chạy lại bằng quyền Admin (`runas`). |
| Proxy chết hoặc sai định dạng | Nút `Test Proxy` kiểm tra trước khi lưu; nếu proxy forwarder lỗi kết nối sẽ trả `502 Bad Gateway` gọn gàng, không treo UI. |
| Gặp CAPTCHA / Khóa quyền LIVE | Dừng ngay Auto-Restart (`PAUSED_FATAL`), giữ nguyên cửa sổ Studio, tô viền đỏ card profile tương ứng và gửi cảnh báo Telegram kèm tên máy + tên profile + `@kênh`. |
| Ghi/đọc đồng thời giữa Python và Electron | Tất cả file JSON dùng atomic write (`.tmp` + `os.replace` có retry); `events.jsonl` tự cắt giữ tối đa 400 dòng. |

---

## 5. Chiến Lược Kiểm Thử (TDD & Verification)

1. **Giữ nguyên & chạy toàn bộ test hiện có:** `tests/test_chat_config.py`, `test_manager_core.py`, `test_marquee_overlay.py`, `test_monitor_service.py`, `test_title_rotation.py`, `test_updater.py`, `test_video_library.py`, `test_hook_logic.py`.
2. **Viết mới bộ unit test cho các module đa luồng:**
   - `tests/test_paths.py`: test auto-resolve phiên bản mới (`1.40.2` → `1.41.2`), long-path, force_remove.
   - `tests/test_proxy_helper.py`: test parse mọi định dạng HTTP/SOCKS5, test `LocalAuthProxyForwarder` loopback với mock TCP server.
   - `tests/test_shutdown_timer.py`: test parse `90p`, `1h30`, `22:30` và `pop_due`/`pop_warn`.
   - `tests/test_clone_manager.py`: test CRUD profile, phân bổ port không trùng, phát hiện đường dẫn exe cũ và tự cập nhật.
   - `tests/test_multi_profile_content.py`: test cross-profile anti-duplicate cho `video_library` & `title_rotation`, và test multi-profile routing `/marquee/<id>` & `/api/items/<id>` trên 1 `MarqueeOverlayServer`.
   - Mở rộng `tests/test_hook_logic.py` (Node.js): test `resolveIpcDirFromEnvAndArgv`, `HOOK_VERSION`, phân loại CAPTCHA/7D/FATAL và các hàm xoay video/tiêu đề/chat sau khi hợp nhất.
3. **Smoke test thực tế trên máy Windows 11:** Khởi chạy `tiktok_auto_restart.py`, kiểm tra giao diện Dark `ttk`, tự nhận TikTok LIVE Studio `1.41.2`, tạo thử Profile, test `Dong_Goi_Gui_Ban.bat` tạo ZIP sạch.
