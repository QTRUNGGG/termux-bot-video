# Bot Tải Video Telegram cho Termux (v3)

Bot Telegram tải Video / Audio / Playlist / Ảnh (Slideshow) + Tìm nhạc / Cắt clip / GIF / Phụ đề tối ưu cho Termux trên Android.

## Tính năng nổi bật
- **Menu lệnh `/` tự động trên Telegram**: Gõ `/` hoặc bấm nút **Menu** là hiện đủ 24 lệnh bấm chọn ngay.
- **Tìm & tải không cần copy link**: `/tim <từ khóa>` (Top 5 YouTube kèm nút chọn) và `/nhac <tên bài>` (tải thẳng MP3).
- **Cắt clip, tạo GIF, tải phụ đề**: `/cat 0:15 0:45 <link>`, `/gif [0:10 0:18] <link>`, `/sub <link>` (xuất cả `.srt` lẫn `.txt` sạch), `/info <link>` (xem dung lượng trước khi tải).
- **Quản lý file & lịch sử**: `/files` (xem, gửi lại hoặc xóa file đã lưu trong `/sdcard/Download/BotVideo`), `/history` (10 lượt tải gần nhất + tải lại nhanh).
- **Bảo mật & quản trị ngay trên chat**: `/lock` / `/unlock` (khóa bot chỉ mình bạn dùng, tự lưu `~/bot_video_config.json`), `/status`, `/update`, `/clean`, `/cancel`, gửi trực tiếp `cookies.txt`.
- **Chạy mượt trên Termux**: Hàng đợi tải chống tràn RAM, thanh tiến độ `%` realtime, dọn sạch 100% file rác theo từng job, và tự fallback `.m4a`/`.mp4` nếu máy chưa cài `ffmpeg`.

## Cài đặt / Nâng cấp nhanh trên Termux (1 lệnh)

```bash
curl -fsSL https://raw.githubusercontent.com/QTRUNGGG/termux-bot-video/main/install_termux.sh | bash
```
