#!/usr/bin/env python3
"""
Bot Telegram tải Video / Audio / Playlist / Ảnh (Slideshow) tối ưu cho Termux.
Tính năng:
- Tách cấu hình & bảo mật ra bot_video_config.json (tránh đụng config.json của bot khác)
- Tự bắt link kể cả khi Share kèm tiêu đề từ TikTok, YouTube, Facebook, IG, X...
- Chọn chất lượng: Best, 720p, 480p, Nén <50MB, MP3, Ảnh/Slide, Lưu thẳng vào /sdcard/Download, Playlist
- Hàng đợi tải (Queue) giới hạn luồng song song chống tràn RAM Termux
- Thanh tiến độ % realtime + nút Hủy tải trực tiếp trên Telegram
- Gửi video kèm width/height/duration/thumbnail (không méo tỉ lệ) + tự up host tạm nếu >50MB
- Cô lập thư mục tạm theo từng job -> dọn sạch 100% file rác kể cả khi lỗi hoặc hủy
- Quản trị qua Telegram: /status, /update, /cancel, /clean, /myid, gửi trực tiếp cookies.txt
"""

import glob
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import requests
import tools_mod

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT_DIR, "bot_video_config.json")
HISTORY_PATH = os.path.join(ROOT_DIR, "bot_video_history.json")
SCHEDULE_PATH = os.path.join(ROOT_DIR, "bot_video_schedule.json")
PID_PATH = os.path.join(ROOT_DIR, "bot_video.pid")
LOG_PATH = os.path.join(ROOT_DIR, "bot_video.log")

DEFAULT_CONFIG: Dict[str, Any] = {
    "TELE_TOKEN": "",
    "ALLOWED_IDS": [],
    "ADMIN_IDS": [],
    "MAX_CONCURRENT": 2,
    "MAX_PLAYLIST_ITEMS": 10,
    "MAX_PHOTOS": 20,
    "SAVE_DIR": "/sdcard/Download/BotVideo",
    "TMP_DIR": "tmp_bot_video",
    "COOKIES_FILE": "cookies.txt",
    "TG_LIMIT_MB": 49.5,
    "DOWNLOAD_TIMEOUT_SEC": 900,
    "PROGRESS_EDIT_INTERVAL_SEC": 2.5,
    "USE_ARIA2": True,
    "SPONSORBLOCK": False,
    "TTS_VOICE": "vi-VN-HoaiMyNeural",
    "RCLONE_REMOTE": "",
}

URL_REGEX = re.compile(r"https?://[^\s<>\"'\)\]]+", re.IGNORECASE)
PLAYLIST_HINTS = ("list=", "/playlist", "/sets/", "/album/")
PHOTO_HINTS = ("/photo/", "/p/", "/status/", "instagram.com/p/", "x.com/", "twitter.com/")

# 18 lệnh cốt lõi hiển thị gọn trong Menu `/` (toàn bộ 50+ lệnh khác vẫn gõ tay bình thường)
BOT_COMMANDS: List[Dict[str, str]] = [
    {"command": "start", "description": "Hướng dẫn & bật bàn phím 4 ô vuông"},
    {"command": "menu", "description": "Hiện lại bàn phím nút bấm nhanh"},
    {"command": "tai", "description": "Tải nhanh Video tốt nhất"},
    {"command": "mp3", "description": "Tải nhanh Audio MP3 + nhúng ảnh bìa"},
    {"command": "spotify", "description": "Tải nhạc MP3 + bìa gốc từ Spotify"},
    {"command": "tim", "description": "Tìm & chọn Top 5 video YouTube"},
    {"command": "nhac", "description": "Tìm & tải thẳng MP3 theo tên bài"},
    {"command": "luu", "description": "Lưu thẳng vào /sdcard/Download/BotVideo"},
    {"command": "aria", "description": "Kéo file bất kỳ / magnet 16 luồng"},
    {"command": "cat", "description": "Cắt đoạn video (/cat 0:15 0:45 link)"},
    {"command": "gif", "description": "Tạo ảnh động GIF từ link"},
    {"command": "ocr", "description": "Reply ảnh -> bóc chữ Tiếng Việt"},
    {"command": "qr", "description": "Tạo mã QR (/qr nội dung)"},
    {"command": "tts", "description": "Đọc chữ thành giọng nói MP3"},
    {"command": "hen", "description": "Hẹn giờ tải (/hen 02:00 link)"},
    {"command": "files", "description": "Quản lý file đã lưu trong máy"},
    {"command": "phone", "description": "Giám sát Pin, RAM, IP & đồ chơi v4"},
    {"command": "status", "description": "Xem nhanh trạng thái bot"},
]

REPLY_BTN_TIM = "🔍 Tìm YouTube"
REPLY_BTN_NHAC = "🎵 Tải nhạc MP3"
REPLY_BTN_QR = "🔳 Tạo mã QR"
REPLY_BTN_TTS = "🗣 Đọc văn bản"
REPLY_BTN_FILES = "📂 File đã lưu"
REPLY_BTN_HISTORY = "🕘 Lịch sử"
REPLY_BTN_PHONE = "📱 Điện thoại"
REPLY_BTN_STATUS = "📊 Trạng thái"


