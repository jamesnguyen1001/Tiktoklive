# Thiết kế Module 2: Tương Tác Chat Tự Động Giả Lập Người Thật (Auto-Chat & Human Typing)

## 1. Mục tiêu & Phạm vi (Intent & Scope)
Mở rộng công cụ **TikTok LIVE Studio Auto-Restart Tool (v2.1)** thêm **Module 2: Tương tác tự động trong khung Chat LIVE**, với hành vi giống người thật:
1. **Tự động nhắn mở màn khi bắt đầu phiên LIVE:** Sau khi phiên LIVE chuyển sang trạng thái `LIVE` (cả khi người dùng tự bấm Phát LIVE lẫn sau mỗi lần Auto-Restart lên sóng lại), chờ ngẫu nhiên `6–14 giây` rồi tự động chọn ngẫu nhiên 1 câu chào (mặc định `Hi` hoặc `Hello`, người dùng chỉnh sửa được) và gửi vào khung Chat LIVE.
2. **Tự động nhắn comment ngẫu nhiên định kỳ (2–6 phút / 1 comment):** Trong suốt thời gian đang `LIVE`, cứ sau mỗi khoảng ngẫu nhiên theo **giây lẻ** trong khung `[Min phút, Max phút]` (mặc định `2` đến `6` phút), tự động chọn ngẫu nhiên 1 câu từ **danh sách comment do người dùng tự thêm** (dùng thuật toán Shuffle-Bag không lặp lại câu vừa nhắn) để gửi vào khung Chat LIVE.
3. **Giả lập gõ chữ người thật (Hybrid Human Typing):**
   - Nếu ô nhập Chat đang hiển thị trong `WIN_MAIN`: gõ **từng ký tự một** với độ trễ ngẫu nhiên (`70–170ms`/ký tự) vào ô nhập React rồi gửi qua Enter/nút Gửi của TikTok LIVE Studio.
   - Nếu ô Chat bị ẩn, thu nhỏ (Minimize) hoặc đang tách cửa sổ nổi (`liveChatFloat`): vẫn **chờ đủ thời gian gõ tự nhiên** theo độ dài câu (`80–180ms`/ký tự + ngập ngừng `0.6–1.5s`, trần `7s`), sau đó gọi trực tiếp API chính chủ `request.post("/webcast/room/chat/", ...)` kèm `collectEvent("livesdk_pc_comment_sent", ...)`.

- **Ngoài phạm vi Module 2:**
  - Không đọc/phân tích bình luận bằng AI LLM hay phát giọng nói TTS trong phiên bản này.
  - Không trích xuất cookie/session TikTok sang tiến trình Python bên ngoài.

---

## 2. Kiến trúc & Dữ liệu IPC

### 2.1. Các khóa cấu hình mới trong `config.json`
Mở rộng `default_config()` trong `core/manager_core.py`:
- `"auto_chat_enabled": False` — Công tắc tổng bật/tắt tương tác Chat tự động.
- `"auto_chat_greeting_enabled": True` — Bật/tắt tự nhắn mở màn khi bắt đầu phiên LIVE.
- `"auto_chat_greetings": ["Hi", "Hello"]` — Danh sách câu chào mở màn.
- `"auto_chat_interval_min_sec": 120` — Thời gian nghỉ tối thiểu giữa 2 comment (giây; tối thiểu `30s`, mặc định `120s` = 2 phút).
- `"auto_chat_interval_max_sec": 360` — Thời gian nghỉ tối đa giữa 2 comment (giây; luôn `>= min`, mặc định `360s` = 6 phút).
- `"auto_chat_messages": []` — Danh sách comment mẫu do người dùng tự nhập/thêm (mảng chuỗi).
- `"auto_chat_human_typing": True` — Bật/tắt giả lập gõ từng ký tự & nhịp gõ người thật.

### 2.2. Trường trạng thái bổ sung trong `state.json`
`AutoRestartEngine.getStateSnapshot()` bổ sung (từ `AutoChatEngine`):
- `chat_sent_count`: tổng số tin nhắn đã gửi thành công trong phiên chạy hiện tại.
- `last_chat_text`: nội dung tin nhắn gần nhất vừa gửi thành công.
- `next_chat_at_ts`: mốc thời gian (epoch ms) dự kiến gửi comment định kỳ kế tiếp (`0` nếu không lên lịch).
- `last_chat_error`: thông báo lỗi gần nhất nếu gửi thất bại (hoặc `""`).

### 2.3. Lệnh IPC bổ sung trong `commands.json`
- `{"cmd": "SEND_TEST_CHAT", "text": "...", "ts": ...}` — Phát khi người dùng bấm nút **`💬 Gửi Test Chat Ngay`** trên Desktop GUI (nếu `text` rỗng, Hook tự chọn 1 câu ngẫu nhiên từ `auto_chat_messages` hoặc `auto_chat_greetings`).

---

## 3. Phân rã Module & Chi tiết Kỹ thuật

