# Siêu Bot Video VPS v5 (Debian 12)

Chuyển đổi toàn diện từ Termux sang chạy nền **24/7 trên VPS Linux (Debian 12, 512 MB RAM, 15 GB SSD)** song song với các bot khác. Gồm 9 module gọn nhẹ, lưu dữ liệu cục bộ bằng SQLite WAL (`bot_data.db`), tối ưu RAM thấp và hỗ trợ gửi file không giới hạn qua streaming `curl -K -` / Local Bot API Server.

> [!NOTE]
> Script cũ [`install_termux.sh`](install_termux.sh) vẫn được giữ nguyên trong repo làm bản dự phòng legacy cho người dùng Termux cũ.

## Cài Đặt / Nâng Cấp 1 Lệnh Trên VPS Debian 12

```bash
curl -fsSL https://raw.githubusercontent.com/QTRUNGGG/termux-bot-video/main/install_vps.sh | bash
```

Script [`install_vps.sh`](install_vps.sh) tự động thực hiện:
1. Kiểm tra & tạo **Swap 1 GB** (`/swapfile`) nếu VPS chưa có swap và đủ dung lượng đĩa trống.
2. Cài đủ gói hệ thống Debian 12: `git`, `curl`, `python3`, `python3-venv`, `python3-pip`, `ffmpeg`, `aria2`, `tesseract-ocr`, `tesseract-ocr-vie`, `zbar-tools`, `poppler-utils`, `rclone`, `ca-certificates` và tự tải binary `cloudflared` (`amd64` / `arm64`).
3. Clone/cập nhật mã nguồn vào `/root/bot-video` (giữ nguyên `bot_video_config.json`, `bot_data.db*`, `cookies.txt`, `downloads/`).
4. Tạo `venv` và cài [`requirements.txt`](requirements.txt) với `--no-cache-dir`.
5. Đồng bộ `bot_video_config.json` (quyền `600`), tự migrate `SAVE_DIR` cũ từ `/sdcard/Download/BotVideo` sang `downloads`, gỡ bỏ các khóa phần cứng Termux cũ.
6. Cài [`bot-video.service`](bot-video.service) (`Nice=5`, `MemoryHigh=300M`, `MemoryMax=420M`, `OOMScoreAdjust=200`, `TZ=Asia/Ho_Chi_Minh`), `enable` và tự khởi động nếu đã có `TELE_TOKEN`.

### Quản Lý Service Với `systemd`

```bash
# Bật / dừng / khởi động lại
sudo systemctl start bot-video
sudo systemctl stop bot-video
sudo systemctl restart bot-video

# Xem trạng thái & RAM tiêu thụ
sudo systemctl status bot-video

# Theo dõi log thời gian thực
sudo journalctl -u bot-video -f
```

## Tối Ưu Cho VPS 512 MB RAM & Chạy Song Song

- **Upload Telegram dạng streaming (`curl -K -`)**: truyền URL và token qua stdin (ẩn khỏi `ps`), dùng `--form-string` cho caption/text, timeout `1800s`, fallback `requests.post` nếu thiếu `curl` — không nạp toàn bộ file vào RAM.
- **Web Control Center (`/api/upload`)**: streaming multipart & raw upload theo chunk **64 KB** ghi thẳng xuống `downloads/LAN_Uploads/`.
- **Giới hạn tài nguyên mặc định**: `MAX_CONCURRENT = 1`, `yt-dlp --concurrent-fragments 4`, và `-threads 1` cho các tác vụ FFmpeg re-encode (`libx264` / `libvpx-vp9`).
- **Systemd cgroup guard**: `Nice=5`, `MemoryHigh=300M`, `MemoryMax=420M`, `OOMScoreAdjust=200`.

## Không Giới Hạn Dung Lượng & Local Bot API (`TELEGRAM_API_BASE`)

- Mặc định `"TG_LIMIT_MB": 0` (`0` = không giới hạn ở phía bot, luôn thử gửi thẳng Telegram) và đã gỡ toàn bộ chốt cứng `20 MB` / `15 MB` trong [`bot_video.py`](bot_video.py) và [`ai_mod.py`](ai_mod.py).
- Mọi luồng gửi file đều đi qua hàm thống nhất `_send_media_or_fallback()`:
  **Gửi thẳng Telegram → nếu gặp lỗi `413` / `too large` / `too big` → Rclone Cloud → host tạm (`Litterbox / Gofile / tmpfiles`) → lưu thư mục `downloads/`**.