def build_main_reply_keyboard() -> dict:
    """Bàn phím 4 ô vuông (ReplyKeyboardMarkup) 8 nút gọn cố định dưới khung chat."""
    return {
        "keyboard": [
            [{"text": REPLY_BTN_TIM}, {"text": REPLY_BTN_NHAC}],
            [{"text": REPLY_BTN_QR}, {"text": REPLY_BTN_TTS}],
            [{"text": REPLY_BTN_FILES}, {"text": REPLY_BTN_HISTORY}],
            [{"text": REPLY_BTN_PHONE}, {"text": REPLY_BTN_STATUS}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
        "input_field_placeholder": "Dán link, gửi ảnh/video hoặc bấm nút...",
    }


def build_remove_reply_keyboard() -> dict:
    return {"remove_keyboard": True}


def acquire_single_instance_lock(pid_path: str = PID_PATH) -> None:
    """Chống chạy 2 tiến trình bot_video.py cùng lúc (tránh lỗi 409 Conflict trên Telegram)."""
    my_pid = os.getpid()
    if os.path.exists(pid_path):
        try:
            old_pid = int(open(pid_path, "r", encoding="utf-8").read().strip())
            if old_pid > 0 and old_pid != my_pid and os.path.exists(f"/proc/{old_pid}/cmdline"):
                cmdline = open(f"/proc/{old_pid}/cmdline", "rb").read().decode("utf-8", "ignore")
                if "bot_video.py" in cmdline:
                    print(f"[PID Lock] Dừng tiến trình bot cũ (PID {old_pid}) để tránh trùng lặp...")
                    os.kill(old_pid, signal.SIGTERM)
                    time.sleep(1.2)
        except Exception:
            pass
    try:
        with open(pid_path, "w", encoding="utf-8") as f:
            f.write(f"{my_pid}\n")
    except OSError:
        pass


def trim_log_if_large(log_path: str = LOG_PATH, max_bytes: int = 2 * 1024 * 1024) -> None:
    """Giữ file log gọn nhẹ (tự cắt giữ 200KB cuối nếu vượt quá 2MB)."""
    try:
        if os.path.exists(log_path) and os.path.getsize(log_path) > max_bytes:
            with open(log_path, "rb") as f:
                f.seek(-200 * 1024, os.SEEK_END)
                tail = f.read()
            with open(log_path, "wb") as f:
                f.write(b"--- [Log tu dong cat gon] ---\n" + tail)
    except OSError:
        pass


# ============================ CẤU HÌNH ============================

def _safe_write_json(path: str, data: Any, mode: Optional[int] = 0o600) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
        f.flush()
    os.replace(tmp, path)
    if mode is not None:
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def load_config(config_path: str = CONFIG_PATH) -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception as e:
            print(f"[Cảnh báo] Không đọc được {config_path}: {e}")
    else:
        _safe_write_json(config_path, DEFAULT_CONFIG, mode=0o600)
        print(f"[Khởi tạo] Đã tạo file mẫu {config_path}. Vui lòng điền TELE_TOKEN vào đó.")

    env_token = os.environ.get("BOT_VIDEO_TOKEN", "").strip()
    if env_token:
        cfg["TELE_TOKEN"] = env_token

    cfg["TELE_TOKEN"] = str(cfg.get("TELE_TOKEN") or "").strip()
    cfg["ALLOWED_IDS"] = {int(x) for x in (cfg.get("ALLOWED_IDS") or []) if str(x).lstrip("-").isdigit()}
    cfg["ADMIN_IDS"] = {int(x) for x in (cfg.get("ADMIN_IDS") or []) if str(x).lstrip("-").isdigit()}
    cfg["MAX_CONCURRENT"] = max(1, min(4, int(cfg.get("MAX_CONCURRENT") or 2)))
    cfg["MAX_PLAYLIST_ITEMS"] = max(1, min(50, int(cfg.get("MAX_PLAYLIST_ITEMS") or 10)))
    cfg["MAX_PHOTOS"] = max(1, min(50, int(cfg.get("MAX_PHOTOS") or 20)))
    cfg["TG_LIMIT_MB"] = float(cfg.get("TG_LIMIT_MB") or 49.5)
    cfg["DOWNLOAD_TIMEOUT_SEC"] = max(60, int(cfg.get("DOWNLOAD_TIMEOUT_SEC") or 900))
    cfg["PROGRESS_EDIT_INTERVAL_SEC"] = max(1.0, float(cfg.get("PROGRESS_EDIT_INTERVAL_SEC") or 2.5))
    cfg["USE_ARIA2"] = bool(cfg.get("USE_ARIA2", True))
    cfg["SPONSORBLOCK"] = bool(cfg.get("SPONSORBLOCK", False))
    cfg["TTS_VOICE"] = str(cfg.get("TTS_VOICE") or "vi-VN-HoaiMyNeural").strip()
    cfg["RCLONE_REMOTE"] = str(cfg.get("RCLONE_REMOTE") or "").strip()

    tmp_dir = str(cfg.get("TMP_DIR") or "tmp_bot_video")
    if not os.path.isabs(tmp_dir):
        tmp_dir = os.path.join(ROOT_DIR, tmp_dir)
    cfg["TMP_DIR_ABS"] = tmp_dir

    cookies_file = str(cfg.get("COOKIES_FILE") or "cookies.txt")
    if not os.path.isabs(cookies_file):
        cookies_file = os.path.join(ROOT_DIR, cookies_file)
    cfg["COOKIES_ABS"] = cookies_file
    cfg["_CONFIG_PATH"] = config_path

    return cfg


def save_config_access(cfg: Dict[str, Any]) -> None:
    """Lưu lại quyền truy cập & các tùy chọn bật/tắt v4 vào bot_video_config.json."""
    config_path = cfg.get("_CONFIG_PATH") or CONFIG_PATH
    raw = dict(DEFAULT_CONFIG)
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                raw.update(loaded)
        except Exception:
            pass
    if not raw.get("TELE_TOKEN") and cfg.get("TELE_TOKEN"):
        raw["TELE_TOKEN"] = cfg["TELE_TOKEN"]
    raw["ALLOWED_IDS"] = sorted(cfg["ALLOWED_IDS"])
    raw["ADMIN_IDS"] = sorted(cfg["ADMIN_IDS"])
    for key in ("USE_ARIA2", "SPONSORBLOCK", "TTS_VOICE", "RCLONE_REMOTE"):
        if key in cfg:
            raw[key] = cfg[key]
    _safe_write_json(config_path, raw, mode=0o600)


class HistoryStore:
    """Lưu lịch sử các lượt tải gần nhất vào file JSON an toàn đa luồng."""

    def __init__(self, path: str = HISTORY_PATH, max_items: int = 30):
        self.path = path
        self.max_items = max_items
        self._lock = threading.Lock()
        self._items: List[Dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                self._items = data[-self.max_items:]
        except Exception:
            self._items = []

    def add(self, chat_id: int, mode: str, url: str, title: str = "", size_mb: float = 0.0) -> None:
        entry = {
            "ts": int(time.time()),
            "chat_id": int(chat_id),
            "mode": mode,
            "url": url,
            "title": (title or "")[:120],
            "size_mb": round(float(size_mb), 2),
        }
        with self._lock:
            self._items.append(entry)
            if len(self._items) > self.max_items:
                self._items = self._items[-self.max_items:]
            try:
                _safe_write_json(self.path, self._items, mode=0o600)
            except Exception:
                pass

    def recent(self, chat_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        with self._lock:
            mine = [x for x in self._items if x.get("chat_id") == int(chat_id)]
        return list(reversed(mine[-limit:]))


def parse_timecode(token: str) -> Optional[int]:
    """Chuyển mốc thời gian SS / MM:SS / HH:MM:SS sang tổng số giây."""
    s = (token or "").strip()
    if not s:
        return None
    parts = s.split(":")
    if len(parts) > 3 or any(not p.isdigit() for p in parts):
        return None
    nums = [int(p) for p in parts]
    if len(nums) == 1:
        return nums[0]
    if len(nums) == 2:
        m, sec = nums
        return m * 60 + sec if sec < 60 else None
    h, m, sec = nums
    return h * 3600 + m * 60 + sec if (m < 60 and sec < 60) else None


def format_timecode_hhmmss(seconds: int) -> str:
    h, rem = divmod(max(0, int(seconds)), 3600)
    m, sec = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}"


def srt_to_plain_text(srt_content: str) -> str:
    """Chuyển nội dung .srt/.vtt sang văn bản thuần dễ đọc (lọc timestamp và dòng trùng)."""
    lines_out: List[str] = []
    last_line = ""
    for raw in (srt_content or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.upper().startswith("WEBVTT") or line.startswith(("Kind:", "Language:", "NOTE")):
            continue
        if line.isdigit():
            continue
        if "-->" in line:
            continue
        clean = re.sub(r"<[^>]+>", "", line).strip()
        if not clean or clean == last_line:
            continue
        lines_out.append(clean)
        last_line = clean
    return "\n".join(lines_out)


# ============================ TIỆN ÍCH ============================

def extract_urls(text: str) -> List[str]:
    """Tách toàn bộ URL hợp lệ kể cả khi Share kèm tiêu đề từ TikTok/YouTube/FB."""
    if not text:
        return []
    found = URL_REGEX.findall(text)
    cleaned: List[str] = []
    seen = set()
    for raw in found:
        url = raw.rstrip(".,!?;:\"'`”’>)}]")
        if url and url not in seen:
            seen.add(url)
            cleaned.append(url)
    return cleaned


def is_playlist_url(url: str) -> bool:
    low = url.lower()
    return any(h in low for h in PLAYLIST_HINTS)


def is_photo_hint_url(url: str) -> bool:
    low = url.lower()
    return any(h in low for h in PHOTO_HINTS)


def sanitize_filename(name: str, max_len: int = 80) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name or "media").strip(" .")
    if not name:
        name = "media"
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name


def format_duration(seconds: Optional[float]) -> str:
    if not seconds or seconds <= 0:
        return ""
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def build_progress_bar(percent: float, width: int = 12) -> str:
    p = max(0.0, min(100.0, percent))
    filled = int(round(width * p / 100.0))
    return "█" * filled + "░" * (width - filled)


def parse_progress_line(line: str) -> Optional[Tuple[float, str, str, str]]:
    """Parse dòng tiến độ từ yt-dlp --progress-template hoặc aria2c."""
    if not line.startswith("PROG|"):
        return tools_mod.parse_aria2_progress(line)
    parts = line.split("|")
    if len(parts) < 5:
        return None
    pct_raw = parts[1].strip().replace("%", "")
    try:
        pct = float(pct_raw)
    except ValueError:
        pct = 0.0
    speed = parts[2].strip()
    eta = parts[3].strip()
    total = parts[4].strip()
    for val_name in ("NA", "Unknown", "None"):
        if speed == val_name:
            speed = ""
        if eta == val_name:
            eta = ""
        if total == val_name:
            total = ""
    return pct, speed, eta, total


def get_tool_version(cmd: List[str]) -> Optional[str]:
    if not shutil.which(cmd[0]):
        return None
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            return None
        out = (r.stdout or r.stderr or "").strip().splitlines()
        return out[0][:80] if out else "installed"
    except Exception:
        return None


def get_ffmpeg_dir() -> Optional[str]:
    """Trả về thư mục chứa ffmpeg nếu cả ffmpeg và ffprobe đều chạy được."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return None
    if get_tool_version(["ffmpeg", "-version"]) is None:
        return None
    if get_tool_version(["ffprobe", "-version"]) is None:
        return None
    return os.path.dirname(ff)


def has_working_ffmpeg() -> bool:
    """Kiểm tra ffmpeg + ffprobe vừa có mặt vừa chạy được (tránh lỗi thiếu thư viện .so trên Termux)."""
    return get_ffmpeg_dir() is not None


def get_ffmpeg_diag() -> str:
    ff = shutil.which("ffmpeg")
    if not ff:
        return "❌ Chưa cài"
    try:
        r = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "").strip().splitlines()
            short = err[0][:70] if err else f"exit {r.returncode}"
            return f"❌ Lỗi chạy ({short})"
    except Exception as e:
        return f"❌ Lỗi ({e})"
    if get_tool_version(["ffprobe", "-version"]) is None:
        return "❌ Thiếu/lỗi ffprobe"
    return "✅ Hoạt động"


def get_battery_text() -> str:
    if not shutil.which("termux-battery-status"):
        return "N/A (chưa cài termux-api)"
    try:
        r = subprocess.run(["termux-battery-status"], capture_output=True, text=True, timeout=5)
        d = json.loads(r.stdout or "{}")
        pct = d.get("percentage")
        status = d.get("status", "")
        temp = d.get("temperature")
        if pct is not None:
            extra = f", {temp}°C" if temp is not None else ""
            return f"{pct}% ({status}{extra})"
    except Exception:
        pass
    return "N/A"


def probe_media_info(file_path: str) -> Dict[str, Any]:
    """Lấy width, height, duration bằng ffprobe nếu có."""
    info: Dict[str, Any] = {}
    if not shutil.which("ffprobe") or not os.path.exists(file_path):
        return info
    try:
        r = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-print_format", "json",
                "-show_format", "-show_streams",
                file_path,
            ],
            capture_output=True, text=True, timeout=20,
        )
        if r.returncode != 0:
            return info
        data = json.loads(r.stdout or "{}")
        dur = (data.get("format") or {}).get("duration")
        if dur:
            info["duration"] = int(round(float(dur)))
        for st in data.get("streams") or []:
            if st.get("codec_type") == "video":
                w = st.get("width")
                h = st.get("height")
                # Kiểm tra rotation metadata (video dọc quay bằng điện thoại)
                rot = 0
                tags = st.get("tags") or {}
                if "rotate" in tags:
                    try:
                        rot = int(tags["rotate"])
                    except ValueError:
                        pass
                for sd in st.get("side_data_list") or []:
                    if "rotation" in sd:
                        try:
                            rot = int(sd["rotation"])
                        except ValueError:
                            pass
                if w and h:
                    if abs(rot) in (90, 270):
                        w, h = h, w
                    info["width"] = int(w)
                    info["height"] = int(h)
                break
    except Exception:
        pass
    return info


def prepare_thumbnail(job_dir: str, file_path: str) -> Optional[str]:
    """Tìm và tối ưu thumbnail (JPEG <= 320px, < 200KB theo chuẩn Telegram)."""
    candidates = []
    base_no_ext = os.path.splitext(file_path)[0]
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        p = base_no_ext + ext
        if os.path.exists(p):
            candidates.append(p)
    if not candidates:
        for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
            candidates.extend(glob.glob(os.path.join(job_dir, ext)))
    if not candidates:
        return None

    src = candidates[0]
    out_jpg = os.path.join(job_dir, "_tg_thumb.jpg")
    if shutil.which("ffmpeg"):
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-i", src,
                    "-vf", "scale='min(320,iw)':'min(320,ih)':force_original_aspect_ratio=decrease",
                    "-q:v", "5",
                    out_jpg,
                ],
                capture_output=True, timeout=20,
            )
            if os.path.exists(out_jpg) and os.path.getsize(out_jpg) < 200 * 1024:
                return out_jpg
        except Exception:
            pass

    if src.lower().endswith((".jpg", ".jpeg")) and os.path.getsize(src) < 200 * 1024:
        return src
    return None


def read_ytdlp_metadata(job_dir: str, file_path: str) -> Dict[str, Any]:
    """Đọc metadata từ file .info.json do yt-dlp sinh ra."""
    base_no_ext = os.path.splitext(file_path)[0]
    info_path = base_no_ext + ".info.json"
    if not os.path.exists(info_path):
        jsons = glob.glob(os.path.join(job_dir, "*.info.json"))
        info_path = jsons[0] if jsons else ""
    if not info_path or not os.path.exists(info_path):
        return {}
    try:
        with open(info_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def cleanup_stale_tmp(tmp_dir: str, skip_prefixes: Tuple[str, ...] = ()) -> Tuple[int, float]:
    """Xóa sạch các thư mục/file tạm cũ còn sót lại (bỏ qua các job đang chạy)."""
    os.makedirs(tmp_dir, exist_ok=True)
    removed = 0
    freed_bytes = 0
    for entry in os.scandir(tmp_dir):
        if skip_prefixes and entry.name.startswith(skip_prefixes):
            continue
        try:
            if entry.is_dir(follow_symlinks=False):
                for root, _, files in os.walk(entry.path):
                    for fn in files:
                        try:
                            freed_bytes += os.path.getsize(os.path.join(root, fn))
                        except OSError:
                            pass
                shutil.rmtree(entry.path, ignore_errors=True)
                removed += 1
            else:
                freed_bytes += entry.stat().st_size
                os.remove(entry.path)
                removed += 1
        except OSError:
            pass
    # Dọn cả file tmp_* kiểu cũ nằm ở ROOT_DIR nếu còn sót
    for old in glob.glob(os.path.join(ROOT_DIR, "tmp_*")):
        if os.path.isfile(old):
            try:
                freed_bytes += os.path.getsize(old)
                os.remove(old)
                removed += 1
            except OSError:
                pass
    return removed, freed_bytes / (1024 * 1024)


# ============================ UPLOAD HOST TẠM ============================

def upload_temp_host(file_path: str) -> Tuple[Optional[str], Optional[str]]:
    """Upload file > 50MB lên host lưu trữ tạm bằng curl (không tốn RAM)."""
    # 1. Litterbox (tối đa 1 GB, lưu 72 giờ)
    try:
        r = subprocess.run(
            [
                "curl", "-sS", "-m", "600",
                "-F", "reqtype=fileupload",
                "-F", "time=72h",
                "-F", f"fileToUpload=@{file_path}",
                "https://litterbox.catbox.moe/resources/internals/api.php",
            ],
            capture_output=True, text=True, timeout=620,
        )
        link = (r.stdout or "").strip()
        if link.startswith(("http://", "https://")):
            return link, "Litterbox (tự xóa sau 72 giờ)"
    except Exception:
        pass

    # 2. Gofile
    try:
        r = subprocess.run(
            [
                "curl", "-sS", "-m", "600",
                "-F", f"file=@{file_path}",
                "https://upload.gofile.io/uploadfile",
            ],
            capture_output=True, text=True, timeout=620,
        )
        d = json.loads(r.stdout or "{}")
        link = (d.get("data") or {}).get("downloadPage")
        if link:
            return link, "Gofile"
    except Exception:
        pass

    # 3. tmpfiles.org
    try:
        r = subprocess.run(
            [
                "curl", "-sS", "-m", "600",
                "-F", f"file=@{file_path}",
                "https://tmpfiles.org/api/v1/upload",
            ],
            capture_output=True, text=True, timeout=620,
        )
        d = json.loads(r.stdout or "{}")
        link = (d.get("data") or {}).get("url")
        if link:
            return link, "tmpfiles.org (tự xóa sau 60 phút)"
    except Exception:
        pass

    return None, None


# ============================ TELEGRAM API ============================

class TelegramClient:
    def __init__(self, token: str):
        self.token = token
        self.base = f"https://api.telegram.org/bot{token}"

    def _post(self, method: str, json_data: Optional[dict] = None, data: Optional[dict] = None,
              files: Optional[dict] = None, timeout: int = 20) -> Optional[dict]:
        try:
            r = requests.post(
                f"{self.base}/{method}",
                json=json_data,
                data=data,
                files=files,
                timeout=timeout,
            )
            return r.json()
        except Exception as e:
            print(f"[TG {method}] Lỗi: {e}")
            return None

    def send_text(self, chat_id: int, text: str, reply_markup: Optional[dict] = None,
                  disable_preview: bool = True) -> Optional[int]:
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4096],
            "disable_web_page_preview": disable_preview,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        res = self._post("sendMessage", json_data=payload, timeout=15)
        if res and res.get("ok"):
            return (res.get("result") or {}).get("message_id")
        return None

    def edit_text(self, chat_id: int, msg_id: Optional[int], text: str,
                  reply_markup: Optional[dict] = None) -> bool:
        if not msg_id:
            return False
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": msg_id,
            "text": text[:4096],
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        res = self._post("editMessageText", json_data=payload, timeout=15)
        return bool(res and res.get("ok"))

    def delete_message(self, chat_id: int, msg_id: Optional[int]) -> None:
        if not msg_id:
            return
        self._post("deleteMessage", json_data={"chat_id": chat_id, "message_id": msg_id}, timeout=10)

    def answer_callback(self, cb_id: str, text: str = "") -> None:
        payload: Dict[str, Any] = {"callback_query_id": cb_id}
        if text:
            payload["text"] = text[:200]
        self._post("answerCallbackQuery", json_data=payload, timeout=10)

    def send_action(self, chat_id: int, action: str) -> None:
        self._post("sendChatAction", json_data={"chat_id": chat_id, "action": action}, timeout=8)

    def send_video(self, chat_id: int, file_path: str, caption: str = "",
                   width: Optional[int] = None, height: Optional[int] = None,
                   duration: Optional[int] = None, thumb_path: Optional[str] = None) -> Tuple[bool, str]:
        data: Dict[str, Any] = {"chat_id": chat_id, "supports_streaming": "true"}
        if caption:
            data["caption"] = caption[:1024]
        if width and height:
            data["width"] = width
            data["height"] = height
        if duration:
            data["duration"] = duration

        files_to_close = []
        try:
            vf = open(file_path, "rb")
            files_to_close.append(vf)
            files: Dict[str, Any] = {"video": vf}
            if thumb_path and os.path.exists(thumb_path):
                tf = open(thumb_path, "rb")
                files_to_close.append(tf)
                files["thumbnail"] = ("thumb.jpg", tf, "image/jpeg")
            r = requests.post(f"{self.base}/sendVideo", data=data, files=files, timeout=360)
            if r.ok:
                return True, ""
            return False, r.text[:200]
        except Exception as e:
            return False, str(e)
        finally:
            for f in files_to_close:
                try:
                    f.close()
                except Exception:
                    pass

    def send_audio(self, chat_id: int, file_path: str, caption: str = "",
                   title: str = "", performer: str = "",
                   duration: Optional[int] = None, thumb_path: Optional[str] = None) -> Tuple[bool, str]:
        data: Dict[str, Any] = {"chat_id": chat_id}
        if caption:
            data["caption"] = caption[:1024]
        if title:
            data["title"] = title[:128]
        if performer:
            data["performer"] = performer[:128]
        if duration:
            data["duration"] = duration

        files_to_close = []
        try:
            af = open(file_path, "rb")
            files_to_close.append(af)
            files: Dict[str, Any] = {"audio": af}
            if thumb_path and os.path.exists(thumb_path):
                tf = open(thumb_path, "rb")
                files_to_close.append(tf)
                files["thumbnail"] = ("thumb.jpg", tf, "image/jpeg")
            r = requests.post(f"{self.base}/sendAudio", data=data, files=files, timeout=360)
            if r.ok:
                return True, ""
            return False, r.text[:200]
        except Exception as e:
            return False, str(e)
        finally:
            for f in files_to_close:
                try:
                    f.close()
                except Exception:
                    pass

    def send_photo_group(self, chat_id: int, image_paths: List[str], caption: str = "") -> Tuple[bool, str]:
        """Gửi tối đa 10 ảnh/lần qua sendMediaGroup."""
        if not image_paths:
            return False, "Không có ảnh"
        if len(image_paths) == 1:
            try:
                data: Dict[str, Any] = {"chat_id": chat_id}
                if caption:
                    data["caption"] = caption[:1024]
                with open(image_paths[0], "rb") as f:
                    r = requests.post(f"{self.base}/sendPhoto", data=data, files={"photo": f}, timeout=120)
                return (True, "") if r.ok else (False, r.text[:200])
            except Exception as e:
                return False, str(e)

        files_to_close = []
        try:
            media = []
            files: Dict[str, Any] = {}
            for idx, img in enumerate(image_paths[:10]):
                key = f"photo{idx}"
                f = open(img, "rb")
                files_to_close.append(f)
                files[key] = f
                item: Dict[str, Any] = {"type": "photo", "media": f"attach://{key}"}
                if idx == 0 and caption:
                    item["caption"] = caption[:1024]
                media.append(item)
            r = requests.post(
                f"{self.base}/sendMediaGroup",
                data={"chat_id": chat_id, "media": json.dumps(media)},
                files=files,
                timeout=180,
            )
            return (True, "") if r.ok else (False, r.text[:200])
        except Exception as e:
            return False, str(e)
        finally:
            for f in files_to_close:
                try:
                    f.close()
                except Exception:
                    pass

    def set_my_commands(self, commands: List[Dict[str, str]]) -> bool:
        res = self._post("setMyCommands", json_data={"commands": commands}, timeout=15)
        return bool(res and res.get("ok"))

    def send_animation(self, chat_id: int, file_path: str, caption: str = "",
                       width: Optional[int] = None, height: Optional[int] = None,
                       duration: Optional[int] = None) -> Tuple[bool, str]:
        data: Dict[str, Any] = {"chat_id": chat_id}
        if caption:
            data["caption"] = caption[:1024]
        if width and height:
            data["width"] = width
            data["height"] = height
        if duration:
            data["duration"] = duration
        try:
            with open(file_path, "rb") as f:
                r = requests.post(f"{self.base}/sendAnimation", data=data, files={"animation": f}, timeout=240)
            return (True, "") if r.ok else (False, r.text[:200])
        except Exception as e:
            return False, str(e)

    def send_document(self, chat_id: int, file_path: str, caption: str = "") -> Tuple[bool, str]:
        data: Dict[str, Any] = {"chat_id": chat_id}
        if caption:
            data["caption"] = caption[:1024]
        try:
            with open(file_path, "rb") as f:
                r = requests.post(f"{self.base}/sendDocument", data=data, files={"document": f}, timeout=240)
            return (True, "") if r.ok else (False, r.text[:200])
        except Exception as e:
            return False, str(e)

    def download_tg_file(self, file_id: str, dest_path: str) -> Tuple[bool, str]:
        res = self._post("getFile", json_data={"file_id": file_id}, timeout=15)
        if not res or not res.get("ok"):
            return False, "Không lấy được thông tin file từ Telegram"
        file_path = (res.get("result") or {}).get("file_path")
        if not file_path:
            return False, "Thiếu file_path"
        url = f"https://api.telegram.org/file/bot{self.token}/{file_path}"
        try:
            r = requests.get(url, timeout=60)
            r.raise_for_status()
            tmp = dest_path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(r.content)
            os.replace(tmp, dest_path)
            try:
                os.chmod(dest_path, 0o600)
            except OSError:
                pass
            return True, ""
        except Exception as e:
            return False, str(e)


# ============================ QUẢN LÝ TẢI & HÀNG ĐỢI ============================

MODE_LABELS = {
    "best": "🎬 Video (Tốt nhất)",
    "720": "📱 Video 720p",
    "480": "⚡ Video 480p",
    "small": "📦 Video <50MB",
    "mp3": "🎵 Audio (MP3)",
    "save_best": "💾 Lưu máy (Video)",
    "save_mp3": "💾 Lưu máy (MP3)",
    "photo": "🖼 Ảnh / Slideshow",
    "pl_vid": "📋 Playlist (Video)",
    "pl_mp3": "📋 Playlist (MP3)",
    "clip": "✂️ Cắt đoạn video",
    "gif": "🎞 Tạo ảnh động GIF",
    "sub": "📝 Tải phụ đề",
    "thumb": "🖼 Ảnh bìa gốc HD",
    "spotify": "🟢 Nhạc Spotify (MP3 + Ảnh bìa)",
    "aria": "🚀 Kéo file 16 luồng (aria2c)",
    "aria_save": "🚀 Kéo file 16 luồng → Lưu máy",
    "fx_bass": "🔊 Audio FX: Bass Boost",
    "fx_slowed": "🌙 Audio FX: Slowed + Reverb",
    "fx_nightcore": "⚡ Audio FX: Nightcore",
    "fx_8d": "🎧 Audio FX: Vòm xoay 8D",
    "fx_ringtone": "🔔 Nhạc chuông 30s (Fade)",
    "tg_tomp3": "🎵 Tách nhạc MP3 từ file chat",
    "tg_compress": "📉 Nén nhẹ video trong chat",
    "tg_togif": "🎞 Đổi video trong chat sang GIF",
}


def build_ytdlp_format(mode: str, has_ffmpeg: Optional[bool] = None) -> Tuple[bool, List[str]]:
    """Trả về (is_audio, extra_args) tương ứng với mode. Tự hạ về luồng gốc nếu thiếu ffmpeg."""
    if has_ffmpeg is None:
        has_ffmpeg = has_working_ffmpeg()

    if mode in ("mp3", "save_mp3", "pl_mp3"):
        if has_ffmpeg:
            return True, ["-x", "--audio-format", "mp3", "--audio-quality", "0"]
        # Không có ffmpeg: tải luồng âm thanh m4a gốc (Telegram & Android phát trực tiếp được)
        return True, ["-f", "ba[ext=m4a]/ba[ext=mp3]/ba/b"]

    if not has_ffmpeg:
        # Không có ffmpeg: chỉ chọn luồng đơn đã ghép sẵn video+audio
        if mode == "480":
            return False, ["-f", "b[height<=480][ext=mp4]/b[height<=480]/b[ext=mp4]/b"]
        if mode == "small":
            return False, ["-f", "b[filesize<48M][ext=mp4]/b[height<=480][ext=mp4]/b[ext=mp4]/b"]
        if mode == "720":
            return False, ["-f", "b[height<=720][ext=mp4]/b[ext=mp4]/b"]
        return False, ["-f", "b[ext=mp4]/b"]

    if mode == "720":
        return False, [
            "-f", "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/b",
            "--merge-output-format", "mp4",
        ]
    if mode == "480":
        return False, [
            "-f", "bv*[height<=480][ext=mp4]+ba[ext=m4a]/bv*[height<=480]+ba/b[height<=480]/b",
            "--merge-output-format", "mp4",
        ]
    if mode == "small":
        return False, [
            "-f",
            "bv*[filesize<42M][ext=mp4]+ba[filesize<7M][ext=m4a]"
            "/b[filesize<48M][ext=mp4]"
            "/bv*[height<=480]+ba/b[height<=480]/b",
            "--merge-output-format", "mp4",
        ]
    # best / save_best / pl_vid
    return False, [
        "-f", "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b[ext=mp4]/b",
        "--merge-output-format", "mp4",
    ]


class DownloadJob:
    def __init__(self, job_id: str, chat_id: int, msg_id: Optional[int], url: str, mode: str,
                 extra: Optional[Dict[str, Any]] = None):
        self.job_id = job_id
        self.chat_id = chat_id
        self.msg_id = msg_id
        self.url = url
        self.mode = mode
        self.extra = extra or {}
        self.state = "queued"
        self.cancelled = False
        self.proc: Optional[subprocess.Popen] = None
        self.created_at = time.time()
        self._lock = threading.Lock()

    def set_proc(self, proc: Optional[subprocess.Popen]) -> None:
        with self._lock:
            self.proc = proc

    def cancel(self) -> None:
        with self._lock:
            self.cancelled = True
            proc = self.proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            except Exception:
                pass


class DownloadManager:
    def __init__(self, cfg: Dict[str, Any], tg: TelegramClient, history: Optional[HistoryStore] = None):
        self.cfg = cfg
        self.tg = tg
        self.history = history
        self._queue: "queue.Queue[DownloadJob]" = queue.Queue()
        self._jobs: Dict[str, DownloadJob] = {}
        self._lock = threading.Lock()
        self._counter = 0
        self._stop_event = threading.Event()
        self._workers: List[threading.Thread] = []

        os.makedirs(self.cfg["TMP_DIR_ABS"], exist_ok=True)
        for i in range(self.cfg["MAX_CONCURRENT"]):
            t = threading.Thread(target=self._worker_loop, name=f"dl-{i+1}", daemon=True)
            t.start()
            self._workers.append(t)

    def _cancel_markup(self, job_id: str) -> dict:
        return {"inline_keyboard": [[{"text": "🛑 Hủy tải", "callback_data": f"cancel:{job_id}"}]]}

    def enqueue(self, chat_id: int, url: str, mode: str, msg_id: Optional[int] = None,
                extra: Optional[Dict[str, Any]] = None) -> DownloadJob:
        with self._lock:
            self._counter += 1
            job_id = f"{int(time.time()) % 100000}_{self._counter}"
            active_count = sum(1 for j in self._jobs.values() if j.state == "running")
            queued_count = sum(1 for j in self._jobs.values() if j.state == "queued")
            busy_count = active_count + queued_count

        label = MODE_LABELS.get(mode, mode)
        if busy_count >= self.cfg["MAX_CONCURRENT"]:
            pos = busy_count - self.cfg["MAX_CONCURRENT"] + 1
            status_text = f"🕒 Đang xếp hàng (#{pos}) • {label}"
        else:
            status_text = f"⏳ Đang chuẩn bị • {label}..."

        if msg_id:
            self.tg.edit_text(chat_id, msg_id, status_text, reply_markup=self._cancel_markup(job_id))
        else:
            msg_id = self.tg.send_text(chat_id, status_text, reply_markup=self._cancel_markup(job_id))

        job = DownloadJob(job_id, chat_id, msg_id, url, mode, extra=extra)
        with self._lock:
            self._jobs[job_id] = job
        self._queue.put(job)
        return job

    def active_job_prefixes(self) -> Tuple[str, ...]:
        with self._lock:
            return tuple(f"job_{jid}" for jid in self._jobs)

    def cancel_job(self, job_id: str, chat_id: Optional[int] = None) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            return False
        if chat_id is not None and job.chat_id != chat_id:
            return False
        job.cancel()
        self.tg.edit_text(job.chat_id, job.msg_id, "🛑 Đã hủy tác vụ tải.", reply_markup={"inline_keyboard": []})
        return True

    def cancel_all_for_chat(self, chat_id: int) -> int:
        with self._lock:
            targets = [j for j in self._jobs.values() if j.chat_id == chat_id and not j.cancelled]
        for job in targets:
            job.cancel()
            self.tg.edit_text(job.chat_id, job.msg_id, "🛑 Đã hủy tác vụ tải.", reply_markup={"inline_keyboard": []})
        return len(targets)

    def get_stats(self) -> Tuple[int, int]:
        with self._lock:
            running = sum(1 for j in self._jobs.values() if j.state == "running")
            queued = sum(1 for j in self._jobs.values() if j.state == "queued")
        return running, queued

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            for job in list(self._jobs.values()):
                job.cancel()

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                job = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue

            if job.cancelled:
                with self._lock:
                    self._jobs.pop(job.job_id, None)
                self._queue.task_done()
                continue

            job.state = "running"
            try:
                if job.mode == "photo":
                    self._run_photo_job(job)
                elif job.mode in ("pl_vid", "pl_mp3"):
                    self._run_playlist_job(job)
                elif job.mode == "clip":
                    self._run_clip_job(job)
                elif job.mode == "gif":
                    self._run_gif_job(job)
                elif job.mode == "sub":
                    self._run_sub_job(job)
                elif job.mode == "thumb":
                    self._run_thumb_job(job)
                elif job.mode == "spotify":
                    self._run_spotify_job(job)
                elif job.mode in ("aria", "aria_save"):
                    self._run_aria2_job(job)
                elif job.mode.startswith("fx_"):
                    self._run_audio_fx_job(job)
                elif job.mode.startswith("tg_"):
                    self._run_tg_media_job(job)
                else:
                    self._run_single_media_job(job)
            except Exception as e:
                if not job.cancelled:
                    self.tg.edit_text(
                        job.chat_id, job.msg_id,
                        f"❌ Lỗi xử lý: {e}",
                        reply_markup={"inline_keyboard": []},
                    )
            finally:
                job.set_proc(None)
                with self._lock:
                    self._jobs.pop(job.job_id, None)
                self._queue.task_done()

    def _cookies_args(self) -> List[str]:
        cpath = self.cfg["COOKIES_ABS"]
        if os.path.exists(cpath) and os.path.getsize(cpath) > 0:
            return ["--cookies", cpath]
        return []

    def _ffmpeg_args(self) -> List[str]:
        fdir = get_ffmpeg_dir()
        return ["--ffmpeg-location", fdir] if fdir else []

    def _save_to_device(self, job: DownloadJob, file_path: str, title: str = "") -> None:
        save_dir = self.cfg["SAVE_DIR"]
        try:
            os.makedirs(save_dir, exist_ok=True)
        except OSError as e:
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                f"❌ Không tạo được thư mục {save_dir}: {e}\n"
                "💡 Chạy lệnh `termux-setup-storage` trong Termux rồi thử lại.",
                reply_markup={"inline_keyboard": []},
            )
            return

        ext = os.path.splitext(file_path)[1] or ".mp4"
        base_name = sanitize_filename(title or os.path.splitext(os.path.basename(file_path))[0])
        dest = os.path.join(save_dir, f"{base_name}{ext}")
        if os.path.exists(dest):
            dest = os.path.join(save_dir, f"{base_name}_{int(time.time()) % 10000}{ext}")

        shutil.move(file_path, dest)
        size_mb = os.path.getsize(dest) / (1024 * 1024)

        # Quét lại thư viện ảnh/video Android để hiện ngay trong Gallery
        if shutil.which("termux-media-scan"):
            try:
                subprocess.run(["termux-media-scan", dest], capture_output=True, timeout=15)
            except Exception:
                pass

        self.tg.edit_text(
            job.chat_id, job.msg_id,
            f"✅ Đã lưu vào máy ({size_mb:.1f} MB)!\n"
            f"📂 Đường dẫn:\n{dest}",
            reply_markup={"inline_keyboard": []},
        )

    def _deliver_file(self, job: DownloadJob, job_dir: str, file_path: str,
                      is_audio: bool, save_only: bool, prefix: str = "") -> bool:
        meta = read_ytdlp_metadata(job_dir, file_path)
        title = str(meta.get("title") or "").strip()
        uploader = str(meta.get("artist") or meta.get("uploader") or meta.get("channel") or "").strip()

        if save_only:
            self._save_to_device(job, file_path, title=title)
            if self.history:
                self.history.add(job.chat_id, job.mode, meta.get("webpage_url") or job.url, title=title, size_mb=0.0)
            return True

        size_mb = os.path.getsize(file_path) / (1024 * 1024)
        dur = meta.get("duration")
        width = meta.get("width")
        height = meta.get("height")

        if not is_audio and (not width or not height or not dur):
            probed = probe_media_info(file_path)
            width = probed.get("width") or width
            height = probed.get("height") or height
            dur = probed.get("duration") or dur
        elif is_audio and not dur:
            probed = probe_media_info(file_path)
            dur = probed.get("duration") or dur

        dur_int = int(round(float(dur))) if dur else None
        thumb = prepare_thumbnail(job_dir, file_path)

        caption_parts = []
        if prefix:
            caption_parts.append(prefix)
        if title:
            caption_parts.append(f"📌 {title[:180]}")
        meta_line = []
        if uploader:
            meta_line.append(uploader[:50])
        if dur_int:
            meta_line.append(format_duration(dur_int))
        meta_line.append(f"{size_mb:.1f} MB")
        caption_parts.append(" • ".join(meta_line))
        caption = "\n".join(caption_parts)

        if size_mb <= self.cfg["TG_LIMIT_MB"]:
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                f"📤 Đang gửi lên Telegram ({size_mb:.1f} MB)...",
                reply_markup={"inline_keyboard": []},
            )
            self.tg.send_action(job.chat_id, "upload_audio" if is_audio else "upload_video")
            if is_audio:
                ok, err = self.tg.send_audio(
                    job.chat_id, file_path, caption=caption,
                    title=title, performer=uploader, duration=dur_int, thumb_path=thumb,
                )
            else:
                ok, err = self.tg.send_video(
                    job.chat_id, file_path, caption=caption,
                    width=int(width) if width else None,
                    height=int(height) if height else None,
                    duration=dur_int, thumb_path=thumb,
                )
            if ok:
                if self.history:
                    self.history.add(job.chat_id, job.mode, meta.get("webpage_url") or job.url, title=title, size_mb=size_mb)
                return True
            self.tg.send_text(job.chat_id, f"❌ Gửi Telegram lỗi: {err}")
            return False

        # File > TG_LIMIT_MB -> Ưu tiên Rclone Cloud cá nhân (nếu có), sau đó tới host tạm
        link, nguon = None, None
        rclone_dest = self.cfg.get("RCLONE_REMOTE", "").strip()
        if rclone_dest and tools_mod.has_rclone():
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                f"☁️ File nặng {size_mb:.1f} MB (>50 MB), đang đẩy lên Rclone Cloud ({rclone_dest})...",
                reply_markup={"inline_keyboard": []},
            )
            link, nguon = tools_mod.upload_rclone_cloud(file_path, rclone_dest)

        if not link:
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                f"☁️ File nặng {size_mb:.1f} MB (>50 MB), đang tải lên host tạm...",
                reply_markup={"inline_keyboard": []},
            )
            link, nguon = upload_temp_host(file_path)

        if link:
            self.tg.send_text(
                job.chat_id,
                f"✅ Tải xong ({size_mb:.1f} MB)!\n"
                f"{('📌 ' + title[:150] + chr(10)) if title else ''}"
                f"🔗 Link tải: {link}\n"
                f"☁️ Nguồn: {nguon}",
                disable_preview=False,
            )
            if self.history:
                self.history.add(job.chat_id, job.mode, meta.get("webpage_url") or job.url, title=title, size_mb=size_mb)
            return True

        # Fallback cuối: lưu vào máy để không phí công tải
        self.tg.send_text(
            job.chat_id,
            f"⚠️ Host tạm đều lỗi ({size_mb:.1f} MB). Mình lưu tạm vào máy cho bạn nhé...",
        )
        self._save_to_device(job, file_path, title=title)
        return True

    def _run_ytdlp_with_progress(self, job: DownloadJob, cmd: List[str], header: str) -> Tuple[int, List[str], List[str]]:
        """Chạy yt-dlp qua Popen, cập nhật thanh tiến độ realtime và hỗ trợ hủy."""
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        job.set_proc(proc)

        output_lines: List[str] = []
        filepath_lines: List[str] = []
        last_edit = 0.0
        interval = self.cfg["PROGRESS_EDIT_INTERVAL_SEC"]
        deadline = time.time() + self.cfg["DOWNLOAD_TIMEOUT_SEC"]

        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if job.cancelled:
                break
            if time.time() > deadline:
                job.cancel()
                return -2, filepath_lines, ["Quá thời gian tải cho phép"]

            line = raw_line.strip()
            if not line:
                continue

            if line.startswith("FILE|"):
                fp = line[5:].strip()
                if fp:
                    filepath_lines.append(fp)
                continue

            prog = parse_progress_line(line)
            if prog is not None:
                now = time.time()
                if now - last_edit >= interval:
                    pct, speed, eta, total = prog
                    bar = build_progress_bar(pct)
                    details = [f"{pct:.1f}%"]
                    if total:
                        details.append(total)
                    if speed:
                        details.append(speed)
                    if eta:
                        details.append(f"ETA {eta}")
                    msg = f"{header}\n[{bar}] {' • '.join(details)}"
                    self.tg.edit_text(job.chat_id, job.msg_id, msg, reply_markup=self._cancel_markup(job.job_id))
                    last_edit = now
                continue

            if line.startswith(("[Merger]", "[ExtractAudio]", "[SponsorBlock]", "[EmbedThumbnail]")):
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    f"{header}\n⚙️ Đang hậu kỳ bằng ffmpeg...",
                    reply_markup=self._cancel_markup(job.job_id),
                )
            output_lines.append(line)

        if job.cancelled:
            return -1, filepath_lines, output_lines

        rc = proc.wait()
        return rc, filepath_lines, output_lines

    def _run_single_media_job(self, job: DownloadJob) -> None:
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        label = MODE_LABELS.get(job.mode, job.mode)
        ff_ok = has_working_ffmpeg()
        is_audio, fmt_args = build_ytdlp_format(job.mode, has_ffmpeg=ff_ok)
        save_only = job.mode in ("save_best", "save_mp3")

        extra_post: List[str] = []
        if ff_ok:
            if is_audio:
                extra_post.extend(["--embed-metadata", "--embed-thumbnail", "--convert-thumbnails", "jpg"])
            if self.cfg.get("SPONSORBLOCK"):
                extra_post.extend(["--sponsorblock-remove", "sponsor,selfpromo"])

        aria_args = tools_mod.build_turbo_ytdlp_args(self.cfg)
        turbo_tag = " ⚡8x" if aria_args else ""

        try:
            out_tpl = os.path.join(job_dir, "%(id)s.%(ext)s")
            cmd = [
                "yt-dlp",
                "--no-playlist",
                "--newline",
                "--no-warnings",
                "--write-info-json",
                "--write-thumbnail",
                "--progress-template",
                "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                "--print", "after_move:FILE|%(filepath)s",
                *self._cookies_args(),
                *self._ffmpeg_args(),
                *aria_args,
                *extra_post,
                *fmt_args,
                "-o", out_tpl,
                job.url,
            ]

            self.tg.edit_text(
                job.chat_id, job.msg_id,
                f"⏳ Đang tải • {label}{turbo_tag}...",
                reply_markup=self._cancel_markup(job.job_id),
            )
            rc, filepaths, logs = self._run_ytdlp_with_progress(job, cmd, f"⏳ {label}{turbo_tag}")

            if job.cancelled or rc == -1:
                return
            if rc == -2:
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    f"❌ Quá thời gian tải ({self.cfg['DOWNLOAD_TIMEOUT_SEC'] // 60} phút).",
                    reply_markup={"inline_keyboard": []},
                )
                return
            if rc != 0:
                err_lines = [l for l in logs if "ERROR:" in l] or logs[-2:]
                err_msg = "\n".join(err_lines)[-400:] if err_lines else "Không rõ lỗi"
                # Gợi ý dùng chế độ Ảnh nếu là bài đăng ảnh TikTok/IG
                hint = ""
                if is_photo_hint_url(job.url) or "photo" in err_msg.lower() or "no video" in err_msg.lower():
                    hint = "\n💡 Link này có vẻ là bài ảnh/slideshow — thử bấm 🖼 Ảnh / Slideshow hoặc dùng `/anh <link>` nhé!"
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    f"❌ Tải thất bại:\n{err_msg}{hint}",
                    reply_markup={"inline_keyboard": []},
                )
                return

            file_path = filepaths[-1] if filepaths else None
            if not file_path or not os.path.exists(file_path):
                # Dự phòng tìm file media trong job_dir
                exts = (".mp3", ".m4a", ".opus") if is_audio else (".mp4", ".mkv", ".webm", ".mov")
                media_files = [
                    os.path.join(job_dir, f) for f in os.listdir(job_dir)
                    if f.lower().endswith(exts)
                ]
                file_path = media_files[0] if media_files else None

            if not file_path or not os.path.exists(file_path):
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    "❌ Không tìm thấy file sau khi tải.",
                    reply_markup={"inline_keyboard": []},
                )
                return

            ok = self._deliver_file(job, job_dir, file_path, is_audio=is_audio, save_only=save_only)
            if ok and not save_only:
                self.tg.delete_message(job.chat_id, job.msg_id)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_playlist_job(self, job: DownloadJob) -> None:
        max_items = self.cfg["MAX_PLAYLIST_ITEMS"]
        is_audio = (job.mode == "pl_mp3")
        label = MODE_LABELS.get(job.mode, job.mode)

        self.tg.edit_text(
            job.chat_id, job.msg_id,
            f"📋 Đang đọc danh sách {label} (tối đa {max_items} mục)...",
            reply_markup=self._cancel_markup(job.job_id),
        )
        try:
            r = subprocess.run(
                [
                    "yt-dlp", "--flat-playlist", "--dump-single-json",
                    "--playlist-end", str(max_items),
                    *self._cookies_args(),
                    job.url,
                ],
                capture_output=True, text=True, timeout=60,
            )
            if r.returncode != 0:
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    f"❌ Không đọc được playlist:\n{(r.stderr or r.stdout)[-300:]}",
                    reply_markup={"inline_keyboard": []},
                )
                return
            pl_data = json.loads(r.stdout or "{}")
            entries = pl_data.get("entries") or []
            urls = []
            for e in entries[:max_items]:
                if not isinstance(e, dict):
                    continue
                u = e.get("webpage_url") or e.get("url")
                if u and not u.startswith("http") and e.get("ie_key", "").lower() == "youtube":
                    u = f"https://www.youtube.com/watch?v={u}"
                if u and u.startswith("http"):
                    urls.append(u)
            if not urls:
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    "❌ Không tìm thấy video nào trong playlist.",
                    reply_markup={"inline_keyboard": []},
                )
                return
        except Exception as e:
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                f"❌ Lỗi đọc playlist: {e}",
                reply_markup={"inline_keyboard": []},
            )
            return

        total = len(urls)
        ok_count = 0
        _, fmt_args = build_ytdlp_format("mp3" if is_audio else "720")

        for idx, item_url in enumerate(urls, 1):
            if job.cancelled:
                return
            item_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}_{idx}")
            os.makedirs(item_dir, exist_ok=True)
            try:
                header = f"📋 Playlist {idx}/{total} ({'MP3' if is_audio else '720p'})"
                self.tg.edit_text(job.chat_id, job.msg_id, f"⏳ {header}...", reply_markup=self._cancel_markup(job.job_id))
                out_tpl = os.path.join(item_dir, "%(id)s.%(ext)s")
                cmd = [
                    "yt-dlp", "--no-playlist", "--newline", "--no-warnings",
                    "--write-info-json", "--write-thumbnail",
                    "--progress-template",
                    "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                    "--print", "after_move:FILE|%(filepath)s",
                    *self._cookies_args(),
                    *self._ffmpeg_args(),
                    *tools_mod.build_turbo_ytdlp_args(self.cfg),
                    *fmt_args,
                    "-o", out_tpl,
                    item_url,
                ]
                rc, filepaths, _ = self._run_ytdlp_with_progress(job, cmd, f"⏳ {header}")
                if job.cancelled or rc != 0:
                    continue
                fp = filepaths[-1] if filepaths else None
                if fp and os.path.exists(fp):
                    if self._deliver_file(job, item_dir, fp, is_audio=is_audio, save_only=False, prefix=f"[{idx}/{total}]"):
                        ok_count += 1
            finally:
                shutil.rmtree(item_dir, ignore_errors=True)

        if not job.cancelled:
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                f"✅ Xong Playlist: thành công {ok_count}/{total} mục.",
                reply_markup={"inline_keyboard": []},
            )

    def _download_tiktok_photos_fallback(self, url: str, job_dir: str, max_photos: int) -> Tuple[List[str], Optional[str], str]:
        """Dự phòng tải TikTok Photo Slideshow qua API công khai khi không có gallery-dl."""
        images: List[str] = []
        audio_path: Optional[str] = None
        title = ""
        if "tiktok.com" not in url.lower():
            return images, audio_path, title
        try:
            r = requests.post(
                "https://www.tikwm.com/api/",
                data={"url": url, "hd": 1},
                timeout=20,
            )
            data = (r.json() or {}).get("data") or {}
            title = str(data.get("title") or "").strip()
            img_urls = data.get("images") or []
            for idx, img_url in enumerate(img_urls[:max_photos], 1):
                ir = requests.get(img_url, timeout=30)
                if ir.ok and ir.content:
                    p = os.path.join(job_dir, f"slide_{idx:02d}.jpg")
                    with open(p, "wb") as f:
                        f.write(ir.content)
                    images.append(p)
            music_url = data.get("music")
            if images and music_url:
                mr = requests.get(music_url, timeout=30)
                if mr.ok and mr.content:
                    audio_path = os.path.join(job_dir, "music.mp3")
                    with open(audio_path, "wb") as f:
                        f.write(mr.content)
        except Exception:
            pass
        return images, audio_path, title

    def _run_photo_job(self, job: DownloadJob) -> None:
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        max_photos = self.cfg["MAX_PHOTOS"]

        try:
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                "🖼 Đang tải ảnh / slideshow...",
                reply_markup=self._cancel_markup(job.job_id),
            )
            images: List[str] = []
            audio_path: Optional[str] = None
            title = ""

            # 1. Thử TikTok slideshow nhanh nếu là link TikTok
            if "tiktok.com" in job.url.lower():
                images, audio_path, title = self._download_tiktok_photos_fallback(job.url, job_dir, max_photos)

            # 2. Dùng gallery-dl nếu có (hỗ trợ IG, X/Twitter, Reddit, Pixiv, TikTok...)
            if not images and shutil.which("gallery-dl"):
                cmd = ["gallery-dl", "-D", job_dir, "--range", f"1-{max_photos}"]
                cpath = self.cfg["COOKIES_ABS"]
                if os.path.exists(cpath) and os.path.getsize(cpath) > 0:
                    cmd.extend(["--cookies", cpath])
                cmd.append(job.url)
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                job.set_proc(proc)
                try:
                    proc.communicate(timeout=180)
                except subprocess.TimeoutExpired:
                    job.cancel()
                    return
                if job.cancelled:
                    return
                for fn in sorted(os.listdir(job_dir)):
                    if fn.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                        images.append(os.path.join(job_dir, fn))

            if not images:
                hint = "" if shutil.which("gallery-dl") else "\n💡 Cài thêm `pip install gallery-dl` trên Termux để tải album từ IG/X/Reddit."
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    f"❌ Không tìm thấy ảnh nào từ link này.{hint}",
                    reply_markup={"inline_keyboard": []},
                )
                return

            self.tg.edit_text(
                job.chat_id, job.msg_id,
                f"📤 Đang gửi {len(images)} ảnh lên Telegram...",
                reply_markup={"inline_keyboard": []},
            )
            self.tg.send_action(job.chat_id, "upload_photo")
            for i in range(0, len(images), 10):
                batch = images[i:i + 10]
                cap = f"🖼 {title[:200]} ({len(images)} ảnh)" if (i == 0 and title) else ""
                ok, err = self.tg.send_photo_group(job.chat_id, batch, caption=cap)
                if not ok:
                    self.tg.send_text(job.chat_id, f"⚠️ Lỗi gửi nhóm ảnh: {err}")
                    break

            if audio_path and os.path.exists(audio_path):
                self.tg.send_audio(job.chat_id, audio_path, caption="🎵 Nhạc nền slideshow", title=title or "TikTok Audio")

            if self.history:
                self.history.add(job.chat_id, job.mode, job.url, title=title or f"Album {len(images)} ảnh", size_mb=0.0)
            self.tg.delete_message(job.chat_id, job.msg_id)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_clip_job(self, job: DownloadJob) -> None:
        """Cắt đoạn video theo khoảng thời gian [start_sec, end_sec] bằng yt-dlp --download-sections."""
        if not has_working_ffmpeg():
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                "❌ Lệnh /cat cần có ffmpeg hoạt động.\n"
                "💡 Chạy trên Termux: pkg upgrade -y && pkg install -y ffmpeg",
                reply_markup={"inline_keyboard": []},
            )
            return

        start_s = int(job.extra.get("start", 0))
        end_s = int(job.extra.get("end", 30))
        section = f"*{format_timecode_hhmmss(start_s)}-{format_timecode_hhmmss(end_s)}"
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            out_tpl = os.path.join(job_dir, "%(id)s_clip.%(ext)s")
            _, fmt_args = build_ytdlp_format("720", has_ffmpeg=True)
            cmd = [
                "yt-dlp", "--no-playlist", "--newline", "--no-warnings",
                "--write-info-json", "--write-thumbnail",
                "--download-sections", section,
                "--force-keyframes-at-cuts",
                "--progress-template",
                "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                "--print", "after_move:FILE|%(filepath)s",
                *self._cookies_args(),
                *self._ffmpeg_args(),
                *fmt_args,
                "-o", out_tpl,
                job.url,
            ]
            header = f"✂️ Cắt đoạn {format_duration(start_s)} → {format_duration(end_s)}"
            self.tg.edit_text(job.chat_id, job.msg_id, f"⏳ {header}...", reply_markup=self._cancel_markup(job.job_id))
            rc, filepaths, logs = self._run_ytdlp_with_progress(job, cmd, f"⏳ {header}")
            if job.cancelled or rc == -1:
                return
            if rc != 0:
                err_lines = [l for l in logs if "ERROR:" in l] or logs[-2:]
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    f"❌ Cắt video thất bại:\n{chr(10).join(err_lines)[-400:]}",
                    reply_markup={"inline_keyboard": []},
                )
                return
            fp = filepaths[-1] if filepaths else None
            if not fp or not os.path.exists(fp):
                cands = [os.path.join(job_dir, f) for f in os.listdir(job_dir) if f.lower().endswith((".mp4", ".mkv", ".webm"))]
                fp = cands[0] if cands else None
            if not fp or not os.path.exists(fp):
                self.tg.edit_text(job.chat_id, job.msg_id, "❌ Không tìm thấy file sau khi cắt.", reply_markup={"inline_keyboard": []})
                return
            ok = self._deliver_file(
                job, job_dir, fp, is_audio=False, save_only=False,
                prefix=f"✂️ Đoạn {format_duration(start_s)} → {format_duration(end_s)}",
            )
            if ok:
                self.tg.delete_message(job.chat_id, job.msg_id)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_gif_job(self, job: DownloadJob) -> None:
        """Tải đoạn video ngắn và chuyển sang MP4 không tiếng (hiển thị dạng GIF lặp trên Telegram)."""
        if not has_working_ffmpeg():
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                "❌ Lệnh /gif cần có ffmpeg hoạt động.\n"
                "💡 Chạy trên Termux: pkg upgrade -y && pkg install -y ffmpeg",
                reply_markup={"inline_keyboard": []},
            )
            return

        start_s = job.extra.get("start")
        end_s = job.extra.get("end")
        if start_s is not None and end_s is not None:
            start_s = int(start_s)
            end_s = min(int(end_s), start_s + 30)  # Giới hạn tối đa 30s cho GIF
            section = f"*{format_timecode_hhmmss(start_s)}-{format_timecode_hhmmss(end_s)}"
        else:
            start_s, end_s = 0, 12
            section = "*00:00:00-00:00:12"

        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            out_tpl = os.path.join(job_dir, "%(id)s_src.%(ext)s")
            cmd = [
                "yt-dlp", "--no-playlist", "--newline", "--no-warnings",
                "--write-info-json",
                "--download-sections", section,
                "--force-keyframes-at-cuts",
                "-f", "bv*[height<=480][ext=mp4]/b[height<=480]/b[ext=mp4]/b",
                "--progress-template",
                "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                "--print", "after_move:FILE|%(filepath)s",
                *self._cookies_args(),
                *self._ffmpeg_args(),
                "-o", out_tpl,
                job.url,
            ]
            header = f"🎞 Tạo GIF ({format_duration(start_s)} → {format_duration(end_s)})"
            self.tg.edit_text(job.chat_id, job.msg_id, f"⏳ {header}...", reply_markup=self._cancel_markup(job.job_id))
            rc, filepaths, logs = self._run_ytdlp_with_progress(job, cmd, f"⏳ {header}")
            if job.cancelled or rc == -1:
                return
            if rc != 0:
                err_lines = [l for l in logs if "ERROR:" in l] or logs[-2:]
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    f"❌ Tải video để tạo GIF lỗi:\n{chr(10).join(err_lines)[-400:]}",
                    reply_markup={"inline_keyboard": []},
                )
                return

            src_fp = filepaths[-1] if filepaths else None
            if not src_fp or not os.path.exists(src_fp):
                cands = [os.path.join(job_dir, f) for f in os.listdir(job_dir) if f.lower().endswith((".mp4", ".mkv", ".webm"))]
                src_fp = cands[0] if cands else None
            if not src_fp or not os.path.exists(src_fp):
                self.tg.edit_text(job.chat_id, job.msg_id, "❌ Không tìm thấy file nguồn.", reply_markup={"inline_keyboard": []})
                return

            self.tg.edit_text(job.chat_id, job.msg_id, "⚙️ Đang chuyển sang ảnh động GIF...", reply_markup=self._cancel_markup(job.job_id))
            gif_mp4 = os.path.join(job_dir, "output_gif.mp4")
            ff_cmd = [
                "ffmpeg", "-y", "-v", "error",
                "-i", src_fp,
                "-an",
                "-vf", "scale='min(480,iw)':-2:flags=lanczos,fps=15",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                gif_mp4,
            ]
            proc = subprocess.Popen(ff_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            job.set_proc(proc)
            _, ff_err = proc.communicate(timeout=180)
            if job.cancelled:
                return
            if proc.returncode != 0 or not os.path.exists(gif_mp4):
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Lỗi chuyển GIF:\n{(ff_err or '')[-250:]}", reply_markup={"inline_keyboard": []})
                return

            meta = read_ytdlp_metadata(job_dir, src_fp)
            title = str(meta.get("title") or "").strip()
            probed = probe_media_info(gif_mp4)
            size_mb = os.path.getsize(gif_mp4) / (1024 * 1024)
            cap = f"🎞 {title[:180]} ({size_mb:.1f} MB)" if title else f"🎞 GIF ({size_mb:.1f} MB)"

            self.tg.edit_text(job.chat_id, job.msg_id, f"📤 Đang gửi GIF ({size_mb:.1f} MB)...", reply_markup={"inline_keyboard": []})
            self.tg.send_action(job.chat_id, "upload_video")
            ok, err = self.tg.send_animation(
                job.chat_id, gif_mp4, caption=cap,
                width=probed.get("width"), height=probed.get("height"), duration=probed.get("duration"),
            )
            if ok:
                if self.history:
                    self.history.add(job.chat_id, "gif", job.url, title=title, size_mb=size_mb)
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Gửi GIF lỗi: {err}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_sub_job(self, job: DownloadJob) -> None:
        """Tải phụ đề (ưu tiên tiếng Việt & tiếng Anh) và xuất thêm bản .txt sạch."""
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                "📝 Đang tìm & tải phụ đề (VI / EN)...",
                reply_markup=self._cancel_markup(job.job_id),
            )
            out_tpl = os.path.join(job_dir, "%(title).50s.%(ext)s")
            cmd = [
                "yt-dlp", "--no-playlist", "--skip-download", "--no-warnings",
                "--write-subs", "--write-auto-subs",
                "--sub-langs", "vi,vi-orig,en,en-orig",
                *self._cookies_args(),
                *self._ffmpeg_args(),
                "-o", out_tpl,
                job.url,
            ]
            if has_working_ffmpeg():
                cmd.extend(["--convert-subs", "srt"])

            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            job.set_proc(proc)
            out, _ = proc.communicate(timeout=120)
            if job.cancelled:
                return

            sub_files = sorted(
                os.path.join(job_dir, f) for f in os.listdir(job_dir)
                if f.lower().endswith((".srt", ".vtt"))
            )
            if not sub_files:
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    "❌ Video này không có phụ đề tiếng Việt/Anh (hoặc không hỗ trợ trích phụ đề).",
                    reply_markup={"inline_keyboard": []},
                )
                return

            # Ưu tiên tiếng Việt trước
            sub_files.sort(key=lambda p: (0 if ".vi" in os.path.basename(p).lower() else 1, os.path.basename(p)))
            sent_any = False
            self.tg.send_action(job.chat_id, "upload_document")
            for sf in sub_files[:2]:
                ok, _ = self.tg.send_document(job.chat_id, sf, caption=f"📝 Phụ đề gốc: {os.path.basename(sf)}")
                sent_any = sent_any or ok

            # Tạo bản .txt sạch từ file phụ đề ưu tiên nhất
            best_sub = sub_files[0]
            try:
                raw_sub = open(best_sub, "r", encoding="utf-8", errors="ignore").read()
                plain = srt_to_plain_text(raw_sub)
                if plain:
                    txt_path = os.path.splitext(best_sub)[0] + "_clean.txt"
                    with open(txt_path, "w", encoding="utf-8") as f:
                        f.write(plain + "\n")
                    self.tg.send_document(job.chat_id, txt_path, caption="📄 Bản văn bản thuần (đã bỏ mốc thời gian)")
            except Exception:
                pass

            if sent_any:
                if self.history:
                    self.history.add(job.chat_id, "sub", job.url, title=os.path.basename(best_sub), size_mb=0.0)
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self.tg.edit_text(job.chat_id, job.msg_id, "❌ Gửi file phụ đề thất bại.", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_thumb_job(self, job: DownloadJob) -> None:
        """Tách ảnh bìa gốc độ phân giải cao nhất của video."""
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                "🖼 Đang trích xuất ảnh bìa gốc HD...",
                reply_markup=self._cancel_markup(job.job_id),
            )
            out_tpl = os.path.join(job_dir, "cover.%(ext)s")
            cmd = [
                "yt-dlp", "--no-playlist", "--skip-download", "--no-warnings",
                "--write-thumbnail", "--write-info-json",
                *self._cookies_args(),
                *self._ffmpeg_args(),
                "-o", out_tpl,
                job.url,
            ]
            if has_working_ffmpeg():
                cmd.extend(["--convert-thumbnails", "jpg"])
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            job.set_proc(proc)
            proc.communicate(timeout=60)
            if job.cancelled:
                return

            imgs = [
                os.path.join(job_dir, f) for f in os.listdir(job_dir)
                if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
            ]
            if not imgs:
                self.tg.edit_text(job.chat_id, job.msg_id, "❌ Không tìm thấy ảnh bìa từ link này.", reply_markup={"inline_keyboard": []})
                return

            img_path = imgs[0]
            if img_path.lower().endswith(".webp") and has_working_ffmpeg():
                jpg_out = os.path.join(job_dir, "cover_hd.jpg")
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", img_path, "-q:v", "2", jpg_out], capture_output=True, timeout=20)
                if os.path.exists(jpg_out):
                    img_path = jpg_out

            meta = read_ytdlp_metadata(job_dir, img_path)
            title = str(meta.get("title") or "").strip()
            cap = f"🖼 Ảnh bìa gốc: {title[:200]}" if title else "🖼 Ảnh bìa gốc HD"
            self.tg.send_action(job.chat_id, "upload_photo")
            ok, err = self.tg.send_photo_group(job.chat_id, [img_path], caption=cap)
            if ok:
                if self.history:
                    self.history.add(job.chat_id, "thumb", job.url, title=title or "Thumbnail HD", size_mb=0.0)
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Gửi ảnh bìa lỗi: {err}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_spotify_job(self, job: DownloadJob) -> None:
        """Giải mã link Spotify -> tìm bản nhạc chuẩn trên YouTube -> nhúng ảnh bìa gốc Spotify & ID3 tag."""
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                "🟢 Đang đọc thông tin bài hát từ Spotify...",
                reply_markup=self._cancel_markup(job.job_id),
            )
            sp = tools_mod.resolve_spotify_track(job.url)
            if not sp:
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    "❌ Không đọc được thông tin bài hát từ link Spotify này (chỉ hỗ trợ link Track bài lẻ).",
                    reply_markup={"inline_keyboard": []},
                )
                return

            title = sp["title"]
            artist = sp["artist"]
            display = f"{title} - {artist}" if artist else title
            ff_ok = has_working_ffmpeg()
            _, fmt_args = build_ytdlp_format("mp3", has_ffmpeg=ff_ok)
            out_tpl = os.path.join(job_dir, "sp_raw.%(ext)s")
            cmd = [
                "yt-dlp", "--no-playlist", "--newline", "--no-warnings",
                "--write-info-json",
                "--progress-template",
                "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                "--print", "after_move:FILE|%(filepath)s",
                *self._cookies_args(),
                *self._ffmpeg_args(),
                *fmt_args,
                "-o", out_tpl,
                f"ytsearch1:{sp['query']}",
            ]
            rc, filepaths, logs = self._run_ytdlp_with_progress(job, cmd, f"🟢 Spotify: {display[:45]}")
            if job.cancelled or rc == -1:
                return
            if rc != 0:
                err_lines = [l for l in logs if "ERROR:" in l] or logs[-2:]
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Tải nhạc Spotify lỗi:\n{chr(10).join(err_lines)[-350:]}", reply_markup={"inline_keyboard": []})
                return

            audio_fp = filepaths[-1] if filepaths else None
            if not audio_fp or not os.path.exists(audio_fp):
                cands = [os.path.join(job_dir, f) for f in os.listdir(job_dir) if f.lower().endswith((".mp3", ".m4a", ".opus"))]
                audio_fp = cands[0] if cands else None
            if not audio_fp or not os.path.exists(audio_fp):
                self.tg.edit_text(job.chat_id, job.msg_id, "❌ Không tìm thấy file nhạc sau khi tải.", reply_markup={"inline_keyboard": []})
                return

            # Tải ảnh bìa gốc HD từ Spotify và nhúng thẳng vào MP3
            cover_jpg: Optional[str] = None
            if sp.get("cover_url"):
                try:
                    cr = requests.get(sp["cover_url"], timeout=20)
                    if cr.ok and cr.content:
                        raw_cov = os.path.join(job_dir, "spotify_cover.jpg")
                        with open(raw_cov, "wb") as f:
                            f.write(cr.content)
                        cover_jpg = raw_cov
                except Exception:
                    pass

            final_fp = audio_fp
            if ff_ok and audio_fp.lower().endswith(".mp3"):
                tagged_fp = os.path.join(job_dir, f"{sanitize_filename(display)}.mp3")
                ff_cmd = ["ffmpeg", "-y", "-v", "error", "-i", audio_fp]
                if cover_jpg and os.path.exists(cover_jpg):
                    ff_cmd.extend([
                        "-i", cover_jpg,
                        "-map", "0:a", "-map", "1:0",
                        "-c", "copy", "-id3v2_version", "3",
                        "-metadata:s:v", "title=Album cover",
                        "-metadata:s:v", "comment=Cover (front)",
                    ])
                else:
                    ff_cmd.extend(["-c", "copy", "-id3v2_version", "3"])
                ff_cmd.extend(["-metadata", f"title={title}"])
                if artist:
                    ff_cmd.extend(["-metadata", f"artist={artist}"])
                ff_cmd.append(tagged_fp)
                subprocess.run(ff_cmd, capture_output=True, timeout=45)
                if os.path.exists(tagged_fp) and os.path.getsize(tagged_fp) > 0:
                    final_fp = tagged_fp

            thumb = prepare_thumbnail(job_dir, final_fp)
            meta = read_ytdlp_metadata(job_dir, audio_fp)
            dur = meta.get("duration") or probe_media_info(final_fp).get("duration")
            dur_int = int(round(float(dur))) if dur else None
            size_mb = os.path.getsize(final_fp) / (1024 * 1024)
            cap = f"🟢 {title}\n👤 {artist or 'Spotify'} • {format_duration(dur_int)} • {size_mb:.1f} MB"

            self.tg.edit_text(job.chat_id, job.msg_id, f"📤 Đang gửi nhạc Spotify ({size_mb:.1f} MB)...", reply_markup={"inline_keyboard": []})
            self.tg.send_action(job.chat_id, "upload_audio")
            ok, err = self.tg.send_audio(
                job.chat_id, final_fp, caption=cap,
                title=title, performer=artist or "Spotify",
                duration=dur_int, thumb_path=thumb,
            )
            if ok:
                if self.history:
                    self.history.add(job.chat_id, "spotify", job.url, title=display, size_mb=size_mb)
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Gửi nhạc lỗi: {err}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_aria2_job(self, job: DownloadJob) -> None:
        """Kéo mọi loại file trực tiếp / magnet 16 luồng bằng aria2c (fallback curl nếu thiếu aria2c)."""
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        save_only = (job.mode == "aria_save")
        try:
            if tools_mod.has_aria2():
                cmd = [
                    "aria2c",
                    "-x", "16", "-s", "16", "-k", "1M",
                    "--seed-time=0",
                    "--summary-interval=2",
                    "--console-log-level=warn",
                    "--allow-overwrite=true",
                    "-d", job_dir,
                    job.url,
                ]
                header = "🚀 aria2c 16 luồng"
                self.tg.edit_text(job.chat_id, job.msg_id, f"⏳ {header}: đang kết nối...", reply_markup=self._cancel_markup(job.job_id))
                rc, _, logs = self._run_ytdlp_with_progress(job, cmd, f"⏳ {header}")
            else:
                if job.url.lower().startswith("magnet:"):
                    self.tg.edit_text(
                        job.chat_id, job.msg_id,
                        "❌ Link Magnet cần cài aria2.\n💡 Chạy trên Termux: pkg install -y aria2",
                        reply_markup={"inline_keyboard": []},
                    )
                    return
                self.tg.edit_text(job.chat_id, job.msg_id, "⏳ Đang tải file qua curl (cài pkg install aria2 để kéo 16 luồng)...", reply_markup=self._cancel_markup(job.job_id))
                proc = subprocess.Popen(
                    ["curl", "-fL", "--max-time", "900", "-O", "-J", job.url],
                    cwd=job_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                )
                job.set_proc(proc)
                out, _ = proc.communicate(timeout=910)
                rc, logs = proc.returncode, (out or "").splitlines()

            if job.cancelled or rc == -1:
                return
            if rc != 0:
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    f"❌ Tải file thất bại:\n{chr(10).join(logs[-3:])[-350:]}",
                    reply_markup={"inline_keyboard": []},
                )
                return

            files = [
                os.path.join(job_dir, f) for f in os.listdir(job_dir)
                if os.path.isfile(os.path.join(job_dir, f)) and not f.endswith(".aria2")
            ]
            if not files:
                self.tg.edit_text(job.chat_id, job.msg_id, "❌ Không tìm thấy file sau khi tải.", reply_markup={"inline_keyboard": []})
                return

            files.sort(key=lambda p: os.path.getsize(p), reverse=True)
            fp = files[0]
            fname = os.path.basename(fp)
            size_mb = os.path.getsize(fp) / (1024 * 1024)

            if save_only or size_mb > self.cfg["TG_LIMIT_MB"]:
                self._save_to_device(job, fp, title=os.path.splitext(fname)[0])
                if self.history:
                    self.history.add(job.chat_id, job.mode, job.url, title=fname, size_mb=size_mb)
                return

            self.tg.edit_text(job.chat_id, job.msg_id, f"📤 Đang gửi {fname} ({size_mb:.1f} MB)...", reply_markup={"inline_keyboard": []})
            self.tg.send_action(job.chat_id, "upload_document")
            ok, err = self.tg.send_document(job.chat_id, fp, caption=f"📦 {fname} ({size_mb:.1f} MB)")
            if ok:
                if self.history:
                    self.history.add(job.chat_id, "aria", job.url, title=fname, size_mb=size_mb)
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Gửi file lỗi: {err}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_audio_fx_job(self, job: DownloadJob) -> None:
        """Phòng thu Audio FX (Bass Boost, Slowed+Reverb, Nightcore, 8D, Nhạc chuông) cho cả Link lẫn file Reply."""
        if not has_working_ffmpeg():
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                "❌ Hiệu ứng âm thanh cần có ffmpeg.\n💡 Chạy trên Termux: pkg upgrade -y && pkg install -y ffmpeg",
                reply_markup={"inline_keyboard": []},
            )
            return

        fx_key = job.mode.replace("fx_", "", 1)
        fx_label, af_filter = tools_mod.AUDIO_FX_PRESETS.get(fx_key, tools_mod.AUDIO_FX_PRESETS["bass"])
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            src_fp: Optional[str] = None
            title = str(job.extra.get("title") or "").strip()

            # Nguồn 1: File đính kèm / Reply trực tiếp trong Telegram
            tg_fid = job.extra.get("tg_file_id")
            if tg_fid:
                self.tg.edit_text(job.chat_id, job.msg_id, f"📥 Đang tải file từ chat cho {fx_label}...", reply_markup=self._cancel_markup(job.job_id))
                ext = job.extra.get("tg_ext") or ".mp3"
                dl_path = os.path.join(job_dir, f"tg_input{ext}")
                ok_dl, err_dl = self.tg.download_tg_file(tg_fid, dl_path)
                if not ok_dl:
                    self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Không tải được file từ Telegram: {err_dl}", reply_markup={"inline_keyboard": []})
                    return
                src_fp = dl_path
            else:
                # Nguồn 2: Link web (nếu là link Spotify thì giải mã ngay trong luồng worker, không block polling)
                dl_url = job.url
                if tools_mod.is_spotify_track_url(dl_url):
                    self.tg.edit_text(job.chat_id, job.msg_id, f"🟢 Đang đọc tên bài Spotify cho {fx_label}...", reply_markup=self._cancel_markup(job.job_id))
                    sp = tools_mod.resolve_spotify_track(dl_url)
                    if not sp:
                        self.tg.edit_text(job.chat_id, job.msg_id, "❌ Không đọc được link Spotify này.", reply_markup={"inline_keyboard": []})
                        return
                    dl_url = f"ytsearch1:{sp['query']}"
                    title = sp["title"] or title

                out_tpl = os.path.join(job_dir, "fx_src.%(ext)s")
                cmd = [
                    "yt-dlp", "--no-playlist", "--newline", "--no-warnings",
                    "--write-info-json", "--write-thumbnail",
                    "-f", "ba[ext=m4a]/ba/b",
                    "--progress-template",
                    "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                    "--print", "after_move:FILE|%(filepath)s",
                    *self._cookies_args(),
                    *self._ffmpeg_args(),
                    "-o", out_tpl,
                    dl_url,
                ]
                rc, filepaths, logs = self._run_ytdlp_with_progress(job, cmd, f"⏳ Tải nguồn • {fx_label}")
                if job.cancelled or rc == -1:
                    return
                if rc != 0:
                    err_lines = [l for l in logs if "ERROR:" in l] or logs[-2:]
                    self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Tải nguồn lỗi:\n{chr(10).join(err_lines)[-350:]}", reply_markup={"inline_keyboard": []})
                    return
                src_fp = filepaths[-1] if filepaths else None
                if not src_fp or not os.path.exists(src_fp):
                    cands = [os.path.join(job_dir, f) for f in os.listdir(job_dir) if not f.endswith((".json", ".jpg", ".webp", ".png"))]
                    src_fp = cands[0] if cands else None
                if src_fp:
                    meta = read_ytdlp_metadata(job_dir, src_fp)
                    title = str(meta.get("title") or title).strip()

            if not src_fp or not os.path.exists(src_fp):
                self.tg.edit_text(job.chat_id, job.msg_id, "❌ Không tìm thấy file âm thanh nguồn.", reply_markup={"inline_keyboard": []})
                return

            self.tg.edit_text(job.chat_id, job.msg_id, f"🎛 Đang xử lý phòng thu: {fx_label}...", reply_markup=self._cancel_markup(job.job_id))
            out_mp3 = os.path.join(job_dir, f"{sanitize_filename(title or 'audio')}_{fx_key}.mp3")
            ff_cmd = ["ffmpeg", "-y", "-v", "error"]

            if fx_key == "ringtone":
                st_s = int(job.extra.get("start") or 0)
                en_s = int(job.extra.get("end") or (st_s + 30))
                clip_len = max(5, min(45, en_s - st_s))
                fade_out_st = max(0.0, clip_len - 2.0)
                af_filter = f"afade=t=in:st=0:d=1.5,afade=t=out:st={fade_out_st:.1f}:d=2.0,alimiter=limit=0.95"
                ff_cmd.extend(["-ss", str(st_s), "-t", str(clip_len)])

            ff_cmd.extend([
                "-i", src_fp,
                "-vn",
                "-af", af_filter,
                "-acodec", "libmp3lame", "-q:a", "2",
                out_mp3,
            ])
            proc = subprocess.Popen(ff_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            job.set_proc(proc)
            _, ff_err = proc.communicate(timeout=300)
            if job.cancelled:
                return
            if proc.returncode != 0 or not os.path.exists(out_mp3):
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Lỗi áp hiệu ứng:\n{(ff_err or '')[-250:]}", reply_markup={"inline_keyboard": []})
                return

            size_mb = os.path.getsize(out_mp3) / (1024 * 1024)
            dur_int = probe_media_info(out_mp3).get("duration")
            thumb = prepare_thumbnail(job_dir, src_fp)
            disp_title = f"{title} [{fx_key.upper()}]" if title else f"Audio [{fx_key.upper()}]"
            cap = f"{fx_label}\n📌 {disp_title[:160]}\n{format_duration(dur_int)} • {size_mb:.1f} MB".strip()

            self.tg.edit_text(job.chat_id, job.msg_id, f"📤 Đang gửi bản {fx_label} ({size_mb:.1f} MB)...", reply_markup={"inline_keyboard": []})
            self.tg.send_action(job.chat_id, "upload_audio")
            ok, err = self.tg.send_audio(
                job.chat_id, out_mp3, caption=cap,
                title=disp_title[:120], performer="Termux FX Studio",
                duration=dur_int, thumb_path=thumb,
            )
            if ok:
                if self.history and job.url.startswith("http"):
                    self.history.add(job.chat_id, job.mode, job.url, title=disp_title, size_mb=size_mb)
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Gửi file lỗi: {err}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_tg_media_job(self, job: DownloadJob) -> None:
        """Xử lý trực tiếp video / voice / audio có sẵn trong Telegram (/tomp3, /nen, /togif)."""
        if not has_working_ffmpeg():
            self.tg.edit_text(
                job.chat_id, job.msg_id,
                "❌ Lệnh này cần có ffmpeg.\n💡 Chạy trên Termux: pkg upgrade -y && pkg install -y ffmpeg",
                reply_markup={"inline_keyboard": []},
            )
            return

        tg_fid = job.extra.get("tg_file_id")
        if not tg_fid:
            self.tg.edit_text(job.chat_id, job.msg_id, "❌ Không tìm thấy file đính kèm.", reply_markup={"inline_keyboard": []})
            return

        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            ext = job.extra.get("tg_ext") or ".mp4"
            base_title = sanitize_filename(str(job.extra.get("title") or "telegram_media"))
            in_path = os.path.join(job_dir, f"input{ext}")

            self.tg.edit_text(job.chat_id, job.msg_id, "📥 Đang tải file từ cuộc trò chuyện...", reply_markup=self._cancel_markup(job.job_id))
            ok_dl, err_dl = self.tg.download_tg_file(tg_fid, in_path)
            if not ok_dl:
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Tải file từ Telegram lỗi: {err_dl}", reply_markup={"inline_keyboard": []})
                return

            orig_mb = os.path.getsize(in_path) / (1024 * 1024)

            if job.mode == "tg_tomp3":
                self.tg.edit_text(job.chat_id, job.msg_id, "🎵 Đang tách âm thanh sang MP3...", reply_markup=self._cancel_markup(job.job_id))
                out_mp3 = os.path.join(job_dir, f"{base_title}.mp3")
                proc = subprocess.Popen(
                    ["ffmpeg", "-y", "-v", "error", "-i", in_path, "-vn", "-acodec", "libmp3lame", "-q:a", "2", out_mp3],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                job.set_proc(proc)
                _, err_ff = proc.communicate(timeout=240)
                if job.cancelled:
                    return
                if proc.returncode != 0 or not os.path.exists(out_mp3):
                    self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Tách MP3 lỗi:\n{(err_ff or '')[-200:]}", reply_markup={"inline_keyboard": []})
                    return
                sz = os.path.getsize(out_mp3) / (1024 * 1024)
                dur = probe_media_info(out_mp3).get("duration")
                self.tg.send_action(job.chat_id, "upload_audio")
                ok, err = self.tg.send_audio(job.chat_id, out_mp3, caption=f"🎵 Đã tách MP3 ({sz:.1f} MB)", title=base_title, duration=dur)
                if ok:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Gửi MP3 lỗi: {err}", reply_markup={"inline_keyboard": []})
                return

            if job.mode == "tg_togif":
                self.tg.edit_text(job.chat_id, job.msg_id, "🎞 Đang chuyển video sang GIF lặp (tối đa 15s)...", reply_markup=self._cancel_markup(job.job_id))
                out_gif = os.path.join(job_dir, f"{base_title}_gif.mp4")
                proc = subprocess.Popen(
                    [
                        "ffmpeg", "-y", "-v", "error", "-t", "15", "-i", in_path, "-an",
                        "-vf", "scale='min(480,iw)':-2:flags=lanczos,fps=15",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                        "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_gif,
                    ],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                job.set_proc(proc)
                _, err_ff = proc.communicate(timeout=240)
                if job.cancelled:
                    return
                if proc.returncode != 0 or not os.path.exists(out_gif):
                    self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Chuyển GIF lỗi:\n{(err_ff or '')[-200:]}", reply_markup={"inline_keyboard": []})
                    return
                sz = os.path.getsize(out_gif) / (1024 * 1024)
                probed = probe_media_info(out_gif)
                self.tg.send_action(job.chat_id, "upload_video")
                ok, err = self.tg.send_animation(
                    job.chat_id, out_gif, caption=f"🎞 GIF ({sz:.1f} MB)",
                    width=probed.get("width"), height=probed.get("height"), duration=probed.get("duration"),
                )
                if ok:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Gửi GIF lỗi: {err}", reply_markup={"inline_keyboard": []})
                return

            # tg_compress: Nén video gọn nhẹ gửi Zalo / Messenger
            self.tg.edit_text(job.chat_id, job.msg_id, f"📉 Đang nén video ({orig_mb:.1f} MB → H.264 720p CRF 28)...", reply_markup=self._cancel_markup(job.job_id))
            out_vid = os.path.join(job_dir, f"{base_title}_compressed.mp4")
            proc = subprocess.Popen(
                [
                    "ffmpeg", "-y", "-v", "error", "-i", in_path,
                    "-vf", "scale='min(720,iw)':-2",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                    "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "96k",
                    "-movflags", "+faststart",
                    out_vid,
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            job.set_proc(proc)
            _, err_ff = proc.communicate(timeout=360)
            if job.cancelled:
                return
            if proc.returncode != 0 or not os.path.exists(out_vid):
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Nén video lỗi:\n{(err_ff or '')[-200:]}", reply_markup={"inline_keyboard": []})
                return
            new_mb = os.path.getsize(out_vid) / (1024 * 1024)
            saved_pct = max(0.0, (1.0 - new_mb / max(orig_mb, 0.01)) * 100.0)
            probed = probe_media_info(out_vid)
            self.tg.send_action(job.chat_id, "upload_video")
            ok, err = self.tg.send_video(
                job.chat_id, out_vid,
                caption=f"📉 Đã nén: {orig_mb:.1f} MB → {new_mb:.1f} MB (giảm {saved_pct:.0f}%)",
                width=probed.get("width"), height=probed.get("height"), duration=probed.get("duration"),
            )
            if ok:
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self.tg.edit_text(job.chat_id, job.msg_id, f"❌ Gửi video nén lỗi: {err}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)


# ============================ LỆNH QUẢN TRỊ & MENU ============================

def build_format_keyboard(key: str, url: str) -> dict:
    if tools_mod.is_spotify_track_url(url):
        return {
            "inline_keyboard": [
                [{"text": "🟢 Tải MP3 Spotify (kèm Ảnh bìa gốc)", "callback_data": f"spotify:{key}"}],
                [
                    {"text": "🔊 Bass Boost", "callback_data": f"fxmenu_sp_bass:{key}"},
                    {"text": "🌙 Slowed+Reverb", "callback_data": f"fxmenu_sp_slowed:{key}"},
                ],
                [{"text": "❌ Đóng", "callback_data": f"dismiss:{key}"}],
            ]
        }

    rows = [
        [
            {"text": "🎬 Tốt nhất", "callback_data": f"best:{key}"},
            {"text": "📱 720p", "callback_data": f"720:{key}"},
            {"text": "⚡ 480p", "callback_data": f"480:{key}"},
        ],
        [
            {"text": "📦 <50MB", "callback_data": f"small:{key}"},
            {"text": "🎵 MP3", "callback_data": f"mp3:{key}"},
            {"text": "🖼 Ảnh/Slide", "callback_data": f"photo:{key}"},
        ],
        [
            {"text": "🎞 GIF (12s)", "callback_data": f"gif:{key}"},
            {"text": "📝 Phụ đề", "callback_data": f"sub:{key}"},
            {"text": "🖼 Ảnh bìa", "callback_data": f"thumb:{key}"},
        ],
        [
            {"text": "🎛 Hiệu ứng Audio FX", "callback_data": f"fxmenu:{key}"},
            {"text": "🚀 Kéo file (aria2)", "callback_data": f"aria:{key}"},
        ],
        [
            {"text": "💾 Lưu máy (Video)", "callback_data": f"save_best:{key}"},
            {"text": "💾 Lưu máy (MP3)", "callback_data": f"save_mp3:{key}"},
        ],
    ]
    if is_playlist_url(url):
        rows.append([
            {"text": "📋 Playlist Video", "callback_data": f"pl_vid:{key}"},
            {"text": "📋 Playlist MP3", "callback_data": f"pl_mp3:{key}"},
        ])
    rows.append([{"text": "❌ Đóng", "callback_data": f"dismiss:{key}"}])
    return {"inline_keyboard": rows}


def build_fx_keyboard(key: str) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "🔊 Bass Boost", "callback_data": f"fx_bass:{key}"},
                {"text": "🌙 Slowed + Reverb", "callback_data": f"fx_slowed:{key}"},
            ],
            [
                {"text": "⚡ Nightcore", "callback_data": f"fx_nightcore:{key}"},
                {"text": "🎧 Vòm xoay 8D", "callback_data": f"fx_8d:{key}"},
            ],
            [
                {"text": "🔔 Nhạc chuông 30s (Fade)", "callback_data": f"fx_ringtone:{key}"},
            ],
            [
                {"text": "⬅️ Quay lại", "callback_data": f"fxback:{key}"},
                {"text": "❌ Đóng", "callback_data": f"dismiss:{key}"},
            ],
        ]
    }


def build_tg_image_keyboard(key: str) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "📝 Bóc chữ OCR (Việt/Anh)", "callback_data": f"img_ocr:{key}"},
                {"text": "🔳 Quét mã QR / Barcode", "callback_data": f"img_qr:{key}"},
            ],
            [{"text": "❌ Đóng", "callback_data": f"dismiss:{key}"}],
        ]
    }


def build_tg_media_keyboard(key: str, is_video: bool) -> dict:
    rows = []
    if is_video:
        rows.append([
            {"text": "🎵 Tách MP3", "callback_data": f"m_tomp3:{key}"},
            {"text": "📉 Nén nhẹ", "callback_data": f"m_nen:{key}"},
            {"text": "🎞 Tạo GIF", "callback_data": f"m_gif:{key}"},
        ])
    else:
        rows.append([
            {"text": "🎵 Chuyển sang MP3", "callback_data": f"m_tomp3:{key}"},
            {"text": "🔔 Cắt nhạc chuông 30s", "callback_data": f"m_ring:{key}"},
        ])
    rows.append([
        {"text": "🔊 Bass", "callback_data": f"m_bass:{key}"},
        {"text": "🌙 Slowed", "callback_data": f"m_slowed:{key}"},
        {"text": "⚡ Nightcore", "callback_data": f"m_nc:{key}"},
        {"text": "🎧 8D", "callback_data": f"m_8d:{key}"},
    ])
    rows.append([{"text": "❌ Đóng", "callback_data": f"dismiss:{key}"}])
    return {"inline_keyboard": rows}


def extract_tg_image(msg: dict, check_reply: bool = True) -> Optional[Tuple[str, int, str]]:
    """Tìm ảnh trong msg (hoặc reply_to_message). Trả về (file_id, file_size, ext)."""
    targets = [msg]
    if check_reply and isinstance(msg.get("reply_to_message"), dict):
        targets.append(msg["reply_to_message"])
    for m in targets:
        photos = m.get("photo")
        if isinstance(photos, list) and photos:
            best = photos[-1]
            return best["file_id"], int(best.get("file_size") or 0), ".jpg"
        doc = m.get("document")
        if isinstance(doc, dict):
            mime = (doc.get("mime_type") or "").lower()
            fname = (doc.get("file_name") or "").lower()
            if mime.startswith("image/") or fname.endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp")):
                ext = os.path.splitext(fname)[1] or ".jpg"
                return doc["file_id"], int(doc.get("file_size") or 0), ext
    return None


def extract_tg_media(msg: dict, check_reply: bool = True) -> Optional[Dict[str, Any]]:
    """Tìm video / audio / voice trong msg (hoặc reply_to_message)."""
    targets = [msg]
    if check_reply and isinstance(msg.get("reply_to_message"), dict):
        targets.append(msg["reply_to_message"])
    for m in targets:
        if isinstance(m.get("video"), dict):
            v = m["video"]
            fn = v.get("file_name") or "video.mp4"
            return {
                "file_id": v["file_id"],
                "file_size": int(v.get("file_size") or 0),
                "ext": os.path.splitext(fn)[1] or ".mp4",
                "title": os.path.splitext(fn)[0],
                "is_video": True,
            }
        if isinstance(m.get("video_note"), dict):
            vn = m["video_note"]
            return {
                "file_id": vn["file_id"],
                "file_size": int(vn.get("file_size") or 0),
                "ext": ".mp4",
                "title": "video_note",
                "is_video": True,
            }
        if isinstance(m.get("animation"), dict):
            an = m["animation"]
            return {
                "file_id": an["file_id"],
                "file_size": int(an.get("file_size") or 0),
                "ext": ".mp4",
                "title": "animation",
                "is_video": True,
            }
        if isinstance(m.get("audio"), dict):
            a = m["audio"]
            fn = a.get("file_name") or a.get("title") or "audio.mp3"
            return {
                "file_id": a["file_id"],
                "file_size": int(a.get("file_size") or 0),
                "ext": os.path.splitext(fn)[1] or ".mp3",
                "title": a.get("title") or os.path.splitext(fn)[0],
                "is_video": False,
            }
        if isinstance(m.get("voice"), dict):
            vo = m["voice"]
            return {
                "file_id": vo["file_id"],
                "file_size": int(vo.get("file_size") or 0),
                "ext": ".ogg",
                "title": "voice_message",
                "is_video": False,
            }
        doc = m.get("document")
        if isinstance(doc, dict):
            mime = (doc.get("mime_type") or "").lower()
            fn = doc.get("file_name") or ""
            low = fn.lower()
            if low == "cookies.txt":
                continue
            if mime.startswith("video/") or low.endswith((".mp4", ".mkv", ".mov", ".webm", ".avi")):
                return {
                    "file_id": doc["file_id"],
                    "file_size": int(doc.get("file_size") or 0),
                    "ext": os.path.splitext(fn)[1] or ".mp4",
                    "title": os.path.splitext(fn)[0] or "video",
                    "is_video": True,
                }
            if mime.startswith("audio/") or low.endswith((".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus")):
                return {
                    "file_id": doc["file_id"],
                    "file_size": int(doc.get("file_size") or 0),
                    "ext": os.path.splitext(fn)[1] or ".mp3",
                    "title": os.path.splitext(fn)[0] or "audio",
                    "is_video": False,
                }
    return None


def is_allowed(chat_id: int, cfg: Dict[str, Any]) -> bool:
    return not cfg["ALLOWED_IDS"] or chat_id in cfg["ALLOWED_IDS"]


def is_admin(chat_id: int, cfg: Dict[str, Any]) -> bool:
    if cfg["ADMIN_IDS"]:
        return chat_id in cfg["ADMIN_IDS"]
    if cfg["ALLOWED_IDS"]:
        return chat_id in cfg["ALLOWED_IDS"]
    return True


def parse_clip_args(text: str) -> Tuple[Optional[int], Optional[int], Optional[str]]:
    """Parse `/cat 0:15 0:45 <url>` hoặc `/gif [0:10 0:18] <url>`."""
    urls = extract_urls(text)
    url = urls[0] if urls else None
    tokens = text.split()[1:]
    times: List[int] = []
    for tok in tokens:
        if tok.startswith(("http://", "https://")):
            continue
        sec = parse_timecode(tok)
        if sec is not None:
            times.append(sec)
            if len(times) == 2:
                break
    if len(times) == 2:
        return times[0], times[1], url
    return None, None, url


def run_ocr_worker(tg: TelegramClient, cfg: Dict[str, Any], chat_id: int,
                   file_id: str, ext: str, msg_id: Optional[int] = None) -> None:
    if msg_id:
        tg.edit_text(chat_id, msg_id, "📝 Đang nhận diện chữ Tiếng Việt / Anh (Tesseract OCR)...", reply_markup={"inline_keyboard": []})
    else:
        msg_id = tg.send_text(chat_id, "📝 Đang nhận diện chữ Tiếng Việt / Anh (Tesseract OCR)...")

    work_dir = os.path.join(cfg["TMP_DIR_ABS"], f"ocr_{int(time.time() * 1000)}")
    os.makedirs(work_dir, exist_ok=True)
    try:
        img_path = os.path.join(work_dir, f"img{ext}")
        ok, err = tg.download_tg_file(file_id, img_path)
        if not ok:
            tg.edit_text(chat_id, msg_id, f"❌ Tải ảnh lỗi: {err}")
            return
        ok_ocr, result = tools_mod.run_ocr_image(img_path, cfg["TMP_DIR_ABS"])
        if not ok_ocr:
            tg.edit_text(chat_id, msg_id, result)
            return
        if len(result) <= 3800:
            tg.edit_text(chat_id, msg_id, f"📝 KẾT QUẢ OCR:\n\n{result}")
        else:
            txt_fp = os.path.join(work_dir, "ocr_result.txt")
            with open(txt_fp, "w", encoding="utf-8") as f:
                f.write(result + "\n")
            tg.send_document(chat_id, txt_fp, caption=f"📝 Kết quả OCR ({len(result)} ký tự)")
            tg.delete_message(chat_id, msg_id)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def run_qr_decode_worker(tg: TelegramClient, cfg: Dict[str, Any], chat_id: int,
                         file_id: str, ext: str, msg_id: Optional[int] = None) -> None:
    if msg_id:
        tg.edit_text(chat_id, msg_id, "🔳 Đang quét mã QR / Barcode...", reply_markup={"inline_keyboard": []})
    else:
        msg_id = tg.send_text(chat_id, "🔳 Đang quét mã QR / Barcode...")

    work_dir = os.path.join(cfg["TMP_DIR_ABS"], f"qrd_{int(time.time() * 1000)}")
    os.makedirs(work_dir, exist_ok=True)
    try:
        img_path = os.path.join(work_dir, f"qr{ext}")
        ok, err = tg.download_tg_file(file_id, img_path)
        if not ok:
            tg.edit_text(chat_id, msg_id, f"❌ Tải ảnh lỗi: {err}")
            return
        ok_qr, decoded = tools_mod.decode_qr_image(img_path)
        if ok_qr:
            tg.edit_text(chat_id, msg_id, f"✅ Nội dung mã quét được:\n\n{decoded}")
        else:
            tg.edit_text(chat_id, msg_id, decoded)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def run_qr_generate_worker(tg: TelegramClient, cfg: Dict[str, Any], chat_id: int, content: str) -> None:
    work_dir = os.path.join(cfg["TMP_DIR_ABS"], f"qrg_{int(time.time() * 1000)}")
    os.makedirs(work_dir, exist_ok=True)
    try:
        out_png = os.path.join(work_dir, "qrcode.png")
        ok, err = tools_mod.generate_qr_image(content, out_png)
        if not ok:
            tg.send_text(chat_id, f"❌ Tạo mã QR lỗi: {err}")
            return
        tg.send_action(chat_id, "upload_photo")
        ok_s, err_s = tg.send_photo_group(chat_id, [out_png], caption=f"🔳 QR: {content[:200]}")
        if not ok_s:
            tg.send_text(chat_id, f"❌ Gửi ảnh QR lỗi: {err_s}")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def run_tts_worker(tg: TelegramClient, cfg: Dict[str, Any], chat_id: int, text: str) -> None:
    msg_id = tg.send_text(chat_id, "🗣 Đang chuyển văn bản thành giọng nói MP3...")
    work_dir = os.path.join(cfg["TMP_DIR_ABS"], f"tts_{int(time.time() * 1000)}")
    os.makedirs(work_dir, exist_ok=True)
    try:
        out_mp3 = os.path.join(work_dir, "tts_voice.mp3")
        ok, engine = tools_mod.synthesize_tts_mp3(text, out_mp3, voice=cfg.get("TTS_VOICE", "vi-VN-HoaiMyNeural"))
        if not ok:
            tg.edit_text(chat_id, msg_id, f"❌ {engine}")
            return
        dur = probe_media_info(out_mp3).get("duration")
        tg.send_action(chat_id, "upload_audio")
        preview = text[:80] + ("..." if len(text) > 80 else "")
        ok_s, err_s = tg.send_audio(
            chat_id, out_mp3,
            caption=f"🗣 {preview}\n🎙 Nguồn giọng: {engine}",
            title=preview[:60], performer=engine, duration=dur,
        )
        if ok_s:
            tg.delete_message(chat_id, msg_id)
        else:
            tg.edit_text(chat_id, msg_id, f"❌ Gửi audio lỗi: {err_s}")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def build_schedule_view(chat_id: int, scheduler: tools_mod.DownloadScheduler) -> Tuple[str, dict]:
    items = scheduler.list_for_chat(chat_id)
    if not items:
        return "⏰ Hiện chưa có lịch hẹn tải nào.\n💡 Dùng: /hen 02:00 <link> hoặc /hen 30m <link>", {"inline_keyboard": []}
    lines = ["⏰ DANH SÁCH HẸN GIỜ TẢI:\n"]
    rows = []
    for idx, it in enumerate(items, 1):
        lbl = MODE_LABELS.get(it["mode"], it["mode"])
        short_u = it["url"] if len(it["url"]) <= 48 else it["url"][:45] + "..."
        lines.append(f"{idx}. [{it['run_str']}] {lbl}\n   {short_u}")
        rows.append([{"text": f"🗑 Hủy hẹn #{idx} ({it['run_str']})", "callback_data": f"sdel:{it['id']}"}])
    rows.append([{"text": "❌ Đóng", "callback_data": "dismiss:0"}])
    return "\n".join(lines), {"inline_keyboard": rows}


def run_youtube_search(tg: TelegramClient, cfg: Dict[str, Any], chat_id: int, query: str,
                       pending: Dict[str, str], pending_lock: threading.Lock,
                       next_key_fn) -> None:
    """Tìm top 5 video YouTube bằng yt-dlp ytsearch5 và hiển thị nút chọn nhanh."""
    msg_id = tg.send_text(chat_id, f"🔍 Đang tìm trên YouTube: {query}...")
    try:
        cmd = ["yt-dlp", "--flat-playlist", "--dump-single-json", "--no-warnings"]
        cpath = cfg["COOKIES_ABS"]
        if os.path.exists(cpath) and os.path.getsize(cpath) > 0:
            cmd.extend(["--cookies", cpath])
        cmd.append(f"ytsearch5:{query}")
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if r.returncode != 0:
            tg.edit_text(chat_id, msg_id, f"❌ Tìm kiếm thất bại:\n{(r.stderr or r.stdout)[-250:]}")
            return
        data = json.loads(r.stdout or "{}")
        entries = [e for e in (data.get("entries") or []) if isinstance(e, dict)][:5]
        if not entries:
            tg.edit_text(chat_id, msg_id, f"❌ Không tìm thấy kết quả cho: {query}")
            return

        lines = [f"🔍 Kết quả cho \"{query}\":\n"]
        btn_row = []
        for idx, e in enumerate(entries, 1):
            title = str(e.get("title") or "Không tiêu đề")[:65]
            channel = str(e.get("channel") or e.get("uploader") or "")[:30]
            dur = format_duration(e.get("duration"))
            u = e.get("webpage_url") or e.get("url") or ""
            if u and not u.startswith("http"):
                u = f"https://www.youtube.com/watch?v={u}"
            meta = " • ".join(x for x in (channel, dur) if x)
            lines.append(f"{idx}. {title}" + (f"\n   ({meta})" if meta else ""))
            if u:
                with pending_lock:
                    k = next_key_fn()
                    pending[k] = u
                btn_row.append({"text": f"#{idx}", "callback_data": f"srch:{k}"})

        rows = [btn_row, [{"text": "❌ Đóng", "callback_data": "dismiss:0"}]] if btn_row else []
        lines.append("\n👇 Bấm số bên dưới để chọn định dạng tải:")
        tg.edit_text(chat_id, msg_id, "\n".join(lines), reply_markup={"inline_keyboard": rows})
    except Exception as e:
        tg.edit_text(chat_id, msg_id, f"❌ Lỗi tìm kiếm: {e}")


def run_media_info(tg: TelegramClient, cfg: Dict[str, Any], chat_id: int, url: str,
                   pending: Dict[str, str], pending_lock: threading.Lock,
                   next_key_fn) -> None:
    """Lấy thông tin video & ước lượng dung lượng các độ phân giải trước khi tải."""
    msg_id = tg.send_text(chat_id, "🔎 Đang kiểm tra thông tin video...")
    try:
        cmd = ["yt-dlp", "--no-playlist", "--dump-single-json", "--no-warnings"]
        cpath = cfg["COOKIES_ABS"]
        if os.path.exists(cpath) and os.path.getsize(cpath) > 0:
            cmd.extend(["--cookies", cpath])
        cmd.append(url)
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if r.returncode != 0:
            tg.edit_text(chat_id, msg_id, f"❌ Không đọc được thông tin link:\n{(r.stderr or r.stdout)[-250:]}")
            return
        d = json.loads(r.stdout or "{}")
        title = str(d.get("title") or "Không tiêu đề")[:140]
        uploader = str(d.get("uploader") or d.get("channel") or "N/A")[:50]
        dur = format_duration(d.get("duration")) or "N/A"
        views = d.get("view_count")
        views_str = f"{int(views):,}" if isinstance(views, (int, float)) else "N/A"

        fmts = d.get("formats") or []
        best_audio_sz = 0
        height_sz: Dict[int, int] = {}
        for f in fmts:
            sz = f.get("filesize") or f.get("filesize_approx") or 0
            if not sz:
                continue
            vcodec = f.get("vcodec") or "none"
            acodec = f.get("acodec") or "none"
            h = f.get("height") or 0
            if vcodec == "none" and acodec != "none":
                best_audio_sz = max(best_audio_sz, int(sz))
            elif vcodec != "none" and h:
                bucket = 1080 if h >= 1000 else (720 if h >= 680 else (480 if h >= 440 else 360))
                total_sz = int(sz) + (0 if acodec != "none" else best_audio_sz)
                height_sz[bucket] = max(height_sz.get(bucket, 0), total_sz)

        size_lines = []
        for h in (1080, 720, 480, 360):
            if h in height_sz:
                size_lines.append(f"• {h}p: ~{height_sz[h] / (1024 * 1024):.1f} MB")
        if best_audio_sz:
            size_lines.append(f"• Audio: ~{best_audio_sz / (1024 * 1024):.1f} MB")

        with pending_lock:
            k = next_key_fn()
            pending[k] = url

        info_text = (
            f"ℹ️ THÔNG TIN VIDEO\n"
            f"📌 {title}\n"
            f"👤 Kênh: {uploader}\n"
            f"⏱ Thời lượng: {dur} • 👁 Lượt xem: {views_str}\n"
            + ("\n📦 Dung lượng ước tính:\n" + "\n".join(size_lines) if size_lines else "")
            + "\n\n👇 Chọn định dạng để tải ngay:"
        )
        tg.edit_text(chat_id, msg_id, info_text, reply_markup=build_format_keyboard(k, url))
    except Exception as e:
        tg.edit_text(chat_id, msg_id, f"❌ Lỗi xem thông tin: {e}")


def build_saved_files_view(cfg: Dict[str, Any], file_map: Dict[str, str],
                           map_lock: threading.Lock, next_key_fn) -> Tuple[str, dict]:
    """Liệt kê tối đa 10 file mới nhất trong SAVE_DIR kèm nút gửi lại & xóa."""
    save_dir = cfg["SAVE_DIR"]
    if not os.path.exists(save_dir):
        return f"📂 Thư mục {save_dir} chưa có file nào.", {"inline_keyboard": []}
    try:
        entries = []
        for e in os.scandir(save_dir):
            if e.is_file():
                st = e.stat()
                entries.append((st.st_mtime, e.name, e.path, st.st_size))
    except OSError as e:
        return f"❌ Không đọc được {save_dir}: {e}", {"inline_keyboard": []}

    if not entries:
        return f"📂 Thư mục {save_dir} đang trống.", {"inline_keyboard": []}

    entries.sort(key=lambda x: x[0], reverse=True)
    total_mb = sum(x[3] for x in entries) / (1024 * 1024)
    lines = [f"📂 FILE ĐÃ LƯU ({len(entries)} file • {total_mb:.1f} MB)\n{save_dir}\n"]
    rows = []

    for idx, (_, name, path, sz) in enumerate(entries[:10], 1):
        mb = sz / (1024 * 1024)
        short_name = name if len(name) <= 42 else name[:39] + "..."
        lines.append(f"{idx}. {short_name} ({mb:.1f} MB)")
        with map_lock:
            k = next_key_fn()
            file_map[k] = path
            while len(file_map) > 100:
                file_map.pop(next(iter(file_map)))
        btn_row = []
        if mb <= cfg["TG_LIMIT_MB"]:
            btn_row.append({"text": f"📤 Gửi #{idx}", "callback_data": f"fsend:{k}"})
        btn_row.append({"text": f"🗑 Xóa #{idx}", "callback_data": f"fdel:{k}"})
        rows.append(btn_row)

    rows.append([
        {"text": "🔄 Làm mới", "callback_data": "fref:0"},
        {"text": "❌ Đóng", "callback_data": "dismiss:0"},
    ])
    return "\n".join(lines), {"inline_keyboard": rows}


def build_history_view(chat_id: int, history: HistoryStore, pending: Dict[str, str],
                       pending_lock: threading.Lock, next_key_fn) -> Tuple[str, dict]:
    items = history.recent(chat_id, limit=10)
    if not items:
        return "🕘 Chưa có lịch sử tải nào.", {"inline_keyboard": []}

    lines = ["🕘 10 LƯỢT TẢI GẦN NHẤT:\n"]
    btn_row = []
    for idx, it in enumerate(items, 1):
        ts_str = datetime.fromtimestamp(it.get("ts", 0)).strftime("%d/%m %H:%M")
        title = it.get("title") or it.get("url", "")[:45]
        mode_lbl = MODE_LABELS.get(it.get("mode", ""), it.get("mode", ""))
        sz = f" • {it['size_mb']:.1f}MB" if it.get("size_mb") else ""
        lines.append(f"{idx}. {title[:55]}\n   {mode_lbl}{sz} ({ts_str})")
        if idx <= 5 and it.get("url"):
            with pending_lock:
                k = next_key_fn()
                pending[k] = it["url"]
            btn_row.append({"text": f"🔄 #{idx}", "callback_data": f"srch:{k}"})

    rows = []
    if btn_row:
        lines.append("\n👇 Bấm số để mở lại menu tải cho 5 mục gần nhất:")
        rows.append(btn_row)
    rows.append([{"text": "❌ Đóng", "callback_data": "dismiss:0"}])
    return "\n".join(lines), {"inline_keyboard": rows}


def run_update_tools(tg: TelegramClient, chat_id: int) -> None:
    msg_id = tg.send_text(chat_id, "🔄 Đang cập nhật bộ công cụ Python (yt-dlp, gallery-dl, gtts, segno, edge-tts)...")
    old_ver = get_tool_version(["yt-dlp", "--version"]) or "chưa có"
    results = []
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-U", "yt-dlp", "gallery-dl", "gtts", "segno"],
            capture_output=True, text=True, timeout=300,
        )
        new_ver = get_tool_version(["yt-dlp", "--version"]) or "lỗi"
        if r.returncode == 0:
            results.append(f"✅ yt-dlp: {old_ver} → {new_ver}")
            results.append("✅ gallery-dl, gtts, segno: đã cập nhật")
        else:
            results.append(f"❌ Cập nhật pip lỗi:\n{(r.stderr or r.stdout)[-200:]}")
    except Exception as e:
        results.append(f"❌ Lỗi cập nhật: {e}")

    if tools_mod.has_edge_tts():
        try:
            subprocess.run([sys.executable, "-m", "pip", "install", "-U", "edge-tts"], capture_output=True, timeout=180)
            results.append("✅ edge-tts (giọng đọc Neural): đã cập nhật")
        except Exception:
            pass

    tg.edit_text(chat_id, msg_id, "\n".join(results))


def build_status_text(cfg: Dict[str, Any], dm: DownloadManager,
                      scheduler: tools_mod.DownloadScheduler, started_at: float) -> str:
    running, queued = dm.get_stats()
    uptime_s = int(time.time() - started_at)
    h, rem = divmod(uptime_s, 3600)
    m, s = divmod(rem, 60)

    try:
        du = shutil.disk_usage(ROOT_DIR)
        free_gb = du.free / (1024 ** 3)
        total_gb = du.total / (1024 ** 3)
        disk_str = f"{free_gb:.1f} / {total_gb:.1f} GB trống"
    except OSError:
        disk_str = "N/A"

    ytdlp_v = get_tool_version(["yt-dlp", "--version"]) or "❌ Chưa cài"
    ffmpeg_v = get_ffmpeg_diag()
    aria_str = "⚡ Bật (16x)" if (tools_mod.has_aria2() and cfg.get("USE_ARIA2", True)) else ("⏸ Tắt" if tools_mod.has_aria2() else "Chưa cài")
    sb_str = "✅ Bật" if cfg.get("SPONSORBLOCK") else "⏸ Tắt"
    cookies_ok = "✅ Đang bật" if (os.path.exists(cfg["COOKIES_ABS"]) and os.path.getsize(cfg["COOKIES_ABS"]) > 0) else "Không có"

    return (
        "📊 TRẠNG THÁI SIÊU BOT TERMUX v4\n"
        f"⏱ Uptime bot: {h}h {m}m {s}s\n"
        f"⬇️ Đang tải: {running}/{cfg['MAX_CONCURRENT']} • Hàng đợi: {queued} • Hẹn giờ: {scheduler.count_all()}\n"
        f"🔋 Pin: {get_battery_text()}\n"
        f"💾 Bộ nhớ: {disk_str}\n"
        f"🛠 yt-dlp: {ytdlp_v} • ffmpeg: {ffmpeg_v}\n"
        f"🚀 Turbo aria2c: {aria_str} • SponsorBlock: {sb_str}\n"
        f"🍪 cookies.txt: {cookies_ok}\n"
        f"🔒 Whitelist: {len(cfg['ALLOWED_IDS']) if cfg['ALLOWED_IDS'] else 'Mở (dùng /lock để khóa)'}\n"
        "💡 Gõ /phone để xem chi tiết RAM, IP, OCR, QR, TTS, Cloud..."
    )


HELP_TEXT = (
    "🎬 SIÊU BOT MEDIA & TERMUX STUDIO v4\n\n"
    "📌 1. Tải Video / Nhạc / Spotify / File 16 luồng:\n"
    "• Dán link bất kỳ (TikTok, YT, FB, IG, X, Spotify...) → hiện menu chọn chất lượng & hiệu ứng\n"
    "• /tai <link> | /v720 <link> | /v480 <link> | /small <link>\n"
    "• /mp3 <link> → tải MP3 tự nhúng ảnh bìa & tên ca sĩ\n"
    "• /spotify <link> → tải nhạc chuẩn từ link Spotify + bìa gốc\n"
    "• /aria <link_hoặc_magnet> | /arialuu <link> → kéo mọi file 16 luồng (aria2c)\n"
    "• /luu <link> → lưu thẳng vào /sdcard/Download/BotVideo\n"
    "• /anh <link> | /thumb <link> → tải slideshow ảnh / lấy ảnh bìa HD\n"
    "• /pl <link> | /plmp3 <link> → tải cả Playlist\n\n"
    "🎛 2. Phòng Thu Audio FX & Biến Đổi File Ngay Trong Chat:\n"
    "• Gửi thẳng ảnh / video / voice vào bot (hoặc Reply kèm lệnh):\n"
    "• /bass | /slowed | /nightcore | /fx8d | /nhacchuong [link hoặc reply]\n"
    "• /tomp3 (tách MP3) | /nen (nén video gửi Zalo) | /togif (đổi sang GIF)\n"
    "• /cat 0:15 0:45 <link> | /gif [0:10 0:18] <link> | /sub <link> | /info <link>\n\n"
    "🧠 3. Đồ Chơi Tích Hợp (Tìm nhạc, OCR, QR, Giọng đọc, Hẹn giờ):\n"
    "• /tim <từ khóa> | /nhac <tên bài> → tìm & tải không cần link\n"
    "• /ocr (reply ảnh) → bóc chữ Tiếng Việt + Anh (Tesseract)\n"
    "• /qr <nội dung> | /quetqr (reply ảnh) → tạo & quét mã QR / Barcode\n"
    "• /tts <văn bản> (hoặc reply tin nhắn) | /voice → đọc chữ thành MP3 (Hoài My / Nam Minh)\n"
    "• /hen <02:00 hoặc 30m> <link> | /lichhen → hẹn giờ tải tự động\n\n"
    "📱 4. Trạm Điều Khiển Điện Thoại & Quản Trị:\n"
    "• /phone → xem RAM, Pin, Wi-Fi/IP, Uptime & trạng thái toàn bộ tool\n"
    "• /clip | /setclip <chữ> → đọc/ghi Clipboard điện thoại từ xa\n"
    "• /speak <câu> | /torch on|off | /findphone → phát loa, bật đèn pin, rung tìm máy\n"
    "• /turbo (bật/tắt aria2 16x) | /sponsor (tự cắt quảng cáo YT) | /setcloud <remote:Folder>\n"
    "• /files | /history | /lock | /unlock | /status | /update | /clean | /cancel"
)


# ============================ VÒNG LẶP CHÍNH ============================

def main() -> None:
    trim_log_if_large(LOG_PATH)
    acquire_single_instance_lock(PID_PATH)

    cfg = load_config(CONFIG_PATH)
    if not cfg["TELE_TOKEN"] or cfg["TELE_TOKEN"] == "YOUR_BOT_TOKEN_HERE":
        print(f"❌ Thiếu TELE_TOKEN! Hãy mở {CONFIG_PATH} và điền token bot Telegram của bạn.")
        sys.exit(1)

    removed, freed_mb = cleanup_stale_tmp(cfg["TMP_DIR_ABS"])
    if removed:
        print(f"[Dọn rác] Đã xóa {removed} mục tạm cũ ({freed_mb:.1f} MB).")

    tg = TelegramClient(cfg["TELE_TOKEN"])
    history = HistoryStore(HISTORY_PATH)
    dm = DownloadManager(cfg, tg, history=history)
    scheduler = tools_mod.DownloadScheduler(
        enqueue_cb=lambda cid, u, m: dm.enqueue(cid, u, mode=m),
        notify_cb=lambda cid, txt: tg.send_text(cid, txt),
        store_path=SCHEDULE_PATH,
    )
    started_at = time.time()

    pending: Dict[str, str] = {}
    media_pending: Dict[str, Dict[str, Any]] = {}
    file_map: Dict[str, str] = {}
    awaiting_input: Dict[int, str] = {}
    state_lock = threading.Lock()
    seq_box = [0]
    stop_flag = threading.Event()

    def next_key() -> str:
        seq_box[0] += 1
        return f"{int(time.time()) % 100000}_{seq_box[0]}"

    if tg.set_my_commands(BOT_COMMANDS):
        print(f"[Menu] Đã đăng ký {len(BOT_COMMANDS)} lệnh vào menu '/' của Telegram.")
    else:
        print("[Cảnh báo] Chưa đăng ký được menu lệnh '/' (vẫn gõ lệnh bình thường).")

    def _handle_signal(signum, _frame):
        print(f"\n[Thoát] Nhận tín hiệu {signum}, đang dừng bot...")
        stop_flag.set()
        scheduler.shutdown()
        dm.shutdown()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    offset = 0
    try:
        r = requests.get(f"{tg.base}/getUpdates", timeout=10).json()
        if r.get("result"):
            offset = r["result"][-1]["update_id"] + 1
    except Exception:
        pass

    print(
        f"[{datetime.now().strftime('%H:%M:%S')}] Siêu Bot Termux v4.1 đã sẵn sàng! "
        f"(MAX_CONCURRENT={cfg['MAX_CONCURRENT']}, aria2={tools_mod.has_aria2()}, yt-dlp={get_tool_version(['yt-dlp', '--version'])})"
    )

    while not stop_flag.is_set():
        try:
            r = requests.get(
                f"{tg.base}/getUpdates",
                params={"offset": offset, "timeout": 25},
                timeout=35,
            ).json()

            for u in r.get("result", []):
                offset = u["update_id"] + 1

                # 1. Xử lý bấm nút Inline Keyboard
                if "callback_query" in u:
                    cb = u["callback_query"]
                    cb_id = cb.get("id", "")
                    data = cb.get("data", "")
                    msg_cb = cb.get("message") or {}
                    chat_id = (msg_cb.get("chat") or {}).get("id")
                    msg_id = msg_cb.get("message_id")

                    if not chat_id or not is_allowed(chat_id, cfg):
                        tg.answer_callback(cb_id, "⛔ Không có quyền.")
                        continue

                    if ":" not in data:
                        tg.answer_callback(cb_id)
                        continue

                    action, key = data.split(":", 1)
                    if action == "cancel":
                        ok = dm.cancel_job(key, chat_id=chat_id)
                        tg.answer_callback(cb_id, "Đã hủy!" if ok else "Tác vụ đã kết thúc.")
                        continue

                    if action == "dismiss":
                        with state_lock:
                            pending.pop(key, None)
                            media_pending.pop(key, None)
                        tg.answer_callback(cb_id)
                        tg.delete_message(chat_id, msg_id)
                        continue

                    if action == "sdel":
                        ok = scheduler.remove(key, chat_id=chat_id)
                        tg.answer_callback(cb_id, "🗑 Đã hủy lịch hẹn!" if ok else "Lịch hẹn không tồn tại.")
                        txt, kb = build_schedule_view(chat_id, scheduler)
                        tg.edit_text(chat_id, msg_id, txt, reply_markup=kb)
                        continue

                    if action == "fxmenu":
                        with state_lock:
                            url = pending.get(key)
                        if not url:
                            tg.answer_callback(cb_id, "Link đã hết hạn, hãy gửi lại.")
                            continue
                        tg.answer_callback(cb_id, "🎛 Chọn hiệu ứng âm thanh")
                        short_url = url if len(url) <= 70 else url[:67] + "..."
                        tg.edit_text(chat_id, msg_id, f"🎛 Chọn hiệu ứng Audio FX:\n{short_url}", reply_markup=build_fx_keyboard(key))
                        continue

                    if action == "fxback":
                        with state_lock:
                            url = pending.get(key)
                        if not url:
                            tg.answer_callback(cb_id, "Link đã hết hạn.")
                            continue
                        tg.answer_callback(cb_id)
                        short_url = url if len(url) <= 70 else url[:67] + "..."
                        tg.edit_text(chat_id, msg_id, f"📥 Chọn định dạng tải:\n{short_url}", reply_markup=build_format_keyboard(key, url))
                        continue

                    if action in ("fxmenu_sp_bass", "fxmenu_sp_slowed"):
                        with state_lock:
                            url = pending.pop(key, None)
                        if not url:
                            tg.answer_callback(cb_id, "Link đã hết hạn.")
                            continue
                        fx_mode = "fx_bass" if action.endswith("bass") else "fx_slowed"
                        tg.answer_callback(cb_id, "🎛 Bắt đầu xử lý Spotify FX!")
                        dm.enqueue(chat_id, url, mode=fx_mode, msg_id=msg_id)
                        continue

                    if action in ("img_ocr", "img_qr"):
                        with state_lock:
                            info = media_pending.pop(key, None)
                        if not info:
                            tg.answer_callback(cb_id, "Ảnh đã xử lý hoặc hết hạn.")
                            continue
                        tg.answer_callback(cb_id, "Đang xử lý ảnh...")
                        worker = run_ocr_worker if action == "img_ocr" else run_qr_decode_worker
                        threading.Thread(
                            target=worker,
                            args=(tg, cfg, chat_id, info["file_id"], info["ext"], msg_id),
                            daemon=True,
                        ).start()
                        continue

                    if action.startswith("m_"):
                        with state_lock:
                            minfo = media_pending.pop(key, None)
                        if not minfo:
                            tg.answer_callback(cb_id, "File đã xử lý hoặc hết hạn.")
                            continue
                        if minfo["file_size"] > 20 * 1024 * 1024:
                            tg.answer_callback(cb_id, "File > 20MB!")
                            tg.edit_text(
                                chat_id, msg_id,
                                f"⚠️ Telegram giới hạn Bot chỉ tải ngược được file có sẵn trong chat tối đa 20 MB "
                                f"(file này {minfo['file_size'] / (1024*1024):.1f} MB). Hãy gửi bằng link nhé!",
                                reply_markup={"inline_keyboard": []},
                            )
                            continue
                        m_map = {
                            "m_tomp3": "tg_tomp3",
                            "m_nen": "tg_compress",
                            "m_gif": "tg_togif",
                            "m_bass": "fx_bass",
                            "m_slowed": "fx_slowed",
                            "m_nc": "fx_nightcore",
                            "m_8d": "fx_8d",
                            "m_ring": "fx_ringtone",
                        }
                        target_mode = m_map.get(action, "tg_tomp3")
                        tg.answer_callback(cb_id, f"Bắt đầu: {MODE_LABELS.get(target_mode, target_mode)}")
                        dm.enqueue(
                            chat_id, "tg://file", mode=target_mode, msg_id=msg_id,
                            extra={"tg_file_id": minfo["file_id"], "tg_ext": minfo["ext"], "title": minfo["title"]},
                        )
                        continue

                    if action == "srch":
                        with state_lock:
                            url = pending.get(key)
                            if url:
                                k2 = next_key()
                                pending[k2] = url
                                while len(pending) > 100:
                                    pending.pop(next(iter(pending)))
                            else:
                                k2 = ""
                        if not url:
                            tg.answer_callback(cb_id, "Kết quả đã hết hạn, hãy tìm lại.")
                            continue
                        tg.answer_callback(cb_id, "Đã chọn!")
                        short_url = url if len(url) <= 70 else url[:67] + "..."
                        tg.edit_text(
                            chat_id, msg_id,
                            f"📥 Chọn định dạng tải:\n{short_url}",
                            reply_markup=build_format_keyboard(k2, url),
                        )
                        continue

                    if action == "fref":
                        tg.answer_callback(cb_id, "Đã làm mới!")
                        txt, kb = build_saved_files_view(cfg, file_map, state_lock, next_key)
                        tg.edit_text(chat_id, msg_id, txt, reply_markup=kb)
                        continue

                    if action == "fdel":
                        with state_lock:
                            fpath = file_map.pop(key, None)
                        if fpath and os.path.exists(fpath):
                            try:
                                os.remove(fpath)
                                tg.answer_callback(cb_id, f"🗑 Đã xóa {os.path.basename(fpath)[:30]}")
                            except OSError as e:
                                tg.answer_callback(cb_id, f"Lỗi xóa: {e}")
                        else:
                            tg.answer_callback(cb_id, "File không còn tồn tại.")
                        txt, kb = build_saved_files_view(cfg, file_map, state_lock, next_key)
                        tg.edit_text(chat_id, msg_id, txt, reply_markup=kb)
                        continue

                    if action == "fsend":
                        with state_lock:
                            fpath = file_map.get(key)
                        if not fpath or not os.path.exists(fpath):
                            tg.answer_callback(cb_id, "File không còn tồn tại.")
                            continue
                        tg.answer_callback(cb_id, "📤 Đang gửi file...")

                        def _send_saved(cid=chat_id, fp=fpath):
                            ext = os.path.splitext(fp)[1].lower()
                            name = os.path.basename(fp)
                            mb = os.path.getsize(fp) / (1024 * 1024)
                            if mb > cfg["TG_LIMIT_MB"]:
                                tg.send_text(cid, f"⚠️ File {name} nặng {mb:.1f} MB (>50 MB).")
                                return
                            if ext in (".mp3", ".m4a", ".opus"):
                                ok, err = tg.send_audio(cid, fp, caption=f"🎵 {name}")
                            elif ext in (".mp4", ".mkv", ".webm", ".mov"):
                                probed = probe_media_info(fp)
                                ok, err = tg.send_video(
                                    cid, fp, caption=f"🎬 {name}",
                                    width=probed.get("width"), height=probed.get("height"),
                                    duration=probed.get("duration"),
                                )
                            else:
                                ok, err = tg.send_document(cid, fp, caption=f"📄 {name}")
                            if not ok:
                                tg.send_text(cid, f"❌ Gửi file lỗi: {err}")

                        threading.Thread(target=_send_saved, daemon=True).start()
                        continue

                    with state_lock:
                        url = pending.pop(key, None)
                    if not url:
                        tg.answer_callback(cb_id, "Link đã xử lý hoặc hết hạn.")
                        tg.edit_text(
                            chat_id, msg_id,
                            "⚠️ Link đã xử lý hoặc hết hạn, vui lòng gửi lại.",
                            reply_markup={"inline_keyboard": []},
                        )
                        continue

                    tg.answer_callback(cb_id, f"Bắt đầu: {MODE_LABELS.get(action, action)}")
                    dm.enqueue(chat_id, url, mode=action, msg_id=msg_id)
                    continue

                # 2. Xử lý tin nhắn & tài liệu
                msg = u.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                if not chat_id:
                    continue

                text = (msg.get("text") or msg.get("caption") or "").strip()

                if text.startswith("/myid"):
                    tg.send_text(chat_id, f"🆔 Chat ID của bạn là: {chat_id}")
                    continue

                if not is_allowed(chat_id, cfg):
                    tg.send_text(chat_id, f"⛔ Bạn không có quyền dùng bot này.\nChat ID: {chat_id}")
                    continue

                # Nhận file cookies.txt trực tiếp từ Telegram (Admin)
                doc = msg.get("document")
                if doc:
                    fname = (doc.get("file_name") or "").lower()
                    if fname == "cookies.txt" or text.startswith("/cookies"):
                        if not is_admin(chat_id, cfg):
                            tg.send_text(chat_id, "⛔ Chỉ admin mới được cập nhật cookies.txt.")
                            continue
                        ok, err = tg.download_tg_file(doc["file_id"], cfg["COOKIES_ABS"])
                        if ok:
                            tg.send_text(chat_id, f"✅ Đã cập nhật cookies.txt ({doc.get('file_size', 0)} bytes).")
                        else:
                            tg.send_text(chat_id, f"❌ Lưu cookies.txt lỗi: {err}")
                        continue

                # Nếu người dùng gửi thẳng Ảnh hoặc Video/Audio/Voice không kèm chữ -> bung menu Studio tương ứng!
                if not text:
                    img_attach = extract_tg_image(msg, check_reply=False)
                    if img_attach:
                        fid, fsz, fext = img_attach
                        with state_lock:
                            k = next_key()
                            media_pending[k] = {"file_id": fid, "file_size": fsz, "ext": fext}
                            while len(media_pending) > 100:
                                media_pending.pop(next(iter(media_pending)))
                        tg.send_text(chat_id, "🖼 Bạn muốn xử lý ảnh này thế nào?", reply_markup=build_tg_image_keyboard(k))
                        continue

                    med_attach = extract_tg_media(msg, check_reply=False)
                    if med_attach:
                        with state_lock:
                            k = next_key()
                            media_pending[k] = med_attach
                            while len(media_pending) > 100:
                                media_pending.pop(next(iter(media_pending)))
                        sz_mb = med_attach["file_size"] / (1024 * 1024)
                        tg.send_text(
                            chat_id,
                            f"🎛 Chọn công cụ xử lý cho {med_attach['title'][:45]} ({sz_mb:.1f} MB):",
                            reply_markup=build_tg_media_keyboard(k, is_video=med_attach["is_video"]),
                        )
                        continue
                    continue

                # Xử lý bấm nút từ Bàn phím 4 ô vuông (Reply Keyboard)
                if text == REPLY_BTN_STATUS:
                    awaiting_input.pop(chat_id, None)
                    tg.send_text(chat_id, build_status_text(cfg, dm, scheduler, started_at), reply_markup=build_main_reply_keyboard())
                    continue
                if text == REPLY_BTN_PHONE:
                    awaiting_input.pop(chat_id, None)
                    tg.send_text(chat_id, tools_mod.build_phone_dashboard(cfg, get_battery_text, get_ffmpeg_diag))
                    continue
                if text == REPLY_BTN_FILES:
                    awaiting_input.pop(chat_id, None)
                    txt, kb = build_saved_files_view(cfg, file_map, state_lock, next_key)
                    tg.send_text(chat_id, txt, reply_markup=kb)
                    continue
                if text == REPLY_BTN_HISTORY:
                    awaiting_input.pop(chat_id, None)
                    txt, kb = build_history_view(chat_id, history, pending, state_lock, next_key)
                    tg.send_text(chat_id, txt, reply_markup=kb)
                    continue
                if text == REPLY_BTN_TIM:
                    awaiting_input[chat_id] = "tim"
                    tg.send_text(chat_id, "🔍 Nhập từ khóa muốn tìm trên YouTube (hoặc gõ /cancel để hủy):")
                    continue
                if text == REPLY_BTN_NHAC:
                    awaiting_input[chat_id] = "nhac"
                    tg.send_text(chat_id, "🎵 Nhập tên bài hát muốn tải thẳng MP3 (hoặc gõ /cancel để hủy):")
                    continue
                if text == REPLY_BTN_QR:
                    awaiting_input[chat_id] = "qr"
                    tg.send_text(chat_id, "🔳 Gửi nội dung hoặc link muốn tạo mã QR (hoặc gõ /cancel để hủy):")
                    continue
                if text == REPLY_BTN_TTS:
                    awaiting_input[chat_id] = "tts"
                    tg.send_text(chat_id, "🗣 Nhập đoạn văn bản muốn chuyển thành giọng đọc MP3 (hoặc gõ /cancel để hủy):")
                    continue

                # Nếu đang chờ người dùng nhập chữ sau khi bấm nút bàn phím 4 ô vuông
                pending_prompt = awaiting_input.get(chat_id)
                if pending_prompt and not text.startswith("/"):
                    awaiting_input.pop(chat_id, None)
                    if pending_prompt == "tim":
                        threading.Thread(
                            target=run_youtube_search,
                            args=(tg, cfg, chat_id, text, pending, state_lock, next_key),
                            daemon=True,
                        ).start()
                        continue
                    if pending_prompt == "nhac":
                        dm.enqueue(chat_id, f"ytsearch1:{text}", mode="mp3")
                        continue
                    if pending_prompt == "qr":
                        threading.Thread(target=run_qr_generate_worker, args=(tg, cfg, chat_id, text), daemon=True).start()
                        continue
                    if pending_prompt == "tts":
                        threading.Thread(target=run_tts_worker, args=(tg, cfg, chat_id, text), daemon=True).start()
                        continue

                parts = text.split(maxsplit=1)
                cmd_word = parts[0].lower().split("@")[0]
                arg_str = parts[1].strip() if len(parts) > 1 else ""
                reply_msg = msg.get("reply_to_message") if isinstance(msg.get("reply_to_message"), dict) else {}
                reply_text = (reply_msg.get("text") or reply_msg.get("caption") or "").strip()

                if cmd_word.startswith("/"):
                    awaiting_input.pop(chat_id, None)

                if cmd_word in ("/start", "/help"):
                    tg.send_text(chat_id, HELP_TEXT, reply_markup=build_main_reply_keyboard())
                elif cmd_word == "/menu":
                    tg.send_text(
                        chat_id,
                        "⌨️ Đã bật bàn phím 4 ô vuông bên dưới ô chat!\n(Gõ /hide nếu muốn ẩn bàn phím.)",
                        reply_markup=build_main_reply_keyboard(),
                    )
                elif cmd_word == "/hide":
                    tg.send_text(chat_id, "👌 Đã ẩn bàn phím nút bấm (gõ /menu để hiện lại).", reply_markup=build_remove_reply_keyboard())
                elif cmd_word == "/status":
                    tg.send_text(chat_id, build_status_text(cfg, dm, scheduler, started_at))
                elif cmd_word == "/phone":
                    tg.send_text(chat_id, tools_mod.build_phone_dashboard(cfg, get_battery_text, get_ffmpeg_diag))
                elif cmd_word == "/cancel":
                    n = dm.cancel_all_for_chat(chat_id)
                    tg.send_text(chat_id, f"🛑 Đã hủy {n} tác vụ." if n else "ℹ️ Không có tác vụ nào đang chạy.")
                elif cmd_word == "/clean":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                        n, mb = cleanup_stale_tmp(cfg["TMP_DIR_ABS"], skip_prefixes=dm.active_job_prefixes())
                        tg.send_text(chat_id, f"🧹 Đã dọn {n} mục tạm (giải phóng {mb:.1f} MB).")
                elif cmd_word == "/update":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                        threading.Thread(target=run_update_tools, args=(tg, chat_id), daemon=True).start()
                elif cmd_word == "/lock":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                        cfg["ALLOWED_IDS"].add(chat_id)
                        cfg["ADMIN_IDS"].add(chat_id)
                        save_config_access(cfg)
                        tg.send_text(
                            chat_id,
                            f"🔒 Đã khóa bot! Chỉ các ID sau được dùng: {sorted(cfg['ALLOWED_IDS'])}\n"
                            "Dùng /unlock nếu muốn mở lại cho mọi người.",
                        )
                elif cmd_word == "/unlock":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                        cfg["ALLOWED_IDS"].clear()
                        save_config_access(cfg)
                        tg.send_text(chat_id, "🔓 Đã mở khóa bot (mọi người đều có thể dùng).")
                elif cmd_word == "/turbo":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                        cfg["USE_ARIA2"] = not cfg.get("USE_ARIA2", True)
                        save_config_access(cfg)
                        tg.send_text(
                            chat_id,
                            f"🚀 Tăng tốc đa luồng yt-dlp (8 luồng): {'ĐÃ BẬT ⚡' if cfg['USE_ARIA2'] else 'ĐÃ TẮT ⏸'}\n"
                            "ℹ️ Riêng lệnh /aria và /arialuu luôn dùng aria2c 16 luồng.",
                        )
                elif cmd_word == "/sponsor":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                        cfg["SPONSORBLOCK"] = not cfg.get("SPONSORBLOCK", False)
                        save_config_access(cfg)
                        tg.send_text(chat_id, f"🛡 Tự động cắt quảng cáo SponsorBlock (YouTube): {'ĐÃ BẬT ✅' if cfg['SPONSORBLOCK'] else 'ĐÃ TẮT ⏸'}")
                elif cmd_word == "/setcloud":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    elif not arg_str:
                        cur = cfg.get("RCLONE_REMOTE") or "Chưa gán"
                        tg.send_text(
                            chat_id,
                            f"☁️ Rclone Cloud hiện tại: {cur}\n"
                            "• Gán remote: /setcloud gdrive:BotVideo\n"
                            "• Tắt cloud: /setcloud off",
                        )
                    else:
                        cfg["RCLONE_REMOTE"] = "" if arg_str.lower() == "off" else arg_str
                        save_config_access(cfg)
                        tg.send_text(
                            chat_id,
                            f"☁️ Đã lưu Rclone Cloud: {cfg['RCLONE_REMOTE'] or 'TẮT'}",
                        )
                elif cmd_word == "/clip":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                        ok, res = tools_mod.termux_get_clipboard()
                        tg.send_text(chat_id, f"📋 Clipboard điện thoại:\n\n{res}" if ok else res)
                elif cmd_word == "/setclip":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                         clip_txt = arg_str or reply_text
                         if not clip_txt:
                             tg.send_text(chat_id, "⚠️ Cú pháp: /setclip <nội dung> (hoặc reply tin nhắn)")
                         else:
                             _, res = tools_mod.termux_set_clipboard(clip_txt)
                             tg.send_text(chat_id, res)
                elif cmd_word == "/speak":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                        spk_txt = arg_str or reply_text
                        if not spk_txt:
                            tg.send_text(chat_id, "⚠️ Cú pháp: /speak <câu muốn phát ra loa điện thoại>")
                        else:
                            _, res = tools_mod.termux_speak_loud(spk_txt)
                            tg.send_text(chat_id, res)
                elif cmd_word == "/torch":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                        _, res = tools_mod.termux_toggle_torch(arg_str or "on")
                        tg.send_text(chat_id, res)
                elif cmd_word == "/findphone":
                    if not is_admin(chat_id, cfg):
                        tg.send_text(chat_id, "⛔ Chỉ admin mới dùng được lệnh này.")
                    else:
                        _, res = tools_mod.termux_find_phone()
                        tg.send_text(chat_id, res)
                elif cmd_word == "/files":
                    txt, kb = build_saved_files_view(cfg, file_map, state_lock, next_key)
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd_word == "/history":
                    txt, kb = build_history_view(chat_id, history, pending, state_lock, next_key)
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd_word == "/lichhen":
                    txt, kb = build_schedule_view(chat_id, scheduler)
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd_word in ("/hen", "/henmp3"):
                    sp_args = arg_str.split(maxsplit=1)
                    urls = extract_urls(arg_str) or extract_urls(reply_text)
                    run_at = tools_mod.parse_schedule_time(sp_args[0]) if sp_args else None
                    if not run_at or not urls:
                        tg.send_text(
                            chat_id,
                            f"⚠️ Cú pháp: {cmd_word} <HH:MM hoặc 30m/2h> <link>\n"
                            f"Ví dụ:\n• {cmd_word} 02:00 https://youtu.be/...\n• {cmd_word} 45m https://youtu.be/...",
                        )
                    else:
                        h_mode = "mp3" if cmd_word == "/henmp3" else "best"
                        for u_item in urls[:5]:
                            scheduler.add(chat_id, run_at, u_item, mode=h_mode)
                        tg.send_text(
                            chat_id,
                            f"⏰ Đã hẹn tải {len(urls[:5])} link vào lúc {run_at.strftime('%H:%M ngày %d/%m')} "
                            f"({MODE_LABELS[h_mode]}).\nXem / hủy lịch: /lichhen",
                        )
                elif cmd_word == "/ocr":
                    img = extract_tg_image(msg, check_reply=True)
                    if not img:
                        tg.send_text(chat_id, "⚠️ Hãy gửi ảnh kèm chú thích /ocr, hoặc Reply lệnh /ocr vào bức ảnh cần bóc chữ.")
                    else:
                        threading.Thread(
                            target=run_ocr_worker,
                            args=(tg, cfg, chat_id, img[0], img[2], None),
                            daemon=True,
                        ).start()
                elif cmd_word == "/quetqr":
                    img = extract_tg_image(msg, check_reply=True)
                    if not img:
                        tg.send_text(chat_id, "⚠️ Hãy gửi ảnh chứa mã QR kèm /quetqr, hoặc Reply lệnh /quetqr vào ảnh.")
                    else:
                        threading.Thread(
                            target=run_qr_decode_worker,
                            args=(tg, cfg, chat_id, img[0], img[2], None),
                            daemon=True,
                        ).start()
                elif cmd_word == "/qr":
                    qr_txt = arg_str or reply_text
                    if not qr_txt:
                        tg.send_text(chat_id, "⚠️ Cú pháp: /qr <link hoặc văn bản cần tạo mã QR>")
                    else:
                        threading.Thread(target=run_qr_generate_worker, args=(tg, cfg, chat_id, qr_txt), daemon=True).start()
                elif cmd_word == "/voice":
                    cur = cfg.get("TTS_VOICE", "vi-VN-HoaiMyNeural")
                    nxt_v, nxt_lbl = (
                        tools_mod.TTS_VOICES[1] if cur == tools_mod.TTS_VOICES[0][0] else tools_mod.TTS_VOICES[0]
                    )
                    cfg["TTS_VOICE"] = nxt_v
                    save_config_access(cfg)
                    tg.send_text(chat_id, f"🎙 Đã đổi giọng đọc /tts sang: {nxt_lbl}")
                elif cmd_word == "/tts":
                    tts_txt = arg_str or reply_text
                    if not tts_txt:
                        tg.send_text(chat_id, "⚠️ Cú pháp: /tts <văn bản cần đọc> (hoặc Reply lệnh /tts vào tin nhắn chữ)")
                    else:
                        threading.Thread(target=run_tts_worker, args=(tg, cfg, chat_id, tts_txt), daemon=True).start()
                elif cmd_word in ("/tomp3", "/nen", "/togif"):
                    med = extract_tg_media(msg, check_reply=True)
                    if not med:
                        tg.send_text(chat_id, f"⚠️ Hãy Reply lệnh {cmd_word} vào một video / voice / file âm thanh trong chat.")
                    elif med["file_size"] > 20 * 1024 * 1024:
                        tg.send_text(
                            chat_id,
                            f"⚠️ File này nặng {med['file_size'] / (1024*1024):.1f} MB (>20 MB giới hạn tải ngược của Telegram Bot API). "
                            "Với file nặng hãy dùng link web nhé!",
                        )
                    else:
                        t_map = {"/tomp3": "tg_tomp3", "/nen": "tg_compress", "/togif": "tg_togif"}
                        dm.enqueue(
                            chat_id, "tg://file", mode=t_map[cmd_word],
                            extra={"tg_file_id": med["file_id"], "tg_ext": med["ext"], "title": med["title"]},
                        )
                elif cmd_word in ("/bass", "/slowed", "/nightcore", "/8d", "/fx8d", "/nhacchuong"):
                    fx_map = {
                        "/bass": "fx_bass",
                        "/slowed": "fx_slowed",
                        "/nightcore": "fx_nightcore",
                        "/8d": "fx_8d",
                        "/fx8d": "fx_8d",
                        "/nhacchuong": "fx_ringtone",
                    }
                    fx_mode = fx_map[cmd_word]
                    start_s, end_s, url = parse_clip_args(text)
                    if not url and reply_text:
                        r_urls = extract_urls(reply_text)
                        url = r_urls[0] if r_urls else None
                    med = extract_tg_media(msg, check_reply=True) if not url else None

                    extra_fx: Dict[str, Any] = {}
                    if start_s is not None and end_s is not None and end_s > start_s:
                        extra_fx["start"] = start_s
                        extra_fx["end"] = end_s

                    if url:
                        dm.enqueue(chat_id, url, mode=fx_mode, extra=extra_fx)
                    elif med:
                        if med["file_size"] > 20 * 1024 * 1024:
                            tg.send_text(chat_id, "⚠️ File trong chat vượt quá giới hạn 20 MB của Telegram Bot API.")
                        else:
                            extra_fx.update({"tg_file_id": med["file_id"], "tg_ext": med["ext"], "title": med["title"]})
                            dm.enqueue(chat_id, "tg://file", mode=fx_mode, extra=extra_fx)
                    else:
                        tg.send_text(
                            chat_id,
                            f"⚠️ Cú pháp: {cmd_word} <link> (hoặc Reply {cmd_word} vào file nhạc/video/voice trong chat).",
                        )
                elif cmd_word in ("/aria", "/arialuu"):
                    urls = extract_urls(text) or extract_urls(reply_text)
                    magnet_m = re.search(r"magnet:\?xt=urn:[^\s]+", text + " " + reply_text, re.I)
                    targets = urls if urls else ([magnet_m.group(0)] if magnet_m else [])
                    if not targets:
                        tg.send_text(chat_id, f"⚠️ Cú pháp: {cmd_word} <link_file_trực_tiếp_hoặc_magnet>")
                    else:
                        a_mode = "aria_save" if cmd_word == "/arialuu" else "aria"
                        for t_url in targets[:3]:
                            dm.enqueue(chat_id, t_url, mode=a_mode)
                elif cmd_word == "/spotify":
                    urls = extract_urls(text) or extract_urls(reply_text)
                    if not urls:
                        tg.send_text(chat_id, "⚠️ Cú pháp: /spotify <link bài hát Spotify>")
                    else:
                        for u_sp in urls[:3]:
                            dm.enqueue(chat_id, u_sp, mode="spotify")
                elif cmd_word == "/thumb":
                    urls = extract_urls(text) or extract_urls(reply_text)
                    if not urls:
                        tg.send_text(chat_id, "⚠️ Cú pháp: /thumb <link video>")
                    else:
                        dm.enqueue(chat_id, urls[0], mode="thumb")
                elif cmd_word == "/tim":
                    if not arg_str:
                        tg.send_text(chat_id, "⚠️ Cú pháp: /tim <từ khóa>\nVí dụ: /tim sơn tùng lạc trôi")
                    else:
                        threading.Thread(
                            target=run_youtube_search,
                            args=(tg, cfg, chat_id, arg_str, pending, state_lock, next_key),
                            daemon=True,
                        ).start()
                elif cmd_word == "/nhac":
                    if not arg_str:
                        tg.send_text(chat_id, "⚠️ Cú pháp: /nhac <tên bài hát>\nVí dụ: /nhac nắng ấm xa dần")
                    else:
                        dm.enqueue(chat_id, f"ytsearch1:{arg_str}", mode="mp3")
                elif cmd_word == "/info":
                    urls = extract_urls(text) or extract_urls(reply_text)
                    if not urls:
                        tg.send_text(chat_id, "⚠️ Cú pháp: /info <link>")
                    else:
                        threading.Thread(
                            target=run_media_info,
                            args=(tg, cfg, chat_id, urls[0], pending, state_lock, next_key),
                            daemon=True,
                        ).start()
                elif cmd_word == "/cat":
                    start_s, end_s, url = parse_clip_args(text)
                    if not url and reply_text:
                        r_u = extract_urls(reply_text)
                        url = r_u[0] if r_u else None
                    if not url or start_s is None or end_s is None or end_s <= start_s:
                        tg.send_text(
                            chat_id,
                            "⚠️ Cú pháp: /cat <bắt_đầu> <kết_thúc> <link>\n"
                            "Ví dụ: /cat 0:15 0:45 https://youtu.be/...",
                        )
                    else:
                        dm.enqueue(chat_id, url, mode="clip", extra={"start": start_s, "end": end_s})
                elif cmd_word == "/gif":
                    start_s, end_s, url = parse_clip_args(text)
                    if not url and reply_text:
                        r_u = extract_urls(reply_text)
                        url = r_u[0] if r_u else None
                    if not url:
                        tg.send_text(
                            chat_id,
                            "⚠️ Cú pháp:\n• /gif <link> (12 giây đầu)\n• /gif 0:10 0:18 <link> (đoạn tùy chọn, tối đa 30s)",
                        )
                    elif start_s is not None and end_s is not None and end_s <= start_s:
                        tg.send_text(chat_id, "⚠️ Thời gian kết thúc phải lớn hơn thời gian bắt đầu.")
                    else:
                        extra = {"start": start_s, "end": end_s} if (start_s is not None and end_s is not None) else {}
                        dm.enqueue(chat_id, url, mode="gif", extra=extra)
                elif cmd_word == "/sub":
                    urls = extract_urls(text) or extract_urls(reply_text)
                    if not urls:
                        tg.send_text(chat_id, "⚠️ Cú pháp: /sub <link>")
                    else:
                        dm.enqueue(chat_id, urls[0], mode="sub")
                elif cmd_word in (
                    "/tai", "/v", "/720", "/v720", "/480", "/v480", "/small",
                    "/mp3", "/luu", "/save", "/anh", "/slide", "/pl", "/plmp3",
                ):
                    urls = extract_urls(text) or extract_urls(reply_text)
                    if not urls:
                        tg.send_text(chat_id, f"⚠️ Vui lòng kèm link sau lệnh {cmd_word}.")
                        continue
                    cmd_map = {
                        "/tai": "best",
                        "/v": "best",
                        "/720": "720",
                        "/v720": "720",
                        "/480": "480",
                        "/v480": "480",
                        "/small": "small",
                        "/mp3": "mp3",
                        "/luu": "save_best",
                        "/save": "save_best",
                        "/anh": "photo",
                        "/slide": "photo",
                        "/pl": "pl_vid",
                        "/plmp3": "pl_mp3",
                    }
                    mode = cmd_map[cmd_word]
                    for url in urls[:5]:
                        if mode == "mp3" and tools_mod.is_spotify_track_url(url):
                            dm.enqueue(chat_id, url, mode="spotify")
                        else:
                            dm.enqueue(chat_id, url, mode=mode)
                else:
                    # Tự bắt link nằm ở bất kỳ đâu trong tin nhắn (Share từ TikTok, YouTube, FB, Spotify...)
                    urls = extract_urls(text)
                    if not urls:
                        continue
                    for url in urls[:5]:
                        with state_lock:
                            k = next_key()
                            pending[k] = url
                            while len(pending) > 100:
                                pending.pop(next(iter(pending)))
                        short_url = url if len(url) <= 70 else url[:67] + "..."
                        header_lbl = "🟢 Link Spotify! Chọn chế độ tải:" if tools_mod.is_spotify_track_url(url) else "📥 Chọn định dạng tải:"
                        tg.send_text(
                            chat_id,
                            f"{header_lbl}\n{short_url}",
                            reply_markup=build_format_keyboard(k, url),
                        )

        except Exception as e:
            if not stop_flag.is_set():
                print("Lỗi polling:", e)
                time.sleep(5)


if __name__ == "__main__":
    main()