### 3.1. `core/chat_config.py` (Module Python mới)
Xử lý chuẩn hóa danh sách câu chào, danh sách comment và tính toán thông tin hiển thị cho GUI:
- `parse_greeting_list(raw_text: str) -> list[str]`: Tách theo dấu phẩy `,` hoặc xuống dòng `\n`, cắt khoảng trắng dư, bỏ chuỗi rỗng; fallback `["Hi", "Hello"]` nếu rỗng.
- `parse_comment_lines(raw_text: str) -> list[str]`: Tách theo từng dòng `\n`, cắt khoảng trắng dư, loại bỏ dòng trống và trùng lặp giữ nguyên thứ tự.
- `sanitize_chat_intervals(min_minutes_str: str, max_minutes_str: str) -> tuple[int, int]`: Chuyển đổi số phút (hỗ trợ số thực như `0.5` hoặc số nguyên `2`, `6`) sang giây với chặn dưới an toàn `30 giây`, đảm bảo `max_sec >= min_sec`.

### 3.2. `hook/auto_restart_hook.js` (Mở rộng Core & Main World)
1. **Các hàm thuần export trong `createCoreModule()` (để test 100% qua Node.js):**
   - `computeHumanTypingDelayMs(text, randomFn)`: Tính tổng thời gian gõ tự nhiên theo độ dài câu (`Math.min(7000, pauseMs + len * perCharMs)` với `pauseMs` trong `600–1500ms` và `perCharMs` trong `80–180ms`).
   - `pickNextChatMessage(messages, usedList, lastSent, randomFn)`: Thuật toán Shuffle-Bag không lặp lại câu vừa gửi khi có ≥ 2 câu.
   - `class AutoChatEngine`:
     - Nhận `config`, `sendChatFn(text, meta)`, `onStateChange`, `onLogEvent`, và optional timer/random injection để unit test nhanh và chuẩn xác.
     - `onLiveStateChange(isLive)`:
       - Khi chuyển `false -> true` (vừa bắt đầu phiên LIVE hoặc vừa Auto-Restart lên sóng lại):
         - Nếu `auto_chat_enabled`:
           - Nếu `auto_chat_greeting_enabled` và có `auto_chat_greetings`: hẹn timer mở màn sau `6–14 giây` ngẫu nhiên (hoặc giá trị override trong test) để gửi 1 câu chào ngẫu nhiên (`Hi` / `Hello`).
           - Sau khi gửi xong câu chào (hoặc ngay lập tức nếu tắt chào mở màn): hẹn timer định kỳ kế tiếp sau `random(interval_min_sec, interval_max_sec)` giây lẻ.
       - Khi chuyển `true -> false` (tắt LIVE, vào `STOPPING`/`WAITING_COOLDOWN`/`PAUSED_BREAKER`/`PAUSED_FATAL`): lập tức gọi `stopAllTimers()` và đặt `nextChatAtTs = 0`, hủy cả quá trình đang gõ dở (nếu có).
     - `updateConfig(newCfg)`: Cập nhật cấu hình nóng; nếu tắt `auto_chat_enabled` thì hủy toàn bộ timer ngay; nếu đang `LIVE` và mới bật `auto_chat_enabled` từ tắt sang bật thì bắt đầu lên lịch vòng định kỳ ngay.
     - `sendManualTest(explicitText)`: Gửi ngay 1 câu test (dùng câu chỉ định, hoặc chọn từ `auto_chat_messages`, fallback `auto_chat_greetings`).
2. **Tầng giao tiếp TikTok LIVE Studio trong Main World (`resolveStudioRequestClient` & `sendLiveChatMessage`):**
   - `resolveStudioRequestClient()`: Mở rộng `resolveStudioService()` để cùng lúc tìm trong `wpRequire.c` của `webpackChunk_ttfe_tiktok_live_studio` đối tượng `request` (có `typeof req.post === 'function' && typeof req.get === 'function'`, tương ứng module `662905` trong TikTok LIVE Studio `1.40.2`).
   - `findVisibleChatInput()`: Tìm ô nhập chat đang hiển thị và không bị `disabled` trong `WIN_MAIN` (ưu tiên `textarea` / `input` / `[contenteditable="true"]` trong vùng `[class*="comment"]` hoặc `[class*="chat"]`).
   - `typeAndSubmitViaDom(inputEl, text, humanTyping, abortSignal)`:
     - Gõ từng ký tự bằng native React value setter + `input` event, mỗi ký tự trễ ngẫu nhiên `70–170ms` (kiểm tra `abortSignal` giữa mỗi ký tự để dừng ngay nếu phiên LIVE bị tắt đột ngột).
     - Sau khi gõ xong, kích hoạt phím `Enter` (`keydown`/`keypress`/`keyup`) hoặc click nút gửi cạnh ô chat.
     - Đợi `400ms`: nếu ô nhập đã được React xóa trắng -> coi như gửi thành công qua luồng gốc 100% (trả `{ ok: true, method: "dom_typing" }`); nếu chưa xóa trắng -> xóa sạch ô nhập và trả `{ ok: false }` để chuyển sang fallback API mà không gửi trùng.
   - `sendViaRoomChatApi(text, humanTyping, abortSignal)`:
     - Nếu `humanTyping` bật (và chưa gõ ở bước DOM), chờ `computeHumanTypingDelayMs(text)` (kiểm tra `abortSignal`).
     - Lấy `roomId = svc.room.roomId.getSnapshot()`. Nếu không có `roomId` -> báo lỗi rõ ràng.
     - Gọi `await req.post("/webcast/room/chat/", { room_id: String(roomId), content: text, client_start_timestamp_millisecond: Date.now() }, { headers: { "content-type": "application/json;charset=UTF-8" } })`.
     - Kiểm tra `resp && resp.status_code === 0`: thành công -> phát `collectEvent("livesdk_pc_comment_sent", { comment: text, is_retry: 0, is_sticker: 0 })`, ghi `AUTO_CHAT_SENT` vào `events.jsonl`; thất bại -> ghi `AUTO_CHAT_ERROR` kèm `resp.data.prompts`.

