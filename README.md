# Bot Tải Video Telegram cho Termux (v2)

Bot Telegram tải Video / Audio / Playlist / Ảnh (Slideshow) tối ưu cho Termux trên Android.

## Tính năng nổi bật
- **Tách cấu hình an toàn**: Lưu token & danh sách `ALLOWED_IDS` trong `~/bot_video_config.json` (không đụng `config.json` của bot khác).
- **Tự bắt link khi Share**: Hỗ trợ dán link kèm tiêu đề chia sẻ từ TikTok, YouTube, Facebook, Instagram, X...
- **Chọn chất lượng & lưu máy**: `Tốt nhất`, `720p`, `480p`, `<50MB`, `MP3`, `Ảnh/Slideshow`, `Lưu thẳng vào /sdcard/Download/BotVideo`, `Playlist`.
- **Hàng đợi & tiến độ realtime**: Giới hạn luồng tải song song chống tràn RAM, thanh `%` trực tiếp, nút `Hủy tải` và lệnh `/cancel`.
- **Sửa méo tỉ lệ video & dọn rác triệt để**: Đính kèm `width/height/duration/thumbnail`, cô lập thư mục tạm theo từng job để xóa sạch file `.part`.
- **Quản trị ngay trên Telegram**: `/status`, `/update`, `/clean`, `/myid`, gửi trực tiếp `cookies.txt` vào chat.

## Cài đặt / Nâng cấp nhanh trên Termux (1 lệnh)

```bash
curl -fsSL https://raw.githubusercontent.com/QTRUNGGG/termux-bot-video/main/install_termux.sh | bash
```

Lệnh trên sẽ tự động:
1. Cài `ffmpeg` (nếu thiếu) và cập nhật `yt-dlp`, `gallery-dl`, `requests`.
2. Backup bản `~/bot_video.py` cũ sang `~/bot_video.py.bak` và tự trích `TELE_TOKEN` sang `~/bot_video_config.json`.
3. Tải `bot_video.py` bản mới, dừng tiến trình cũ và chạy ngầm bản mới.
4. Kiểm tra trên Telegram bằng lệnh `/status` và `/myid`.
