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

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT_DIR, "bot_video_config.json")
HISTORY_PATH = os.path.join(ROOT_DIR, "bot_video_history.json")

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
}

URL_REGEX = re.compile(r"https?://[^\s<>\"'\)\]]+", re.IGNORECASE)
PLAYLIST_HINTS = ("list=", "/playlist", "/sets/", "/album/")
PHOTO_HINTS = ("/photo/", "/p/", "/status/", "instagram.com/p/", "x.com/", "twitter.com/")

BOT_COMMANDS: List[Dict[str, str]] = [
    {"command": "start", "description": "Hướng dẫn & danh sách lệnh"},
    {"command": "tai", "description": "Tải nhanh Video tốt nhất"},
    {"command": "720", "description": "Tải nhanh Video 720p"},
    {"command": "480", "description": "Tải nhanh Video 480p"},
    {"command": "mp3", "description": "Tải nhanh Audio MP3"},
    {"command": "luu", "description": "Lưu thẳng vào /sdcard/Download/BotVideo"},
    {"command": "anh", "description": "Tải ảnh / TikTok slideshow"},
    {"command": "tim", "description": "Tìm & chọn video YouTube theo từ khóa"},
    {"command": "nhac", "description": "Tìm & tải nhanh nhạc MP3 theo tên bài"},
    {"command": "cat", "description": "Cắt đoạn video (/cat 0:15 0:45 link)"},
    {"command": "gif", "description": "Đổi video / đoạn video sang GIF"},
    {"command": "info", "description": "Xem thông tin & dung lượng trước khi tải"},
    {"command": "sub", "description": "Tải phụ đề (.srt và .txt)"},
    {"command": "pl", "description": "Tải Playlist (Video)"},
    {"command": "plmp3", "description": "Tải Playlist (MP3)"},
    {"command": "files", "description": "Xem & quản lý file đã lưu trong máy"},
    {"command": "history", "description": "Xem 10 lượt tải gần nhất"},
    {"command": "lock", "description": "Khóa bot chỉ mình bạn dùng"},
    {"command": "unlock", "description": "Mở khóa bot cho mọi người"},
    {"command": "cancel", "description": "Hủy toàn bộ tác vụ đang tải"},
    {"command": "status", "description": "Xem trạng thái bot, pin, dung lượng"},
    {"command": "update", "description": "Cập nhật yt-dlp & gallery-dl"},
    {"command": "clean", "description": "Dọn sạch file tạm"},
    {"command": "myid", "description": "Lấy Chat ID của bạn"},
]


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
    """Lưu lại ALLOWED_IDS & ADMIN_IDS vào bot_video_config.json giữ nguyên các trường khác."""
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
    """Parse dòng tiến độ từ yt-dlp --progress-template."""
    if not line.startswith("PROG|"):
        return None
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

        # File > TG_LIMIT_MB -> Up host tạm (và nếu lỗi thì cứu vào /sdcard/Download)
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

            if line.startswith("[Merger]") or line.startswith("[ExtractAudio]"):
                self.tg.edit_text(
                    job.chat_id, job.msg_id,
                    f"{header}\n⚙️ Đang xử lý / ghép file bằng ffmpeg...",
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
        is_audio, fmt_args = build_ytdlp_format(job.mode)
        save_only = job.mode in ("save_best", "save_mp3")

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
                *fmt_args,
                "-o", out_tpl,
                job.url,
            ]

            self.tg.edit_text(
                job.chat_id, job.msg_id,
                f"⏳ Đang tải • {label}...",
                reply_markup=self._cancel_markup(job.job_id),
            )
            rc, filepaths, logs = self._run_ytdlp_with_progress(job, cmd, f"⏳ {label}")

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


# ============================ LỆNH QUẢN TRỊ & MENU ============================

