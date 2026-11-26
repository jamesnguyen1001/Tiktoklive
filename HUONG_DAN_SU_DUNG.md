# 📖 HƯỚNG DẪN SỬ DỤNG CHI TIẾT
## Tool Tự Động Tắt & Phát Lại TikTok LIVE Studio Khi Bị Hạn Chế (v2.0 Multi-VM)

---

## 1. Giới thiệu & Ưu điểm của Tool
Công cụ này được thiết kế chuyên biệt cho người treo **TikTok LIVE Studio** (nhiều luồng, trên cả máy thật và máy ảo VM) thường xuyên gặp thông báo **"Phiên LIVE đã bị hạn chế hiển thị / Nội dung không phải nguyên tác / Không đủ điều kiện đề xuất"**:

- **Chạy ngầm 100% — Không cần nhìn hình ảnh, không chiếm chuột:** Tool bắt trực tiếp gói tin cảnh báo nội bộ (`WebcastPerceptionMessage`) và điều khiển trực tiếp bên trong nhân Electron của TikTok LIVE Studio.
- **Thu nhỏ (Minimize) hoặc ẩn cửa sổ thoải mái:** Bạn có thể thu nhỏ TikTok LIVE Studio xuống thanh Taskbar để làm việc khác, hoặc thu nhỏ cửa sổ máy ảo mà tool vẫn nhận diện và tự động tắt/bật lại bình thường.
- **Tương thích mọi máy tính & máy ảo:** Tự động tìm đường dẫn cài đặt TikTok LIVE Studio trên mọi ổ đĩa (`C:`, `D:`, `E:`...) và mọi tên User Windows.
- **An toàn cho tài khoản:** Tích hợp **Cầu chì ngắt mạch (Circuit Breaker)** chống lặp tắt/bật vô tận, hỗ trợ **Random Jitter (nghỉ ngẫu nhiên 30–40s)**, tự động dừng khi gặp **Captcha / Khóa LIVE** và gửi thông báo về **Telegram**.

---

## 2. Cấu trúc Thư mục của Tool
Khi copy sang máy khác hoặc máy ảo, bạn **copy nguyên cả thư mục `tiktok_live`** gồm các file chính sau:

```text
tiktok_live/
├── Chay_Tool_Auto_Restart.bat      <-- File chạy chính (Nhấp đúp vào đây để mở Tool)
├── tiktok_auto_restart.py          <-- Giao diện Bảng điều khiển Tiếng Việt
├── HUONG_DAN_SU_DUNG.md            <-- File hướng dẫn sử dụng chi tiết này
├── core/
│   ├── manager_core.py             <-- Bộ dò đường dẫn đa máy, UAC & quản lý file IPC
│   └── monitor_service.py          <-- Lớp 3 theo dõi File Log, Auto-Rehook & gửi Telegram
└── hook/
    └── auto_restart_hook.js        <-- Nhân điều khiển ngầm gắn vào TikTok LIVE Studio
```

> **Yêu cầu trên máy đích / máy ảo:** Máy có cài sẵn **Python 3** (khi cài Python nhớ tích ô *"Add Python to PATH"*) và **TikTok LIVE Studio**. Không cần cài thêm bất kỳ thư viện ngoài nào (`pip install` là không cần thiết vì tool chỉ dùng thư viện chuẩn có sẵn của Python).

---

## 3. Các Bước Cài Đặt & Sử Dụng Lần Đầu (Chỉ mất 30 giây)

### Bước 1: Mở Bảng Điều Khiển Tool
- Nhấp đúp chuột vào file **`Chay_Tool_Auto_Restart.bat`**.
- Cửa sổ **TikTok LIVE Studio - Auto Restart Khi Bị Hạn Chế (v2.0 Multi-VM)** sẽ hiện lên.

### Bước 2: Kiểm tra Đường dẫn & Kích hoạt Hook
1. Tại mục **1. Đường dẫn TikTok LIVE Studio & Trạng thái Hook**:
   - Tool sẽ tự động điền đường dẫn cài đặt (ví dụ: `C:\Program Files\TikTok LIVE Studio`).
   - Nếu máy ảo của bạn cài TikTok LIVE Studio ở một thư mục đặc biệt mà tool báo *"Chưa tìm thấy"*, hãy bấm nút **"Chọn thư mục..."** và trỏ tới thư mục cài đặt TikTok LIVE Studio.
2. Bấm nút màu xanh lá **"✅ Kích hoạt / Cập nhật Hook"**:
   - Nếu Windows hiện bảng hỏi quyền Administrator (UAC), hãy bấm **Yes**.
   - Nếu TikTok LIVE Studio đang mở sẵn, tool sẽ hỏi: *"Bạn có muốn khởi động lại TikTok LIVE Studio ngay không?"* -> Bấm **Yes** (và bấm **Yes** nếu hộp thoại UAC hiện lên để đóng tiến trình cũ và mở lại).
