# Siêu Bot Termux v5 GOD-MODE

Biến điện thoại chạy **Termux** thành một **Siêu Ứng Dụng Telegram** (giao diện HTML Rich Card, Dashboard 5 tab, bàn phím 4 ô vuông 8 nút) gồm 9 module gọn nhẹ, lưu dữ liệu cục bộ bằng SQLite WAL (`bot_data.db`).

## Cài Đặt / Nâng Cấp 1 Lệnh Trên Termux

```bash
curl -fsSL https://raw.githubusercontent.com/QTRUNGGG/termux-bot-video/main/install_termux.sh | bash
```

Script tự động giữ nguyên `TELE_TOKEN` và các cài đặt trong `~/bot_video_config.json`, tải nguyên tử đủ 9 module, đồng bộ `~/.termux/boot/start_bot.sh` và khởi chạy nền chống trùng tiến trình.

## Tính Năng Nổi Bật (v5 GOD-MODE)

### 1. Giao diện & Điều hướng
- **Rich HTML UI** (`parse_mode="HTML"` + tự fallback plain-text nếu lỗi parse).
- **Dashboard 5 tab** tại `/start`: `Media | Studio | Đời sống | Máy/Web | Tự động`.
- **Rich Link Preview Card** (`sendPhoto` kèm thumbnail, thời lượng, lượt xem, ước lượng dung lượng & 2 tab `Tải nhanh` / `FX & AI`), bật/tắt bằng `/preview`.
- **Bàn phím 4 ô vuông (8 nút)** + menu `/` tinh gọn 18 lệnh (mọi lệnh nâng cao khác vẫn gõ tay bình thường).

### 2. Media, Document Studio & AI ([`studio_mod.py`](studio_mod.py), [`ai_mod.py`](ai_mod.py))
- Tải đa nền tảng bằng `yt-dlp` turbo (`--concurrent-fragments 8`), `aria2c` 16 luồng (`/aria`), Spotify oEmbed/OpenGraph, SponsorBlock, tải hàng loạt từ file `.txt`, tự phân loại thư mục (`YouTube/ TikTok/ Facebook/ Instagram/ Audio/ Docs/ LAN_Uploads/ Other`).
- Studio Ảnh/Video/Audio: Sticker WebP/WebM, tốc độ/xoay/tắt tiếng, Bass/Slowed/Nightcore/8D/Ringtone, nén/GIF/MP3, Tesseract OCR Tiếng Việt, QR Studio, TTS (`edge-tts` / `gTTS`).
- Studio Tài liệu: Gộp ảnh → PDF (`/pdf`), tách/nén PDF, tách chữ `.txt`, dịch thuật, **DOCX/PDF → Podcast MP3**.
- AI không cần SDK (Gemini / Groq free key qua `/setai`): Hỏi đáp, xem ảnh (Vision), chép lời Whisper, tóm tắt video/tài liệu, chế độ Agent tự hành theo allowlist an toàn.

### 3. Trợ Lý Cá Nhân & Tiện Ích ([`life_mod.py`](life_mod.py), [`db_mod.py`](db_mod.py))
- **Chi tiêu tự nhiên** (gõ thẳng `35k cafe`, `+2tr lương` có nút hoàn tác), thống kê 30 ngày.
- Ghi chú (`/note`), Nhắc việc (`/nhacviec`, có Done/Snooze 15m).
- Thời tiết (mặc định `Hà Nội`, đổi bằng `/setcity`), Tỷ giá/Vàng/Crypto, Điểm tin sáng `07:00`.
- Rút gọn link, tạo mật khẩu mạnh, mã QR Wi-Fi.

### 4. Điều Khiển Máy, Web Control Center & Giám Sát ([`remote_mod.py`](remote_mod.py), [`web_mod.py`](web_mod.py))
- **Web Control Center** (`/panel` kèm Cloudflare Quick Tunnel 4G hoặc `/web` nội bộ LAN): Giao diện tối Glassmorphism, PIN 4 số + HMAC cookie, tự tắt sau 30 phút không dùng, upload kéo thả, stream media (HTTP Range), biểu đồ chi tiêu, quản lý bot, chụp camera.
- **Điều khiển phần cứng** (`Termux:API`): Camera trước/sau, Mic, GPS, SMS, tự forward OTP, cảnh báo pin 95%/15%, Clipboard, Speak, Torch, Findphone.
- **Quản trị Termux**: Tự nhận diện & quản lý các bot Python khác (`/bots`, vd `canh_diem.py`), Speedtest Cloudflare, quét Wi-Fi LAN, Safe Shell (`/cmd`), Macros (`/macro`), Canh web (`/watch`), Theo dõi kênh YT/RSS (`/subkenh`).

### 5. Tính Năng Điểm Nhấn GOD-MODE
- **Kho Telegram Vault không giới hạn (`/vault`)**: Tự cắt file thành mảnh 45MB + kiểm tra toàn vẹn SHA-256 khi khôi phục. *(Lưu ý: Bot API giới hạn bot tải ngược mảnh ≤ 20MB; các mảnh lớn hơn tải trực tiếp từ tin nhắn mảnh đã lưu).*
- **Mắt Thần Chống Trộm (`/sentry`)**: Kích hoạt khi rút sạc / rung lắc → chụp camera trước + gửi GPS + ghi âm 10s + nút hú còi.
- **Jukebox & Lyrics (`/jukebox`, `/lyrics`, `/mixtape`)**: Tủ nhạc cá nhân, tìm lời LRCLib, ghép Mixtape crossfade.

## Bảo Mật & Cấu Hình Nhanh
- **Bắt buộc khóa bot trước khi dùng tính năng nhạy cảm** (`/panel`, `/web`, `/cam`, `/mic`, `/gps`, `/sms`, `/bots`, `/cmd`, `/sentry`, OTP forward):
  - Gõ `/lock` để chỉ cho phép Chat ID của bạn (cập nhật `ALLOWED_IDS` trong `~/bot_video_config.json`, quyền `600`).
- **AI Key (tùy chọn)**:
  - `/setai gemini YOUR_KEY` hoặc `/setai groq YOUR_KEY` (tắt bằng `/setai off`).
- **Cấu hình mẫu**: xem [`bot_video_config.example.json`](bot_video_config.example.json).
- **Lối tắt dự phòng**: file `~/bot_video.py` giữ nguyên làm entry point cho alias `batbot` và `~/.termux/boot/start_bot.sh`.
