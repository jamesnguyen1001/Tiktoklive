# Thiết kế Công cụ Tự động Tắt & Phát lại TikTok LIVE Studio khi bị Hạn chế (Auto-Restart Tool v2 - Production Ready)

## 1. Mục tiêu & Lý do (Intent & Why)
Người dùng phát sóng trên **TikTok LIVE Studio** (nhiều luồng, trên cả máy thật và máy ảo VM) với nội dung có dính một số yếu tố video không nguyên gốc nên thỉnh thoảng bị hệ thống TikTok gửi thông báo **hạn chế hiển thị / cảnh báo vi phạm nội dung không nguyên gốc**.
- **Mục tiêu:** Ngay khi xuất hiện thông báo hạn chế LIVE, tool tự động **Tắt LIVE ngay lập tức**, chờ một khoảng thời gian nghỉ (mặc định **30 giây**, hỗ trợ random jitter ví dụ **30–40 giây**), sau đó tự động **Phát LIVE lại** với cấu hình sẵn có.
- **Yêu cầu cốt lõi:**
  - Chạy ngầm 100%, **không cần nhận diện hình ảnh trên màn hình**, **không chiếm chuột/bàn phím**.
  - **Thu nhỏ (Minimize) hoặc ẩn cửa sổ TikTok LIVE Studio để làm việc khác** vẫn nhận diện và tắt/bật lại bình thường.
  - **Chạy tốt trên mọi máy tính & máy ảo (Multi-PC / Multi-VM):** Tự động tìm đường dẫn cài đặt TikTok LIVE Studio và thư mục dữ liệu ứng dụng bất kể máy cài ở ổ đĩa nào hay tên User Windows là gì (`C:\Users\<Username>\...`), tự xử lý quyền Administrator (UAC), và tự động thích ứng khi TikTok LIVE Studio cập nhật phiên bản mới (`1.40.2` -> `1.41.x`).

## 2. Goals, Non-Goals & Anti-Goals
- **Goals (Cần đạt được):**
  - Bắt chính xác 100% sự kiện hạn chế hiển thị / cảnh báo vi phạm (`WebcastPerceptionMessage` / `IMMsg.Perception` / popup cảnh báo hạn chế) ngay bên trong tiến trình Renderer của TikTok LIVE Studio, phân loại rõ 3 nhóm: **(1) Bỏ qua**, **(2) Tắt & Phát lại**, **(3) Dừng khẩn cấp & Báo động (Captcha / Khóa LIVE)**.
  - Thực thi chuỗi hành động **Tắt LIVE -> Đếm ngược nghỉ (30s + Jitter) -> Phát LIVE lại** theo mô hình **State Machine** chặt chẽ bằng sự kiện nội bộ (`PubSub.publishSync('MAIN_PROCESS.STOP_STREAM')`, `PubSub.publishSync('MAIN_PROCESS.START_STREAM')`) kết hợp click DOM nội bộ không phụ thuộc CSS hash.
  - Trang bị **Cầu chì ngắt mạch (Circuit Breaker)** chống lặp tắt/bật vô tận gây khóa tài khoản, và hỗ trợ gửi **cảnh báo Telegram Bot / Webhook** (kèm tên máy/VM) khi gặp sự cố.
  - Giao diện điều khiển Tiếng Việt trực quan (Desktop GUI + Góc trạng thái mini hiển thị ngay trong cửa sổ chính `WIN_MAIN` của TikTok LIVE Studio).
- **Non-Goals (Không nằm trong phạm vi):**
  - Không can thiệp vào luồng encode video/audio hay sửa đổi nội dung video nguồn.
  - Không vượt (bypass) Captcha nếu tài khoản bị TikTok khóa bắt giải Captcha.
- **Anti-Goals (Điều tuyệt đối tránh):**
  - Không dùng `pyautogui` / chuột thật hay chụp ảnh màn hình.
  - Không fix cứng (hardcode) đường dẫn `C:\Users\<Username>\...`, phiên bản `1.40.2`, hay CSS class có đuôi hash Webpack (như `.living-RfcdOE`).
  - Không dùng chung 1 file JSON cho cả đọc/ghi cấu hình và cập nhật trạng thái đếm ngược để tránh xung đột file (race condition).
  - Không đóng gói kiểu `--onefile` dễ bị Windows Defender trên VM nhận nhầm; ưu tiên cấu trúc portable chạy trực tiếp hoặc `--onedir`.

