# Siêu Bot Media & Termux Studio (v4)

Biến chiếc điện thoại chạy **Termux** thành một **Trạm Tải Đa Luồng + Phòng Thu Audio/Video + OCR Tiếng Việt + QR + Giọng Đọc AI + Điều Khiển Máy Từ Xa** ngay trên Telegram!

## 🧰 Bộ Công Cụ Được Tích Hợp Trong v4
1. **`aria2c` 16 luồng (`/turbo`, `/aria`, `/arialuu`)**: Tăng tốc kéo video nặng cho `yt-dlp` gấp 3–5 lần và tải mọi loại link file trực tiếp (`.apk`, `.zip`, `.pdf`...) hoặc Magnet.
2. **Giải mã & Tải nhạc Spotify (`/spotify` hoặc dán thẳng link `open.spotify.com/track/...`)**: Tự lấy tên bài + ca sĩ + ảnh bìa Album HD gốc qua oEmbed/OpenGraph (không cần API key), tải MP3 chất lượng cao và nhúng thẳng bìa gốc Spotify + ID3 tag.
3. **SponsorBlock & Ảnh bìa HD (`/sponsor`, `/thumb`)**: Tự cắt bỏ đoạn quảng cáo / tài trợ trong video YouTube, tự nhúng ảnh bìa vào MP3, hoặc tách riêng thumbnail Full HD.
4. **Phòng Thu Audio FX & Biến Đổi File Ngay Trong Chat (`ffmpeg` Studio)**:
   - Gửi thẳng video / voice / ảnh vào bot (hoặc Reply kèm lệnh) là bung menu xử lý ngay!
   - Hiệu ứng nhạc: `/bass` (Bass Boost), `/slowed` (Slowed + Reverb), `/nightcore`, `/fx8d` (`/8d` xoay vòm tai nghe), `/nhacchuong` (30s Fade-in/out).
   - Xử lý file chat: `/tomp3` (tách MP3 từ video/voice), `/nen` (nén gọn video gửi Zalo), `/togif` (biến video thành GIF).
5. **Tesseract OCR Tiếng Việt + QR Studio + Đọc Văn Bản TTS**:
   - `/ocr`: Bóc chữ Tiếng Việt + Tiếng Anh từ ảnh chụp tài liệu/slide (tự động tải `vie.traineddata`).
   - `/qr <nội dung>` & `/quetqr`: Tạo ảnh mã QR nét (`segno`) và quét giải mã QR/Barcode từ ảnh (`zbarimg`).
   - `/tts <văn bản>` & `/voice`: Đọc chữ thành file `.mp3` giọng Nữ **Hoài My** / Nam **Nam Minh** (`edge-tts` Neural + tự fallback `gTTS`).
6. **Hẹn giờ tải đêm (`/hen`, `/henmp3`, `/lichhen`) & Rclone Cloud (`/setcloud`)**:
   - Hẹn giờ kéo video tự động (`/hen 02:00 <link>` hoặc `/hen 30m <link>`).
   - Tự đẩy file > 50MB lên Google Drive / OneDrive cá nhân nếu cấu hình `rclone`.
7. **Trạm Giám Sát & Điều Khiển Điện Thoại Từ Xa (`Termux:API`)**:
   - `/phone`: Xem Pin + Nhiệt độ, RAM, Bộ nhớ, Wi-Fi/IP nội bộ, Uptime hệ thống & trạng thái toàn bộ tool.
   - `/clip` & `/setclip`: Đồng bộ Clipboard hai chiều giữa Telegram và điện thoại.
   - `/speak`, `/torch on|off`, `/findphone`: Phát giọng nói ra loa điện thoại, bật đèn Flash, rung 3 nhịp tìm máy để quên trong phòng.

## 🚀 Cài Đặt / Nâng Cấp Lên v4 Trên Termux (1 Lệnh Duy Nhất)

```bash
curl -fsSL https://raw.githubusercontent.com/QTRUNGGG/termux-bot-video/main/install_termux.sh | bash
```