def build_format_keyboard(key: str, url: str) -> dict:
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
    if not urls:
        return None, None, None
    url = urls[0]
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

        # Ước lượng dung lượng theo chiều cao & audio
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
    msg_id = tg.send_text(chat_id, "🔄 Đang cập nhật yt-dlp (và gallery-dl nếu có)...")
    old_ver = get_tool_version(["yt-dlp", "--version"]) or "chưa có"
    results = []
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
            capture_output=True, text=True, timeout=240,
        )
        new_ver = get_tool_version(["yt-dlp", "--version"]) or "lỗi"
        if r.returncode == 0:
            results.append(f"✅ yt-dlp: {old_ver} → {new_ver}")
        else:
            results.append(f"❌ yt-dlp cập nhật lỗi:\n{(r.stderr or r.stdout)[-200:]}")
    except Exception as e:
        results.append(f"❌ yt-dlp lỗi: {e}")

    if shutil.which("gallery-dl"):
        try:
            old_g = get_tool_version(["gallery-dl", "--version"]) or "?"
            r2 = subprocess.run(
                [sys.executable, "-m", "pip", "install", "-U", "gallery-dl"],
                capture_output=True, text=True, timeout=180,
            )
            new_g = get_tool_version(["gallery-dl", "--version"]) or "?"
            if r2.returncode == 0:
                results.append(f"✅ gallery-dl: {old_g} → {new_g}")
            else:
                results.append("⚠️ gallery-dl cập nhật thất bại")
        except Exception:
            results.append("⚠️ gallery-dl cập nhật lỗi")

    tg.edit_text(chat_id, msg_id, "\n".join(results))


def build_status_text(cfg: Dict[str, Any], dm: DownloadManager, started_at: float) -> str:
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
    gdl_v = get_tool_version(["gallery-dl", "--version"]) or "Chưa cài"
    cookies_ok = "✅ Đang bật" if (os.path.exists(cfg["COOKIES_ABS"]) and os.path.getsize(cfg["COOKIES_ABS"]) > 0) else "Không có"

    return (
        "📊 TRẠNG THÁI BOT VIDEO (TERMUX v3)\n"
        f"⏱ Uptime: {h}h {m}m {s}s\n"
        f"⬇️ Đang tải: {running}/{cfg['MAX_CONCURRENT']} • Hàng đợi: {queued}\n"
        f"🔋 Pin: {get_battery_text()}\n"
        f"💾 Bộ nhớ: {disk_str}\n"
        f"📂 Thư mục lưu máy: {cfg['SAVE_DIR']}\n"
        f"🛠 yt-dlp: {ytdlp_v}\n"
        f"🎞 ffmpeg: {ffmpeg_v} • gallery-dl: {gdl_v}\n"
        f"🍪 cookies.txt: {cookies_ok}\n"
        f"🔒 Whitelist: {len(cfg['ALLOWED_IDS']) if cfg['ALLOWED_IDS'] else 'Mở (dùng /lock để khóa)'}"
    )


HELP_TEXT = (
    "🎬 BOT TẢI VIDEO / AUDIO TERMUX v3\n\n"
    "📌 Tải nhanh:\n"
    "• Dán link (hoặc Share trực tiếp từ TikTok/YouTube/FB/IG/X) → hiện menu chọn định dạng\n"
    "• /tai <link> → Video tốt nhất\n"
    "• /720 <link> | /480 <link> | /small <link> → chọn chất lượng / <50MB\n"
    "• /mp3 <link> → Audio MP3\n"
    "• /luu <link> → lưu thẳng vào /sdcard/Download/BotVideo\n"
    "• /anh <link> → tải ảnh / TikTok slideshow\n"
    "• /pl <link> | /plmp3 <link> → tải Playlist\n\n"
    "✨ Tiện ích mới:\n"
    "• /tim <từ khóa> → tìm Top 5 video YouTube & chọn tải\n"
    "• /nhac <tên bài> → tìm & tải thẳng nhạc MP3\n"
    "• /cat <bắt_đầu> <kết_thúc> <link> → cắt đoạn video (vd: /cat 0:15 0:45 link)\n"
    "• /gif [bắt_đầu kết_thúc] <link> → tạo GIF lặp (mặc định 12s đầu)\n"
    "• /info <link> → xem thông tin & dung lượng trước khi tải\n"
    "• /sub <link> → tải phụ đề (.srt và bản .txt sạch)\n"
    "• /files → xem, gửi lại hoặc xóa file đã lưu trong máy\n"
    "• /history → xem 10 lượt tải gần nhất & tải lại nhanh\n\n"
    "🛠 Quản trị & Bảo mật:\n"
    "• /lock | /unlock → khóa/mở bot chỉ mình bạn dùng\n"
    "• /cancel → hủy toàn bộ tác vụ đang tải\n"
    "• /status → trạng thái bot, pin, bộ nhớ, ffmpeg\n"
    "• /update → cập nhật yt-dlp & gallery-dl\n"
    "• /clean → dọn sạch file tạm\n"
    "• /myid → lấy Chat ID của bạn\n"
    "• Gửi file cookies.txt vào chat → tự cập nhật cookies"
)