## 3. Các phương án đã cân nhắc (Approaches)
1. **Phương án 1 (Đã chọn — Preload Main-World Injection Hook + Trình quản lý đa máy):**
   - **Cách hoạt động:** Gắn một đoạn bootstrap nhỏ vào `resources/app/electron/preload/servicePreload.js`. Khi preload chạy, nó kiểm tra đúng cửa sổ giao diện chính (`WIN_MAIN`) rồi dùng `electron.webFrame.executeJavaScript` bơm thẳng module tự động hóa vào **Main World** (vượt qua mọi giới hạn `contextIsolation` hoặc `sandbox`), đồng thời giao tiếp với Desktop GUI qua thư mục IPC tách biệt tại `%APPDATA%\TikTok LIVE Studio\auto_restart\`.
   - **Đánh giá:** Chạy ngầm 100% kể cả khi Minimize, không chạy trùng lặp ở các cửa sổ phụ (`serviceWindow`, `pluginWindow`), không phụ thuộc `contextIsolation`, copy sang mọi máy ảo bấm 1 nút là kích hoạt.
2. **Phương án 2 (Khởi chạy qua cổng Chrome DevTools Protocol - CDP 9222):**
   - **Đánh giá:** Bắt buộc phải mở TikTok LIVE Studio qua Launcher riêng kèm cờ `--devtoolsMcp=true`, bất tiện khi chạy nhiều luồng.
3. **Phương án 3 (Nhận diện hình ảnh / OCR màn hình):**
   - **Đánh giá:** Không hoạt động khi Minimize cửa sổ và chiếm chuột máy thật/máy ảo.

## 4. Kiến trúc chi tiết & Các bản vá Kỹ thuật / Vận hành

### 4.1. Tự động Dò tìm Đường dẫn, Xử lý Quyền UAC & Khởi động lại App
1. **Thư mục dữ liệu (`AppData`):**
   - Lấy động qua `os.environ['APPDATA']\TikTok LIVE Studio` (`C:\Users\<Username>\AppData\Roaming\TikTok LIVE Studio`).
2. **Thư mục cài đặt (`Install Dir`) & Đa phiên bản (`Version Dir`):**
   - Dò tự động theo thứ tự: Tiến trình đang chạy -> Windows Registry (`HKLM`/`HKCU` Uninstall `TikTok LIVE Studio`) -> Các ổ đĩa (`%PROGRAMFILES%`, `%LOCALAPPDATA%\Programs`, `C:\`, `D:\`, `E:\`) -> Đọc `launcher_config.json` (`cur_path`) và quét mọi thư mục phiên bản `1.x.x` có chứa `resources\app\electron\preload\servicePreload.js`.
   - Hỗ trợ nút **"Chọn thư mục thủ công..."** trên GUI.
3. **Xử lý quyền Administrator (UAC) & Khởi động lại TikTok LIVE Studio:**
   - Khi bấm **"Kích hoạt Hook"** hoặc khi **Auto-Rehook** phát hiện bản cập nhật mới:
     - Tool kiểm tra quyền ghi (`os.access(..., os.W_OK)`) vào thư mục cài đặt (`C:\Program Files\TikTok LIVE Studio\...`).
     - Nếu thiếu quyền ghi, tool tự động gọi UAC Elevation (` ctypes.windll.shell32.ShellExecuteW(..., "runas", ...)` ) để thực thi tác vụ gắn Hook với quyền Administrator.
     - Tạo bản sao lưu nguyên vẹn `servicePreload.js.bak` trước khi gắn Hook.
     - Vì Electron chỉ nạp `servicePreload.js` lúc khởi tạo cửa sổ: Nếu phát hiện TikTok LIVE Studio đang mở sẵn từ trước khi gắn Hook, GUI sẽ hiển thị thông báo rõ ràng kèm nút **"Khởi động lại TikTok LIVE Studio ngay"** (hoặc tự động khởi động lại nếu người dùng bật tùy chọn).

### 4.2. Phân tách Cửa sổ (`WIN_MAIN` vs `WIN_SERVICE`) & Vượt `contextIsolation`
Trong TikTok LIVE Studio, `servicePreload.js` được Electron nạp cho **mọi** `BrowserWindow` (`main`, `serviceWindow`, `pluginWindow`, `modal`, `popup`...). Để tránh chạy nhân đôi và đảm bảo truy cập được `window.PubSub` cũng như DOM:
1. **Nhận diện đúng cửa sổ trong Preload:**
   - Trong `servicePreload.js`, tham số dòng lệnh `--windowInjectedParams={...}` chứa thông tin cửa sổ, hoặc khi trang tải xong (`DOMContentLoaded`), URL/Title và `window.PubSub` xác định rõ cửa sổ nào là `WIN_MAIN` vs `WIN_SERVICE`.
   - Bootstrap preload chỉ kích hoạt bộ điều khiển UI + PubSub + MutationObserver ở **cửa sổ giao diện chính (`WIN_MAIN`)** (nơi render nút Go LIVE / End LIVE, render `DialogV2`/`ToastV3` của `44044.e8cf77ac.js` và nơi đăng ký `PubSubRender` cho `START_STREAM` / `STOP_STREAM`).
2. **Bơm Script vào Main World (`contextIsolation` & `sandbox` safe):**
   - Trong `servicePreload.js`:
     - Thiết lập cầu nối IPC nội bộ giữa Preload (có quyền Node `fs`, `path` hoặc `ipcRenderer`) và Main World qua `window.postMessage` / `CustomEvent`.
     - Dùng `require('electron').webFrame.executeJavaScript(mainWorldScript)` sau sự kiện `DOMContentLoaded` để chạy trực tiếp trong `window` của trang chính (Main World), kèm vòng lặp chờ (`waitForPubSub`) cho đến khi `window.PubSub` và React root (`#root`) khởi tạo hoàn tất.