- Hỗ trợ tự trỏ sang **Telegram Local Bot API Server** (nâng trần Bot API lên 2 GB và copy file trực tiếp khi server chạy `--local`):
  ```json
  {
    "TG_LIMIT_MB": 0,
    "TELEGRAM_API_BASE": "http://127.0.0.1:8081",
    "VAULT_CHUNK_MB": 19
  }
  ```
  Cũng có thể truyền qua biến môi trường `TG_LIMIT_MB` và `TELEGRAM_API_BASE`.

## Tính Năng Chính (v5 VPS Linux)

- **Giao diện Telegram**: Rich HTML UI, Dashboard 5 tab (`Media | Studio | Đời sống | VPS/Web | Tự động`), Rich Link Preview 2 tab, bàn phím 8 nút (`🖥 Điều khiển VPS`, `📂 File & Web`, ...).
- **Media & Document Studio** ([`studio_mod.py`](studio_mod.py), [`ai_mod.py`](ai_mod.py)): `yt-dlp`, `aria2c` 16 luồng, Spotify oEmbed/OpenGraph, SponsorBlock, Sticker WebP/WebM, nén/tách/gộp PDF, DOCX/PDF → Podcast MP3, OCR Tiếng Việt, QR Studio, TTS, AI Gemini/Groq (text, vision, Whisper, Agent).
- **Kho Telegram Vault (`/vault`)**: lưu thẳng file từ chat Telegram qua `file_id` (tới `2 GB`, không cần tải về VPS) và tự cắt mảnh theo `VAULT_CHUNK_MB` (mặc định `19 MB` trên public Bot API để khôi phục về VPS được) + kiểm tra toàn vẹn SHA-256 cho link web.
- **Trợ lý cá nhân & SQLite** ([`life_mod.py`](life_mod.py), [`db_mod.py`](db_mod.py)): Chi tiêu tự nhiên (`35k cafe`, `+2tr lương`), ghi chú, nhắc việc, thời tiết, tỷ giá/crypto, bản tin sáng `07:00`, Jukebox/Lyrics/Mixtape.
- **Quản trị VPS & Web Control Center** ([`remote_mod.py`](remote_mod.py), [`web_mod.py`](web_mod.py)):
  - `/vps` (giữ alias `/phone`): xem CPU/Load Average, RAM/Swap, ổ đĩa `/`, IP VPS, Uptime và trạng thái toàn bộ công cụ.
  - `/bots`: tự quét đồng thời **custom `systemd` service** trong `/etc/systemd/system/*.service` (`⚙️`) VÀ các **tiến trình Python phụ** ở mọi thư mục (`🐍`, tự nhận `venv` gần nhất), hỗ trợ Bật/Dừng/Restart/Xem log (`journalctl` hoặc file `.log`).
  - `/panel` (Cloudflare Quick Tunnel) / `/web` (trực tiếp): PIN 4 số + HMAC cookie, quản lý thư mục `downloads/`, streaming media HTTP Range, streaming upload 64 KB, biểu đồ chi tiêu, quản lý bot song song.
  - Canh Web (`/watch`), theo dõi kênh YouTube/RSS (`/subkenh`), hẹn giờ tải (`/hen`), Speedtest Cloudflare (`/speedtest`), Safe Shell (`/cmd`), Macros (`/macro`).

## Bảo Mật & Cấu Hình Nhanh

- **Khóa bot trước khi dùng lệnh hệ thống nhạy cảm** (`/panel`, `/web`, `/bots`, `/cmd`, `/macro`):
  - Gõ `/lock` để chỉ cho phép Chat ID của bạn (cập nhật `ALLOWED_IDS` trong `bot_video_config.json`, quyền `600`).
- **AI Key (tùy chọn)**: `/setai gemini YOUR_KEY` hoặc `/setai groq YOUR_KEY` (tắt bằng `/setai off`).
- **Cấu hình mẫu**: xem [`bot_video_config.example.json`](bot_video_config.example.json).