# ============================ VÒNG LẶP CHÍNH ============================

def main() -> None:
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
    started_at = time.time()

    pending: Dict[str, str] = {}
    file_map: Dict[str, str] = {}
    state_lock = threading.Lock()
    seq_box = [0]
    stop_flag = threading.Event()

    def next_key() -> str:
        seq_box[0] += 1
        return f"{int(time.time()) % 100000}_{seq_box[0]}"

    # Đăng ký Menu lệnh `/` trên Telegram
    if tg.set_my_commands(BOT_COMMANDS):
        print(f"[Menu] Đã đăng ký {len(BOT_COMMANDS)} lệnh vào menu '/' của Telegram.")
    else:
        print("[Cảnh báo] Chưa đăng ký được menu lệnh '/' (sẽ vẫn hoạt động bình thường).")

    def _handle_signal(signum, _frame):
        print(f"\n[Thoát] Nhận tín hiệu {signum}, đang dừng bot...")
        stop_flag.set()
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
        f"[{datetime.now().strftime('%H:%M:%S')}] Bot tải video v3 đã sẵn sàng! "
        f"(MAX_CONCURRENT={cfg['MAX_CONCURRENT']}, yt-dlp={get_tool_version(['yt-dlp', '--version'])})"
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
                        tg.answer_callback(cb_id)
                        tg.delete_message(chat_id, msg_id)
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

                if not text:
                    continue

                parts = text.split(maxsplit=1)
                cmd_word = parts[0].lower().split("@")[0]
                arg_str = parts[1].strip() if len(parts) > 1 else ""

                if cmd_word in ("/start", "/help"):
                    tg.send_text(chat_id, HELP_TEXT)
                elif cmd_word == "/status":
                    tg.send_text(chat_id, build_status_text(cfg, dm, started_at))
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
                elif cmd_word == "/files":
                    txt, kb = build_saved_files_view(cfg, file_map, state_lock, next_key)
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd_word == "/history":
                    txt, kb = build_history_view(chat_id, history, pending, state_lock, next_key)
                    tg.send_text(chat_id, txt, reply_markup=kb)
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
                    urls = extract_urls(text)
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
                    urls = extract_urls(text)
                    if not urls:
                        tg.send_text(chat_id, "⚠️ Cú pháp: /sub <link>")
                    else:
                        dm.enqueue(chat_id, urls[0], mode="sub")
                elif cmd_word in ("/tai", "/v", "/720", "/480", "/small", "/mp3", "/luu", "/save", "/anh", "/slide", "/pl", "/plmp3"):
                    urls = extract_urls(text)
                    if not urls:
                        tg.send_text(chat_id, f"⚠️ Vui lòng kèm link sau lệnh {cmd_word}.")
                        continue
                    cmd_map = {
                        "/tai": "best",
                        "/v": "best",
                        "/720": "720",
                        "/480": "480",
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
                        dm.enqueue(chat_id, url, mode=mode)
                else:
                    # Tự bắt link nằm ở bất kỳ đâu trong tin nhắn (Share từ TikTok, YouTube, FB...)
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
                        tg.send_text(
                            chat_id,
                            f"📥 Chọn định dạng tải:\n{short_url}",
                            reply_markup=build_format_keyboard(k, url),
                        )

        except Exception as e:
            if not stop_flag.is_set():
                print("Lỗi polling:", e)
                time.sleep(5)


if __name__ == "__main__":
    main()