### 4.3. Kiến trúc 4 File IPC Tách biệt (Chống Xung đột Đọc/Ghi)
Tất cả giao tiếp giữa Hook bên trong TikTok LIVE Studio và Desktop GUI bên ngoài nằm tại `%APPDATA%\TikTok LIVE Studio\auto_restart\`:
1. **`config.json` (Chỉ GUI ghi — Hook chỉ đọc định kỳ mỗi 2s hoặc khi file đổi `mtime`):**
   - Chứa cài đặt: `enabled` (`true`/`false`), `cooldown_min_sec` (`30`), `cooldown_max_sec` (`35` - hỗ trợ Jitter), `filter_mode` (`"strict_restriction"` hoặc `"all_warnings"`), `max_restarts_per_hour` (`5`), `min_live_duration_sec` (`90`), `telegram_bot_token`, `telegram_chat_id`, `machine_name` (mặc định lấy `os.environ['COMPUTERNAME']`).
   - Ghi bằng cơ chế Atomic Write: ghi vào `config.json.tmp` rồi `os.replace` sang `config.json`.
2. **`state.json` (Chỉ Hook trong `WIN_MAIN` ghi bằng Atomic Write — GUI chỉ đọc):**
   - Chứa trạng thái thời gian thực: `status` (`IDLE`, `LIVE`, `STOPPING`, `WAITING_COOLDOWN`, `STARTING`, `PAUSED_BREAKER`, `PAUSED_FATAL`), `is_live` (`true`/`false`), `countdown_remaining` (số giây còn lại), `restart_count_total`, `restart_timestamps_last_hour`, `last_violation_reason`, `last_updated_ts` (dùng làm **Heartbeat** để GUI biết Hook đang sống).
3. **`commands.json` (GUI ghi lệnh — Hook đọc và xóa ngay sau khi nhận):**
   - Dùng khi người dùng bấm nút trên Desktop GUI hoặc khi Lớp 3 kích hoạt: `{"cmd": "TEST_RESTART" | "CANCEL_COOLDOWN" | "RESET_BREAKER" | "UPDATE_CONFIG_FROM_PILL", "payload": {...}, "ts": ...}`.
4. **`events.jsonl` (Append-only log):**
   - Ghi lịch sử từng sự kiện (mỗi dòng 1 JSON) để hiển thị lên bảng Nhật ký hoạt động mà không bao giờ làm hỏng cấu trúc file.

### 4.4. Bộ lọc 3 Nhóm Vi phạm & 3 Lớp Phát hiện (Tránh Tắt nhầm / Khóa LIVE)
Khi bắt được sự kiện từ **Lớp 1** (Hook `window.PubSub`, `window.collectEvent`, `console.log("【viewer limit】msg perception", e)`) hoặc **Lớp 2** (`MutationObserver` trên DOM):
1. **Nhóm 1 — BỎ QUA (Ignore):**
   - Thông báo khôi phục hiển thị sau khi hết phạt (`dialog.scene === 21`, hoặc text chứa `"đã được khôi phục"`, `"has been restored"`).
   - Các thông báo hệ thống thông thường không phải hạn chế LIVE (`box_ban`, `cohost_ban`, `multiguest_ban`, nhắc nhở nhiệm vụ).
2. **Nhóm 3 — DỪNG KHẨN CẤP & BÁO ĐỘNG (Fatal / Stop & Alert):**
   - Phát hiện `punishReason === "captcha"` hoặc text chứa yêu cầu xác minh Captcha (`"captcha"`).
   - Phát hiện khóa/thu hồi quyền phát LIVE (`PunishTypeId === 1` InterruptRoom, `PunishTypeId === 4` BanWebcast, `PunishTypeId === 76` LiveConsoleBan, hoặc `WebcastAccessRecallMessage` với `scene === "live_studio"`).
   - **Hành động:** Chuyển State Machine sang `PAUSED_FATAL`, **không** tự động phát lại, phát âm thanh/hiện cảnh báo đỏ trên GUI và gửi tin nhắn về **Telegram Bot** ngay lập tức để người dùng vào kiểm tra máy ảo đó.
3. **Nhóm 2 — TẮT LIVE NGAY & PHÁT LẠI SAU 30s (Target Restriction):**
   - Sự kiện `IMMsg.Perception` / `WebcastPerceptionMessage` có `PunishTypeId === 70` (`PUNISHTYPEIDVIEWERLIMIT`) hoặc `PunishTypeId === 3` (`PUNISHTYPEIDNR` - Not Recommended) với `scene !== 21`.
   - Sự kiện `livesdk_violation_popup` / `livesdk_violation_toast` / `livesdk_warning_no_rec_anchor_pop` hoặc DOM Modal/Toast có nội dung khớp bộ từ khóa hạn chế đề xuất / không nguyên gốc:
     - `"hạn chế hiển thị"`, `"không phải nguyên tác"`, `"không nguyên gốc"`, `"nội dung sao chép"`, `"không đủ điều kiện để được đề xuất"`, `"bị hạn chế trong kết quả tìm kiếm"`, `"bị giới hạn trong kết quả tìm kiếm"`, `"chất lượng hình ảnh thấp hoặc hình ảnh tĩnh"`, `"unoriginal"`, `"not eligible for recommendation"`, `"restricted in search results"`.
4. **Vai trò chuẩn của Lớp 3 (Log Watcher trên Desktop GUI):**
   - Theo dõi file `LS-renderer.YYYY-MM-DD.log`.
   - Kiểm tra `last_updated_ts` (Heartbeat) trong `state.json`: nếu TikTok LIVE Studio đang chạy mà không có Heartbeat -> cảnh báo ngay trên GUI rằng *"Hook chưa nạp (Cần khởi động lại TikTok LIVE Studio)"*.
   - Nếu trong log xuất hiện `WebcastPerceptionMessage` mà sau 3 giây State Machine của Hook vẫn ở `LIVE` (chưa chuyển sang `STOPPING`), Lớp 3 sẽ gửi lệnh `TRIGGER_RESTART` qua `commands.json` để kích hoạt dự phòng.

### 4.5. State Machine, Cầu chì Ngắt mạch (Circuit Breaker) & Jitter
1. **State Machine 6 trạng thái (Chống xung đột với thao tác tay & chống kích hoạt kép):**
   - `IDLE` (Chưa phát LIVE) -> `LIVE` (Đang phát sóng) -> `STOPPING` (Tool đang chủ động tắt LIVE) -> `WAITING_COOLDOWN` (Đang đếm ngược 30s) -> `STARTING` (Tool đang chủ động bật lại LIVE) -> `PAUSED_BREAKER` / `PAUSED_FATAL`.
   - **Bảo vệ thao tác tay:** Tool chỉ chuyển từ `LIVE` sang `STOPPING` -> `WAITING_COOLDOWN` khi **chính Tool nhận được tín hiệu Hạn chế (Nhóm 2)** hoặc người dùng bấm nút **"Test Tắt & Phát lại"**. Nếu người dùng tự bấm nút Tắt LIVE bằng tay, trạng thái chuyển thẳng từ `LIVE` về `IDLE` (tuyệt đối không tự bật lại ngoài ý muốn).
   - **Chống kích hoạt kép (Debounce Lock):** Khi đã vào `STOPPING` / `WAITING_COOLDOWN` / `STARTING`, mọi tín hiệu trùng lặp từ Lớp 1, 2, 3 trong cùng đợt đều bị bỏ qua.
2. **Thời gian nghỉ thông minh (Cooldown & Random Jitter):**
   - Mặc định nghỉ **30 giây** (người dùng có thể đặt `Min = 30s`, `Max = 30s` nếu muốn đúng 30s, hoặc bật Jitter `Min = 30s`, `Max = 40s` để mỗi lần nghỉ một số giây ngẫu nhiên trong khoảng 30–40s giúp tự nhiên như người thật).
3. **Cầu chì ngắt mạch (Circuit Breaker):**
   - Nếu số lần tự động restart vượt quá `max_restarts_per_hour` (mặc định **5 lần / 1 giờ**, có thể chỉnh hoặc tắt trên GUI), HOẶC nếu vừa phát lại được dưới `min_live_duration_sec` (mặc định **60 giây**) đã bị hạn chế tiếp **3 lần liên tiếp**:
   - Tool sẽ tắt LIVE, chuyển sang trạng thái `PAUSED_BREAKER` (Tạm dừng bảo vệ tài khoản) và gửi thông báo về **Telegram Bot** + báo đỏ trên màn hình để bảo vệ kênh không bị khóa LIVE.

### 4.6. Thực thi Tắt LIVE & Phát LIVE lại Không phụ thuộc CSS Hash
1. **Kiểm tra trạng thái đang LIVE (Hash-independent):**
   - Không dùng `.living-RfcdOE`. Thay vào đó kết hợp:
     - Selector tiền tố ổn định: `document.querySelector('[class*="living-"]')` hoặc `document.querySelector('[class*="live-btn-duration-"]')`.
     - Kiểm tra sự vắng mặt của nút `[data-testid="main-start-live-button"]`.
2. **Tắt LIVE (`STOPPING`):**
   - Đóng popup cảnh báo (nếu đang mở) qua selector `[class*="Dialog"] button` hoặc gọi `window.PubSub.publishSync('MAIN_PROCESS.STOP_STREAM')`.
   - Dự phòng sau 3 giây nếu vẫn còn LIVE: kích hoạt click nội bộ (`.click()`) vào nút `[class*="living-"]` rồi click nút xác nhận trong modal kết thúc.
3. **Phát LIVE lại (`STARTING`):**
   - Đóng trang tổng kết kết thúc LIVE (nếu có).
   - Gọi `window.PubSub.publishSync('MAIN_PROCESS.START_STREAM')` để tạo phòng LIVE trực tiếp với cấu hình hiện tại.
   - Dự phòng sau 2.5 giây: nếu chưa vào trạng thái LIVE, tự động tìm nút `[data-testid="main-start-live-button"]` để `.click()`, và nếu bảng xác nhận thông tin Go LIVE hiện ra thì tự động `.click()` nút xác nhận phát sóng.
   - Kiểm tra kết quả lên sóng trong 15 giây: nếu thất bại do mạng, thử lại tối đa 3 lần (mỗi lần cách nhau 10 giây); nếu quá 3 lần vẫn lỗi -> chuyển sang `PAUSED_FATAL` và báo về Telegram.

## 5. Đóng gói & Triển khai Đa Máy / Máy ảo (Portable Multi-VM)
- Không dùng PyInstaller `--onefile` để tránh Windows Defender trên các máy ảo báo nhầm (false positive).
- Cung cấp bộ công cụ Portable gọn nhẹ trong thư mục dự án:
  - `tiktok_auto_restart.py`: Ứng dụng Desktop Control Panel (Tkinter Tiếng Việt hiện đại, đầy đủ tính năng: Quản lý Hook + Auto-Rehook + UAC + Cấu hình 30s/Jitter/Circuit Breaker + Cài đặt Telegram Bot + Bảng trạng thái & Nhật ký thời gian thực).
  - `hook/auto_restart_hook.js`: Mã nguồn Hook chuẩn (Main-World Injection + State Machine + In-App Floating Pill).
  - `Chay_Tool_Auto_Restart.bat`: File khởi chạy 1-click trên mọi máy Windows.