3. Sau khi TikTok LIVE Studio mở lại xong (khoảng 5–10 giây):
   - Trên bảng điều khiển Tool sẽ hiện chữ màu xanh lá: **`💓 Tín hiệu Hook: ĐANG KẾT NỐI TỐT`**.
   - Ở **góc dưới cùng bên trái** bên trong cửa sổ TikTok LIVE Studio sẽ xuất hiện một thanh trạng thái nhỏ (**`Auto-Restart Sẵn sàng (Nghỉ 30s | Đã phát lại: 0)`** kèm nút **`Test 30s`**).

---

## 4. Cách Kiểm Tra (Test) Trước Khi Treo Máy
Trước khi treo máy đi làm việc khác, bạn có thể kiểm tra trực tiếp xem tool tự tắt và phát lại có mượt không:

1. Bắt đầu phát LIVE trên TikTok LIVE Studio như bình thường.
2. Khi đang LIVE, bạn sẽ thấy trạng thái trên Tool chuyển sang: **`🟢 ĐANG CANH LIVE (Hoạt động ngầm 100%)`**.
3. Bấm nút màu đỏ **"🚀 TEST TẮT LIVE & PHÁT LẠI NGAY (Nghỉ 30s)"** trên Bảng điều khiển (hoặc bấm nút **`Test 30s`** ngay góc trái dưới trong TikTok LIVE Studio).
4. Quan sát quy trình tự động:
   - **Giây thứ 0:** Phiên LIVE tự động kết thúc ngay lập tức (không cần bấm xác nhận).
   - **Giây thứ 1 -> 30:** Đồng hồ đếm ngược **`⏳ ĐANG NGHỈ CHỜ PHÁT LẠI: Còn 30 giây...`** chạy về `0s` (lúc này bạn có thể thử thu nhỏ/Minimize cửa sổ TikTok LIVE Studio xuống thanh Taskbar).
   - **Hết 30 giây:** Tool tự động tạo phòng và bấm **Phát LIVE lại** với đúng tiêu đề, chủ đề (Game/Chat) và nguồn phát hiện tại của bạn!
   -*(Nếu đang đếm ngược mà bạn đổi ý không muốn phát lại nữa, chỉ cần bấm nút **"⏹ Hủy Đếm Ngược"**).*

---

## 5. Giải Thích Chi Tiết Các Tùy Chọn Cấu Hình (Mục 3 trên Giao diện)

Sau khi chỉnh bất kỳ thông số nào dưới đây, bạn nhớ bấm nút màu xanh dương **"💾 Lưu Cấu Hình"** ở góc phải:

| Tùy chọn | Mặc định | Ý nghĩa & Cách dùng |
| :--- | :---: | :--- |
| **Bật Tự động Tắt & Phát lại khi bị hạn chế** | `Bật (Tích chọn)` | Công tắc tổng. Khi bỏ tích, tool chỉ theo dõi chứ không tự động tắt/bật LIVE. |
| **Thời gian nghỉ (giây)** | `30` | Số giây chờ sau khi tắt LIVE trước khi bấm phát LIVE lại (tối thiểu 5 giây). |
| **Random Jitter đến (giây)** | `Tắt` (40s) | Nếu tích chọn ô này (ví dụ nghỉ `30` giây, Jitter đến `40` giây), mỗi lần bị hạn chế tool sẽ chọn ngẫu nhiên một số giây từ **30s đến 40s** (lần thì 32s, lần thì 37s...) để tránh việc tắt/bật đều tăm tắp 30.0s như robot. |
| **Cầu chì (Số lần tối đa / 1 giờ)** | `5` | **Bảo vệ tài khoản:** Nếu trong vòng 1 tiếng mà phiên LIVE bị hạn chế và phải tắt/bật lại quá `5` lần (hoặc vừa lên sóng dưới 60 giây đã bị hạn chế 3 lần liên tiếp), tool sẽ **tắt LIVE và tạm dừng hẳn (`🔴 CẦU CHÌ NGẮT MẠCH`)** để tránh bị TikTok khóa quyền LIVE. Khi muốn chạy tiếp, bạn bấm nút **"🔓 Mở khóa Cầu chì"**. (Đặt bằng `0` nếu muốn tắt cầu chì). |
| **Chế độ lọc (`filter_mode`)** | `strict_restriction` | • `strict_restriction` *(Khuyên dùng)*: Chỉ tắt & phát lại khi bị **hạn chế hiển thị / bóp đề xuất / nội dung không nguyên gốc / hình ảnh tĩnh**.<br>• `all_warnings`: Tắt & phát lại với **mọi** cảnh báo vi phạm Nguyên tắc Cộng đồng. |
| **Tự gắn lại Hook khi TikTok cập nhật** | `Bật (Tích chọn)` | Khi TikTok LIVE Studio tự động update lên phiên bản mới (ví dụ từ `1.40.2` lên `1.41.0`), nếu bảng điều khiển Tool đang mở, nó sẽ tự động gắn Hook vào bản mới luôn. |

---

## 6. Cài Đặt Cảnh Báo Về Telegram (Rất hữu ích khi treo nhiều Máy ảo / VM)
Khi bạn treo 5–10 máy ảo, nếu có 1 máy bị TikTok bắt giải **Captcha**, bị **khóa quyền LIVE**, hoặc **chạm giới hạn Cầu chì ngắt mạch**, tool trên máy ảo đó sẽ gửi tin nhắn báo động ngay lập tức về điện thoại của bạn qua Telegram:

