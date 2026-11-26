# Thiết kế Đóng gói Portable (Tự tải môi trường) & Tự động Update từ GitHub (v2.3.0)

## 1. Mục tiêu
1. **Đóng gói gửi bạn bè 1-Click (`Dong_Goi_Gui_Ban.bat`):** Xuất ra 1 file `.zip` siêu nhẹ (~50 KB) chứa đúng mã nguồn sạch, không dính `__pycache__`, `tests/`, `docs/`, `.git/`, không bị Windows Defender báo nhầm virus.
2. **Tự tải môi trường đầy đủ (`Chay_Tool_Auto_Restart.bat`):** Trên máy bạn bè chưa cài Python 3, chỉ cần nhấp đúp file chạy -> tự động tải và cài **Python 3.12 chính chủ từ `python.org`** (kèm `Tkinter` + `PATH`, không cần Admin), sau đó tự mở thẳng Tool mà không cần khởi động lại máy.
3. **Nút Tự Động Update từ GitHub (`core/updater.py` + `version.json` + GUI):**
   - Kiểm tra phiên bản mới từ `raw.githubusercontent.com/<owner>/<repo>/<branch>/version.json` (chạy ngầm lúc mở Tool + bấm tay trên nút Header).
   - Tải ZIP nhánh mới từ GitHub, xác thực file cốt lõi, chống Zip-Slip, sao lưu bản cũ sang `.backup_prev/`, chép đè sạch các file ứng dụng (giữ nguyên 100% cài đặt cá nhân trong `%APPDATA%`), rồi tự khởi động lại Tool.

## 2. Cấu trúc `version.json`
```json
{
  "version": "2.3.0",
  "github_repo": "",
  "branch": "main",
  "changelog": "v2.3.0: Thêm Kho Video tự đổi, Đổi video 40p, Auto-Chat gõ chữ người thật, Tự tắt Allow Gifts & bật Auto-post, Tự động Update."
}
```
- Khi chủ Tool muốn bật Auto-Update: điền `"github_repo": "ten-tai-khoan/ten-repo"` (hoặc nguyên URL `https://github.com/ten-tai-khoan/ten-repo`) rồi đẩy lên GitHub.
- Mỗi khi phát hành bản mới: tăng `version` (ví dụ `2.3.1`), sửa `changelog` và `git push`.

## 3. Danh sách file nằm trong gói Portable & vùng Update an toàn
- `Chay_Tool_Auto_Restart.bat`
- `tiktok_auto_restart.py`
- `version.json`
- `HUONG_DAN_SU_DUNG.md`
- `core/__init__.py`, `core/manager_core.py`, `core/monitor_service.py`, `core/video_library.py`, `core/chat_config.py`, `core/updater.py`
- `hook/auto_restart_hook.js`
