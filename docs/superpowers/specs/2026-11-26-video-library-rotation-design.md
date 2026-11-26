# Thiết kế Module 1: Tự động Thay Video LIVE từ Kho định sẵn (Video Library Rotation)

## 1. Mục tiêu & Phạm vi (Intent & Scope)
Mở rộng công cụ **TikTok LIVE Studio Auto-Restart Tool (v2.0)** thêm khả năng **tự động đổi sang một video mới trong thư mục kho định sẵn** mỗi khi phiên LIVE bị hạn chế và kích hoạt chu trình Auto-Restart (Tắt LIVE -> Đổi video mới -> Hết đếm ngược phát LIVE lại), đồng thời cung cấp nút **🔀 Đổi Video Ngay** thủ công.

- **Phạm vi Module 1:**
  - Hỗ trợ nguồn **Video / Media có sẵn** của TikTok LIVE Studio (`service.source.updateSource`, `payload.file`).
  - Thuật toán chọn video **Ngẫu nhiên không trùng lặp (Shuffle-Bag)**: phát hết toàn bộ kho mới xáo trộn sang vòng mới, không lặp lại ngay video cuối của vòng trước (khi kho có ≥ 2 video).
  - Chạy ngầm 100% kể cả khi thu nhỏ TikTok LIVE Studio và kể cả khi đóng cửa sổ Python GUI (logic chọn file chạy được ở cả Python GUI lẫn Electron Preload).
- **Ngoài phạm vi Module 1:**
  - Tương tác người xem (auto-reply chat, cảm ơn quà/follow, TTS) — sẽ được thiết kế ở **Module 2** độc lập sau khi hoàn tất Module 1.
  - Không đổi nguồn OBS / Virtual Camera / trình phát ngoài trong bản này.

---

## 2. Kiến trúc & Dữ liệu IPC

### 2.1. Các khóa cấu hình mới trong `config.json`
Mở rộng `default_config()` trong `core/manager_core.py`:
- `"video_rotation_enabled": False` — Bật/tắt tự động đổi video khi Auto-Restart (bao gồm cả khi bấm Test 30s để người dùng kiểm chứng trực tiếp trước khi treo máy).
- `"video_library_dir": ""` — Đường dẫn thư mục kho video do người dùng chọn.
- `"video_source_name": ""` — Tên nguồn Video cụ thể trong Scene hiện tại (để trống = tự nhận nguồn Video/Media đang hoạt động đầu tiên trong Scene).

### 2.2. File trạng thái kho mới: `video_state.json`
Đặt cùng thư mục IPC `%APPDATA%\TikTok LIVE Studio\auto_restart\video_state.json`, ghi bằng cơ chế Atomic Write (`.tmp` + `replace`):
```json
{
  "library_dir": "D:\\KhoVideo",
  "played_files": [
    "D:\\KhoVideo\\video_01.mp4",
    "D:\\KhoVideo\\video_04.mp4"
  ],
  "current_video": "D:\\KhoVideo\\video_04.mp4",
  "last_switched_ts": 1795622470151
}
```
- Nếu người dùng đổi `video_library_dir` sang thư mục khác, `played_files` tự động reset về danh sách rỗng.
- Các định dạng hỗ trợ (không phân biệt hoa/thường): `.mp4`, `.mkv`, `.mov`, `.webm`, `.flv`, `.avi`, `.m4v`. Quét các file cấp 1 trong thư mục kho, bỏ qua file ẩn/tạm bắt đầu bằng `.` hoặc `~`.

### 2.3. Trường trạng thái bổ sung trong `state.json`
`AutoRestartEngine.getStateSnapshot()` bổ sung:
- `current_video_name`: tên file video gần nhất vừa chuyển đổi (ví dụ `"video_04.mp4"`, hoặc `""` nếu chưa đổi).
- `last_video_switch_error`: thông báo lỗi gần nhất nếu chuyển đổi thất bại (hoặc `""`).

### 2.4. Lệnh IPC bổ sung trong `commands.json`
- `{"cmd": "SWITCH_VIDEO", "video_path": "D:\\KhoVideo\\video_07.mp4", "source_name": "", "ts": ...}` — phát khi người dùng bấm nút **🔀 Đổi Video Ngay** trên Desktop GUI.