1. Mở Telegram, tìm **`@BotFather`** -> Gửi `/newbot` để tạo 1 con Bot và lấy mã **Telegram Bot Token** (dạng `123456789:AAH...`). Nhớ bấm **Start** trong khung chat với Bot vừa tạo.
2. Lấy **Chat ID** của bạn (bằng cách nhắn tin cho `@userinfobot` trên Telegram để xem cột `Id`).
3. Điền vào mục 3 trên Tool:
   - **Tên Máy/VM:** Đặt tên để dễ phân biệt máy nào đang báo (ví dụ: `VM-01`, `VM-02`, `PC-Chinh`).
   - **Telegram Bot Token** & **Chat ID**: Dán mã của bạn vào.
4. Bấm **"💾 Lưu Cấu Hình"** rồi bấm nút **"Test Telegram"** để nhận thử tin nhắn kiểm tra trên điện thoại.

---

## 7. Các Câu Hỏi Thường Gặp & Lưu Ý Quan Trọng

1. **Tôi tự bấm nút Kết thúc LIVE bằng tay thì tool có tự bật lại không?**
   - **KHÔNG.** Tool có cơ chế phân biệt rõ: chỉ khi nào **nhận được thông báo hạn chế từ TikTok** (hoặc khi bạn bấm nút **Test 30s**) thì tool mới đếm ngược và phát lại. Nếu bạn tự bấm tắt LIVE bằng tay, tool sẽ chuyển về trạng thái `⚪ ĐANG CHỜ (IDLE)`.

2. **Sau khi đã Kích hoạt Hook xong, tôi tắt bảng điều khiển Python bên ngoài đi thì tính năng tự tắt/bật lại còn chạy không?**
   - **VẪN CHẠY 100%!** Vì nhân điều khiển (`auto_restart_hook.js`) và thanh trạng thái góc trái dưới đã nằm ngay bên trong TikTok LIVE Studio. Tuy nhiên, việc để bảng điều khiển Python mở (có thể thu nhỏ xuống Taskbar) sẽ giúp bạn có thêm **Lớp 3 theo dõi File Log dự phòng**, **tự động gắn lại Hook khi TikTok update**, và **gửi cảnh báo Telegram**.

3. **Làm sao để gỡ hoàn toàn Tool và trả TikTok LIVE Studio về nguyên bản?**
   - Bạn chỉ cần mở Tool lên và bấm nút **"Khôi phục gốc (Gỡ Hook)"**. Tool sẽ tự động lấy bản sao lưu `.bak` nguyên gốc để trả lại file ban đầu cho TikTok LIVE Studio.

---

## 8. Đóng Gói Gửi Bạn Bè & Tự Động Update (v2.3.0+)

### Cách gửi Tool cho bạn bè (Người nhận chỉ cần bấm chạy)
1. Trên máy của bạn, nhấp đúp file **`Dong_Goi_Gui_Ban.bat`** -> Tool tự tạo file ZIP siêu nhẹ trong thư mục `dist\` (ví dụ: `dist\TikTok_LIVE_AutoRestart_v2.3.0.zip`).
2. Gửi file `.zip` đó qua Zalo / Telegram / Google Drive cho bạn bè.
3. **Trên máy bạn bè:**
   - Giải nén file `.zip` -> nhấp đúp **`Chay_Tool_Auto_Restart.bat`**.
   - Nếu máy bạn bè **chưa cài Python**, bộ khởi chạy sẽ **tự động tải & cài đặt Python 3.12 chính chủ từ python.org** (chỉ mất 1 lần duy nhất, không cần quyền Admin, không cần khởi động lại máy) rồi tự mở Tool lên luôn!

### Cách bật tính năng Tự Động Update cho mọi máy (qua GitHub miễn phí)
1. Tạo 1 repository **Public** trên GitHub (ví dụ: `ten-cua-ban/tiktok-live-tool`).
2. Mở file **`version.json`** trong thư mục tool và điền tên repo vào trường `"github_repo"`:
   ```json
   {
     "version": "2.3.0",
     "github_repo": "ten-cua-ban/tiktok-live-tool",
     "branch": "main",
     "changelog": "Mô tả các thay đổi mới..."
   }
   ```
3. Đẩy code tool lên GitHub (nhánh `main`). Sau đó chạy **`Dong_Goi_Gui_Ban.bat`** để gửi bản ZIP đã gắn sẵn `github_repo` cho bạn bè.
4. **Mỗi lần bạn cập nhật tính năng mới về sau:**
   - Chỉ cần tăng số `"version"` (ví dụ `2.3.0` -> `2.3.1`), sửa `"changelog"` trong `version.json`, rồi `git push` lên GitHub.
   - Trên máy bạn bè, Tool sẽ **tự báo màu cam `⬆️ Cập nhật v2.3.1!`** ngay góc trên bên phải (hoặc bấm nút **`⬆️ Kiểm tra Update`**) -> Bấm **Yes** là tự tải, tự thay code, giữ nguyên 100% cấu hình & tự khởi động lại Tool!