### 3.3. `tiktok_auto_restart.py` (Giao diện 2 Tab gọn gàng)
Tổ chức phần nửa dưới thành `ttk.Notebook` gồm 2 tab để cửa sổ giữ kích thước gọn đẹp (`920x820`):
- **Tab 1 — `🎬 Kho Video & Nhật Ký`:** Chứa thẻ **Kho Video Tự Động Đổi** (Module 1) + **Nhật ký Hoạt động (`events.jsonl`)**.
- **Tab 2 — `💬 Tương Tác Chat Tự Động`:**
  - Hàng 1: Checkbox `Bật tương tác Chat tự động khi đang LIVE` + Checkbox `Tự nhắn chào mở màn khi bắt đầu LIVE` + Checkbox `Giả lập gõ chữ người thật`.
  - Hàng 2: Ô `Câu chào mở màn (cách nhau dấu phẩy):` (mặc định `Hi, Hello`) + Ô `Chu kỳ ngẫu nhiên (phút): Từ [2] đến [6]`.
  - Hàng 3: Khung `ScrolledText` **Danh sách Comment ngẫu nhiên (mỗi dòng 1 câu)** để người dùng gõ/dán thoải mái nhiều câu + hiển thị số câu đang có.
  - Hàng 4: Nút **`💾 Lưu Cấu Hình Chat`** + Nút **`💬 Gửi Test Chat Ngay`** + Dòng trạng thái `💬 Đã gửi: X tin | Gần nhất: "..." | Lượt tới: ~Ys`.

---

## 4. Xử lý Lỗi & An Toàn Tài Khoản
- **Không gửi khi không LIVE:** Mọi timer chào mở màn, định kỳ, và vòng lặp gõ từng ký tự đều bị hủy lập tức qua `abortSignal` khi phiên LIVE rời trạng thái `LIVE`.
- **Không bao giờ block hay làm hỏng Auto-Restart:** Mọi thao tác chat chạy bất đồng bộ độc lập với `AutoRestartEngine`.
- **Chống spam:** Chặn khoảng cách tối thiểu `30s` cho vòng lặp định kỳ; nếu người dùng xóa sạch danh sách comment thì vẫn gửi được câu chào mở màn (nếu bật) và bỏ qua vòng định kỳ mà không báo lỗi rác.
- **API trả `status_code !== 0` (ví dụ chế độ chỉ người đăng ký mới chat hoặc phòng vừa đóng):** Ghi 1 dòng `AUTO_CHAT_ERROR`, không thử lại ngay lập tức để tránh spam API TikTok.

---

## 5. Chiến lược Kiểm thử (TDD + Môi trường Ảo E2E)
1. **`tests/test_chat_config.py` (mới):** Test `parse_greeting_list`, `parse_comment_lines`, `sanitize_chat_intervals`, và khóa mặc định mới trong `default_config()` + kiểm tra GUI 2 Tab.
2. **`tests/test_hook_logic.py`:** Test `computeHumanTypingDelayMs`, `pickNextChatMessage` (không lặp liên tiếp), và `AutoChatEngine` (lên sóng -> chào `Hi`/`Hello` -> lặp ngẫu nhiên đúng khung thời gian -> tắt LIVE hủy timer sạch sẽ).
3. **Môi trường ảo E2E:** Mở rộng sandbox mô phỏng `webpackChunk_ttfe_tiktok_live_studio` có cả `service.room.roomId` + `request.post("/webcast/room/chat/")` + ô Chat DOM giả lập -> kiểm chứng cả 2 đường gửi (gõ từng ký tự DOM & API ngầm khi ẩn/float), chào `Hi`/`Hello` khi lên sóng + sau Auto-Restart, gửi comment ngẫu nhiên từ danh sách không trùng, hủy gõ khi tắt LIVE, và Smoke Test giao diện Tkinter 2 Tab!