---

## 3. Phân rã Module & Luồng Hoạt Động

### 3.1. `core/video_library.py` (Module Python mới)
Chịu trách nhiệm quản lý thư mục kho video và thuật toán Shuffle-Bag phía Desktop GUI:
- `list_video_files(library_dir: Path | str) -> list[Path]`: Liệt kê các file video hợp lệ (đã sắp xếp theo tên).
- `pick_next_video(library_dir: Path | str, state_path: Path, rng=None) -> dict[str, Any]`:
  - Đọc `video_state.json`, lọc bỏ các đường dẫn trong `played_files` không còn tồn tại trong thư mục hiện tại.
  - Tính tập `remaining = [f for f in all_files if f not in played_files]`.
  - Nếu `all_files` rỗng -> trả về `{"success": False, "error": "Thư mục kho không có file video hợp lệ"}`.
  - Nếu `remaining` rỗng (đã phát hết 1 vòng): reset `played_files = []`; nếu `len(all_files) >= 2`, tạm loại `current_video` khỏi ứng viên lượt đầu của vòng mới để tránh phát lại đúng video vừa chiếu.
  - Chọn ngẫu nhiên 1 file từ ứng viên, thêm vào `played_files`, cập nhật `current_video` & `last_switched_ts`, ghi nguyên tử vào `video_state.json`.
  - Trả về `{"success": True, "video_path": str(chosen), "video_name": chosen.name, "played_count": len(played_files), "total_count": len(all_files), "cycle_reset": bool}`.
- `get_library_summary(library_dir: Path | str, state_path: Path) -> dict[str, Any]`: Trả về `total_count`, `played_count`, `current_video_name` để hiển thị trực tiếp trên GUI.

### 3.2. `hook/auto_restart_hook.js` (Mở rộng Core, Preload & Main World)
1. **Logic Shuffle-Bag đồng nhất (export trong `createCoreModule()` để test được bằng Node.js):**
   - `selectNextVideoFromList(allFiles, prevState, randomFn)`: Thuật toán Shuffle-Bag giống hệt `core/video_library.py` (tránh lặp lại file cuối vòng trước khi reset vòng mới).
   - `findTargetMediaSource(sceneSourcesMap, currentSceneId, preferredName)`:
     - Lấy map nguồn của `currentSceneId`.
     - Lọc các nguồn có `src.payload && typeof src.payload.file === "string"` (hoặc `src.type === "media"`).
     - Nếu `preferredName` khác rỗng: ưu tiên khớp tên không phân biệt hoa/thường (`src.name.trim().toLowerCase() === preferredName.trim().toLowerCase()`).
     - Nếu để trống: ưu tiên nguồn đang hiển thị (`payload.visible !== false`), sau đó lấy nguồn media đầu tiên.
2. **Preload Bridge (Node `fs` trong `WIN_MAIN`):**
   - Khi nhận `REQUEST_NEXT_VIDEO` từ Main World: đọc `config.json` (`video_rotation_enabled`, `video_library_dir`, `video_source_name`), quét file trong `video_library_dir`, chạy `selectNextVideoFromList`, ghi nguyên tử `video_state.json`, rồi gửi `APPLY_VIDEO_SWITCH` (kèm `videoPath`, `sourceName`, `playedCount`, `totalCount`) sang Main World.
   - Khi nhận `SWITCH_VIDEO` từ `commands.json` (từ nút GUI): chuyển tiếp ngay `APPLY_VIDEO_SWITCH` sang Main World.
3. **Main World Controller (`resolveStudioService` & `switchMediaSourceVideo`):**
   - `resolveStudioService()`:
     - Kiểm tra `window.service` trước (`source.updateSource` + `source.sceneSource`).
     - Nếu không có, đẩy 1 probe chunk vào `globalThis.webpackChunk_ttfe_tiktok_live_studio` để lấy `wpRequire` và tìm trong `Object.values(wpRequire.c)` module có `exports.default.source.updateSource` & `exports.default.source.sceneSource` (không hardcode module ID).
   - `switchMediaSourceVideo(videoPath, preferredSourceName)`:
     - Tìm nguồn Video bằng `findTargetMediaSource`.
     - Gọi `await service.source.updateSource(target.id, { payload: { ...target.payload, file: videoPath, seek: 0 } })`.
     - Ghi log `VIDEO_SWITCHED` (tên video + tiến độ vòng) hoặc `VIDEO_SWITCH_ERROR` vào `events.jsonl` và cập nhật `state.json`.
   - **Tích hợp vào `AutoRestartEngine`:**
     - Khi vào `WAITING_COOLDOWN`, nếu `config.video_rotation_enabled` là `true`: đặt timer ngắn (`min(2500ms, cooldownSec * 300ms)`) sau khi tắt LIVE để gửi `REQUEST_NEXT_VIDEO` (được hủy tự động bởi `_clearTimers()` nếu người dùng bấm Hủy Đếm Ngược).
     - **An toàn tuyệt đối:** Dù đổi video thành công hay lỗi, bộ đếm ngược vẫn chạy bình thường và vẫn gọi `START_STREAM` khi về `0s`.

### 3.3. `tiktok_auto_restart.py` (Desktop Control Panel)
Thêm 1 thẻ gọn **"Kho Video Tự Động Đổi (Khi Auto-Restart)"** vào giao diện (và tăng chiều cao cửa sổ phù hợp):
- Checkbox: `Tự động đổi video trong kho khi Auto-Restart` (tự lưu khi tích/bỏ tích).
- Dòng đường dẫn kho: Ô nhập/hiển thị `Thư mục kho video` + nút `Chọn kho...`.
- Dòng tùy chọn & thao tác:
  - Ô `Tên nguồn Video (tùy chọn):` (để trống = tự nhận).
  - Nút **`🔀 Đổi Video Ngay`** (gọi `pick_next_video` + gửi lệnh `SWITCH_VIDEO` qua `commands.json`).
  - Nhãn trạng thái thời gian thực: `🎬 Kho: 12 video | Vòng này: 3/12 | Đang dùng: video_04.mp4`.

---

## 4. Xử lý Lỗi & Trường Hợp Biên
- **Kho trống hoặc đường dẫn không tồn tại:** Ghi `VIDEO_SWITCH_ERROR` rõ nguyên nhân, không crash, Auto-Restart vẫn phát lại bình thường.
- **Kho chỉ có 1 video:** Vẫn chọn video đó (`seek = 0`) mà không lỗi vòng lặp.
- **File bị xóa giữa chừng:** Tự lọc bỏ khỏi `played_files` và chọn file còn tồn tại.
- **Không tìm thấy nguồn Video trong Scene hiện tại:** Báo rõ `Không tìm thấy nguồn Video/Media trong Scene hiện tại` trong nhật ký (hướng dẫn người dùng kiểm tra đã thêm nguồn Video vào TikTok LIVE Studio chưa).
- **Người dùng bấm "Hủy Đếm Ngược" ngay sau khi vừa tắt LIVE:** Hủy timer đổi video chưa chạy để không đổi video ngoài ý muốn.

---

## 5. Chiến lược Kiểm thử (TDD + Môi trường Ảo E2E)
1. **`tests/test_video_library.py` (mới):** Test liệt kê định dạng video, bỏ file rác, thuật toán Shuffle-Bag không trùng lặp hết vòng mới xáo lại, không lặp ngay file cuối vòng cũ, đổi thư mục kho tự reset, kho 0–1 file.
2. **`tests/test_hook_logic.py`:** Test `selectNextVideoFromList`, `findTargetMediaSource` (mặc định vs theo tên nguồn), tích hợp `onSwitchVideoFn` trong `AutoRestartEngine` khi vào cooldown & hủy khi `cancelCooldown()`.
3. **Môi trường ảo E2E:** Mở rộng mô phỏng `webpackChunk_ttfe_tiktok_live_studio` + `service.source.updateSource` + kho 3 video thật (file tạm `.mp4`) -> kiểm chứng toàn bộ chu trình `Hạn chế -> Tắt LIVE -> Đổi video ngẫu nhiên không trùng -> Đếm ngược -> Phát LIVE lại` và nút `SWITCH_VIDEO` thủ công.
