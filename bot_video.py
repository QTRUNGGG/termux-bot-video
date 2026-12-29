#!/usr/bin/env python3
"""
bot_video.py — Siêu Bot Media & VPS Linux Studio v5.
Tích hợp đầy đủ:
  - Giao diện HTML Mini-App Dashboard 5 tab + Thẻ Preview giàu thông tin 2 tab + Bàn phím 8 nút
  - Web Control Center (Dark Glassmorphism, streaming upload 64 KB) + Cloudflare Quick Tunnel
  - Kho Lưu Trữ Telegram Không Giới Hạn (/vault — cắt 19MB / lưu thẳng file chat tới 2GB)
  - Gửi file không giới hạn qua curl -K - streaming + Local Bot API (TELEGRAM_API_BASE) + Auto-Fallback
  - Studio Media/Tài liệu (Sticker WebP/WebM, PDF nén/tách/gộp, DOCX->Podcast MP3, Speed/Rotate/Mute, FX)
  - Jukebox & Lyrics (/jukebox, /lyrics, /mixtape crossfade) + Tải hàng loạt từ file .txt
  - Trợ lý cá nhân SQLite (Chi tiêu tự nhiên '35k cafe', Ghi chú, Nhắc việc, Thời tiết, Tài chính, Bản tin 07:00)
  - Quản lý Bot song song (custom systemd service & Python đa thư mục), Speedtest, Safe Shell & Macro, Canh web & RSS/YT
  - Siêu AI tùy chọn (Gemini / Groq + Whisper + Vision + AI Agent điều phối chuỗi lệnh)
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

_PY_BIN_DIR = os.path.dirname(os.path.abspath(sys.executable))
_DENO_BIN_DIR = os.path.expanduser("~/.deno/bin")
if os.path.isdir(_DENO_BIN_DIR) and _DENO_BIN_DIR not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = _DENO_BIN_DIR + os.pathsep + os.environ.get("PATH", "")
if _PY_BIN_DIR and _PY_BIN_DIR not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = _PY_BIN_DIR + os.pathsep + os.environ.get("PATH", "")

import requests

import ai_mod
import db_mod
import life_mod
import remote_mod
import studio_mod
import tools_mod
import ui_mod
import web_mod

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT_DIR, "bot_video_config.json")
HISTORY_PATH = os.path.join(ROOT_DIR, "bot_video_history.json")
SCHEDULE_PATH = os.path.join(ROOT_DIR, "bot_video_schedule.json")
DB_PATH = os.path.join(ROOT_DIR, "bot_data.db")
PID_PATH = os.path.join(ROOT_DIR, "bot_video.pid")
LOG_PATH = os.path.join(ROOT_DIR, "bot_video.log")

BOT_COMMANDS = ui_mod.BOT_COMMANDS
build_main_reply_keyboard = ui_mod.build_main_reply_keyboard
build_remove_reply_keyboard = ui_mod.build_remove_reply_keyboard

DEFAULT_CONFIG: Dict[str, Any] = {
    "TELE_TOKEN": "",
    "ALLOWED_IDS": [],
    "ADMIN_IDS": [],
    "MAX_CONCURRENT": 1,
    "MAX_PLAYLIST_ITEMS": 10,
    "MAX_PHOTOS": 20,
    "SAVE_DIR": "downloads",
    "TMP_DIR": "tmp_bot_video",
    "COOKIES_FILE": "cookies.txt",
    "TG_LIMIT_MB": 0,
    "TELEGRAM_API_BASE": "https://api.telegram.org",
    "VAULT_CHUNK_MB": 19.0,
    "DOWNLOAD_TIMEOUT_SEC": 900,
    "PROGRESS_EDIT_INTERVAL_SEC": 2.5,
    "USE_ARIA2": True,
    "SPONSORBLOCK": False,
    "TTS_VOICE": "vi-VN-HoaiMyNeural",
    "RCLONE_REMOTE": "",
    "LINK_PREVIEW": True,
    "GEMINI_API_KEY": "",
    "GROQ_API_KEY": "",
    "AI_CHAT_MODE": False,
    "CITY": "Hà Nội",
    "MORNING_BRIEFING": False,
    "WEB_PORT": 8765,
}

PERSISTED_KEYS = (
    "USE_ARIA2", "SPONSORBLOCK", "TTS_VOICE", "RCLONE_REMOTE",
    "LINK_PREVIEW", "GEMINI_API_KEY", "GROQ_API_KEY", "AI_CHAT_MODE",
    "CITY", "MORNING_BRIEFING", "WEB_PORT",
)

URL_REGEX = re.compile(r"https?://[^\s<>\"'\)\]]+", re.IGNORECASE)
PLAYLIST_HINTS = ("list=", "/playlist", "/sets/", "/album/")
PHOTO_HINTS = ("/photo/", "/p/", "/status/", "instagram.com/p/", "x.com/", "twitter.com/")


# ============================ PID LOCK & LOG ============================

def acquire_single_instance_lock(pid_path: str = PID_PATH) -> None:
    my_pid = os.getpid()
    if os.path.exists(pid_path):
        try:
            old_pid = int(open(pid_path, "r", encoding="utf-8").read().strip())
            if old_pid > 0 and old_pid != my_pid and os.path.exists(f"/proc/{old_pid}/cmdline"):
                cmdline = open(f"/proc/{old_pid}/cmdline", "rb").read().decode("utf-8", "ignore")
                if "bot_video.py" in cmdline:
                    os.kill(old_pid, signal.SIGTERM)
                    time.sleep(1.2)
        except Exception:
            pass
    try:
        with open(pid_path, "w", encoding="utf-8") as f:
            f.write(f"{my_pid}\n")
    except OSError:
        pass


def trim_log_if_large(log_path: str = LOG_PATH, max_bytes: int = 2 * 1024 * 1024,
                      keep_bytes: int = 200 * 1024) -> bool:
    try:
        if os.path.exists(log_path):
            sz = os.path.getsize(log_path)
            if sz > max_bytes:
                tail_n = min(sz, max(256, keep_bytes))
                with open(log_path, "rb") as f:
                    f.seek(-tail_n, os.SEEK_END)
                    tail = f.read()
                with open(log_path, "wb") as f:
                    f.write(b"--- [Log tu dong cat gon] ---\n" + tail)
                return True
    except OSError:
        pass
    return False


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

    # Loại bỏ các khóa phần cứng Termux cũ nếu còn trong file config
    for legacy_k in ("BATTERY_ALERT", "OTP_FORWARD", "SENTRY_MODE"):
        cfg.pop(legacy_k, None)

    env_token = os.environ.get("BOT_VIDEO_TOKEN", "").strip()
    if env_token:
        cfg["TELE_TOKEN"] = env_token

    env_limit = os.environ.get("TG_LIMIT_MB")
    if env_limit is not None and env_limit.strip() != "":
        try:
            cfg["TG_LIMIT_MB"] = float(env_limit.strip())
        except ValueError:
            pass

    env_api_base = os.environ.get("TELEGRAM_API_BASE", "").strip()
    if env_api_base:
        cfg["TELEGRAM_API_BASE"] = env_api_base

    cfg["TELE_TOKEN"] = str(cfg.get("TELE_TOKEN") or "").strip()
    cfg["ALLOWED_IDS"] = {int(x) for x in (cfg.get("ALLOWED_IDS") or []) if str(x).lstrip("-").isdigit()}
    cfg["ADMIN_IDS"] = {int(x) for x in (cfg.get("ADMIN_IDS") or []) if str(x).lstrip("-").isdigit()}
    cfg["MAX_CONCURRENT"] = max(1, min(4, int(cfg.get("MAX_CONCURRENT") or 1)))
    cfg["MAX_PLAYLIST_ITEMS"] = max(1, min(50, int(cfg.get("MAX_PLAYLIST_ITEMS") or 10)))
    cfg["MAX_PHOTOS"] = max(1, min(50, int(cfg.get("MAX_PHOTOS") or 20)))

    raw_limit = cfg.get("TG_LIMIT_MB")
    if raw_limit is None or str(raw_limit).strip() == "":
        cfg["TG_LIMIT_MB"] = 0.0
    else:
        try:
            cfg["TG_LIMIT_MB"] = max(0.0, float(raw_limit))
        except (ValueError, TypeError):
            cfg["TG_LIMIT_MB"] = 0.0

    api_base = str(cfg.get("TELEGRAM_API_BASE") or "https://api.telegram.org").strip().rstrip("/")
    cfg["TELEGRAM_API_BASE"] = api_base or "https://api.telegram.org"

    try:
        cfg["VAULT_CHUNK_MB"] = max(1.0, float(cfg.get("VAULT_CHUNK_MB") or 19.0))
    except (ValueError, TypeError):
        cfg["VAULT_CHUNK_MB"] = 19.0

    cfg["DOWNLOAD_TIMEOUT_SEC"] = max(60, int(cfg.get("DOWNLOAD_TIMEOUT_SEC") or 900))
    cfg["PROGRESS_EDIT_INTERVAL_SEC"] = max(1.0, float(cfg.get("PROGRESS_EDIT_INTERVAL_SEC") or 2.5))
    cfg["WEB_PORT"] = int(cfg.get("WEB_PORT") or 8765)
    cfg["CITY"] = str(cfg.get("CITY") or "Hà Nội").strip() or "Hà Nội"
    cfg["TTS_VOICE"] = str(cfg.get("TTS_VOICE") or "vi-VN-HoaiMyNeural").strip()
    cfg["RCLONE_REMOTE"] = str(cfg.get("RCLONE_REMOTE") or "").strip()
    cfg["GEMINI_API_KEY"] = str(cfg.get("GEMINI_API_KEY") or "").strip()
    cfg["GROQ_API_KEY"] = str(cfg.get("GROQ_API_KEY") or "").strip()
    for bk in ("USE_ARIA2", "SPONSORBLOCK", "LINK_PREVIEW", "AI_CHAT_MODE", "MORNING_BRIEFING"):
        cfg[bk] = bool(cfg.get(bk, DEFAULT_CONFIG[bk]))

    raw_save = str(cfg.get("SAVE_DIR") or "downloads").strip() or "downloads"
    cfg["SAVE_DIR"] = raw_save if os.path.isabs(raw_save) else os.path.join(ROOT_DIR, raw_save)
    tmp_dir = str(cfg.get("TMP_DIR") or "tmp_bot_video")
    cfg["TMP_DIR_ABS"] = tmp_dir if os.path.isabs(tmp_dir) else os.path.join(ROOT_DIR, tmp_dir)
    cookies_file = str(cfg.get("COOKIES_FILE") or "cookies.txt")
    cfg["COOKIES_ABS"] = cookies_file if os.path.isabs(cookies_file) else os.path.join(ROOT_DIR, cookies_file)
    cfg["_CONFIG_PATH"] = config_path
    return cfg


def save_config_access(cfg: Dict[str, Any]) -> None:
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
    for legacy_k in ("BATTERY_ALERT", "OTP_FORWARD", "SENTRY_MODE"):
        raw.pop(legacy_k, None)
    if not raw.get("TELE_TOKEN") and cfg.get("TELE_TOKEN"):
        raw["TELE_TOKEN"] = cfg["TELE_TOKEN"]
    raw["ALLOWED_IDS"] = sorted(cfg["ALLOWED_IDS"])
    raw["ADMIN_IDS"] = sorted(cfg["ADMIN_IDS"])
    for key in PERSISTED_KEYS:
        if key in cfg:
            raw[key] = cfg[key]
    _safe_write_json(config_path, raw, mode=0o600)


class HistoryStore:
    """Wrapper lịch sử: dùng SQLite BotDB nếu có, fallback JSON để tương thích test cũ."""

    def __init__(self, path: str = HISTORY_PATH, max_items: int = 30, db: Optional[db_mod.BotDB] = None):
        self.path = path
        self.max_items = max_items
        self.db = db
        self._lock = threading.Lock()
        self._items: List[Dict[str, Any]] = []
        if self.db is None and os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    self._items = data[-self.max_items:]
            except Exception:
                self._items = []

    def add(self, chat_id: int, mode: str, url: str, title: str = "", size_mb: float = 0.0) -> None:
        if self.db is not None:
            self.db.add_history(chat_id, mode, url, title=title, size_mb=size_mb)
            return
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
            self._items = self._items[-self.max_items:]
            try:
                _safe_write_json(self.path, self._items, mode=0o600)
            except Exception:
                pass

    def recent(self, chat_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        if self.db is not None:
            return self.db.recent_history(chat_id, limit=limit)
        with self._lock:
            mine = [x for x in self._items if x.get("chat_id") == int(chat_id)]
        return list(reversed(mine[-limit:]))


# ============================ TIỆN ÍCH CƠ BẢN ============================

def parse_timecode(token: str) -> Optional[int]:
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
        return nums[0] * 60 + nums[1] if nums[1] < 60 else None
    return nums[0] * 3600 + nums[1] * 60 + nums[2] if (nums[1] < 60 and nums[2] < 60) else None


def format_timecode_hhmmss(seconds: int) -> str:
    h, rem = divmod(max(0, int(seconds)), 3600)
    m, sec = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}"


def srt_to_plain_text(srt_content: str) -> str:
    out, last = [], ""
    for raw in (srt_content or "").splitlines():
        line = raw.strip()
        if not line or line.isdigit() or "-->" in line:
            continue
        if line.upper().startswith("WEBVTT") or line.startswith(("Kind:", "Language:", "NOTE")):
            continue
        clean = re.sub(r"<[^>]+>", "", line).strip()
        if clean and clean != last:
            out.append(clean)
            last = clean
    return "\n".join(out)


def extract_urls(text: str) -> List[str]:
    if not text:
        return []
    out, seen = [], set()
    for raw in URL_REGEX.findall(text):
        u = raw.rstrip(".,!?;:\"'`”’>)}]")
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def is_playlist_url(url: str) -> bool:
    low = (url or "").lower()
    return any(h in low for h in PLAYLIST_HINTS)


def is_photo_hint_url(url: str) -> bool:
    low = (url or "").lower()
    return any(h in low for h in PHOTO_HINTS)


def sanitize_filename(name: str, max_len: int = 80) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name or "media").strip(" .") or "media"
    return name[:max_len].rstrip(" .") if len(name) > max_len else name


def format_duration(seconds: Optional[float]) -> str:
    return ui_mod.fmt_duration(seconds)


def build_progress_bar(percent: float, width: int = 12) -> str:
    return ui_mod.bar(percent, width=width)


def parse_progress_line(line: str) -> Optional[Tuple[float, str, str, str]]:
    if not line.startswith("PROG|"):
        return tools_mod.parse_aria2_progress(line)
    parts = line.split("|")
    if len(parts) < 5:
        return None
    try:
        pct = float(parts[1].strip().replace("%", ""))
    except ValueError:
        pct = 0.0
    speed, eta, total = parts[2].strip(), parts[3].strip(), parts[4].strip()
    speed = "" if speed in ("NA", "Unknown", "None") else speed
    eta = "" if eta in ("NA", "Unknown", "None") else eta
    total = "" if total in ("NA", "Unknown", "None") else total
    return pct, speed, eta, total


def get_tool_version(cmd: List[str]) -> Optional[str]:
    if not shutil.which(cmd[0]):
        return None
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            return None
        lines = (r.stdout or r.stderr or "").strip().splitlines()
        return lines[0][:80] if lines else "installed"
    except Exception:
        return None


def get_ffmpeg_dir() -> Optional[str]:
    ff = shutil.which("ffmpeg")
    if not ff:
        return None
    if get_tool_version(["ffmpeg", "-version"]) is None or get_tool_version(["ffprobe", "-version"]) is None:
        return None
    return os.path.dirname(ff)


def has_working_ffmpeg() -> bool:
    return get_ffmpeg_dir() is not None


def get_ffmpeg_diag() -> str:
    if not shutil.which("ffmpeg"):
        return "❌ Chưa cài"
    try:
        r = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "").strip().splitlines()
            return f"❌ Lỗi ({err[0][:50] if err else r.returncode})"
    except Exception as e:
        return f"❌ Lỗi ({e})"
    return "✅ Hoạt động" if get_tool_version(["ffprobe", "-version"]) else "❌ Thiếu ffprobe"


def _ram_pct_and_text() -> Tuple[float, str]:
    try:
        mem: Dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                ps = line.split()
                if len(ps) >= 2:
                    mem[ps[0].rstrip(":")] = int(ps[1])
        tot = mem.get("MemTotal", 0)
        avail = mem.get("MemAvailable", mem.get("MemFree", 0))
        if tot > 0:
            used = max(0, tot - avail)
            pct = used * 100.0 / tot
            return pct, tools_mod._fmt_mem_pair(used, tot)
    except Exception:
        pass
    return 0.0, "N/A"


def _disk_pct_and_text() -> Tuple[float, str]:
    try:
        du = shutil.disk_usage("/")
        used = du.total - du.free
        pct = used * 100.0 / du.total if du.total else 0.0
        return pct, f"{du.free / (1024**3):.1f}/{du.total / (1024**3):.1f} GB trống"
    except OSError:
        return 0.0, "N/A"


def probe_media_info(file_path: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {}
    if not shutil.which("ffprobe") or not os.path.exists(file_path):
        return info
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", file_path],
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
                w, h = st.get("width"), st.get("height")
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
                    info["width"], info["height"] = int(w), int(h)
                break
    except Exception:
        pass
    return info


def prepare_thumbnail(job_dir: str, file_path: str) -> Optional[str]:
    base = os.path.splitext(file_path)[0]
    cands = [base + ext for ext in (".jpg", ".jpeg", ".png", ".webp") if os.path.exists(base + ext)]
    if not cands:
        for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
            cands.extend(glob.glob(os.path.join(job_dir, ext)))
    if not cands:
        return None
    src = cands[0]
    out_jpg = os.path.join(job_dir, "_tg_thumb.jpg")
    if shutil.which("ffmpeg"):
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", src, "-vf", "scale='min(320,iw)':'min(320,ih)':force_original_aspect_ratio=decrease", "-q:v", "5", out_jpg],
                capture_output=True, timeout=20,
            )
            if os.path.exists(out_jpg) and os.path.getsize(out_jpg) < 200 * 1024:
                return out_jpg
        except Exception:
            pass
    return src if src.lower().endswith((".jpg", ".jpeg")) and os.path.getsize(src) < 200 * 1024 else None


def read_ytdlp_metadata(job_dir: str, file_path: str) -> Dict[str, Any]:
    info_path = os.path.splitext(file_path)[0] + ".info.json"
    if not os.path.exists(info_path):
        js = glob.glob(os.path.join(job_dir, "*.info.json"))
        info_path = js[0] if js else ""
    if not info_path or not os.path.exists(info_path):
        return {}
    try:
        return json.load(open(info_path, "r", encoding="utf-8"))
    except Exception:
        return {}


def cleanup_stale_tmp(tmp_dir: str, skip_prefixes: Tuple[str, ...] = ()) -> Tuple[int, float]:
    os.makedirs(tmp_dir, exist_ok=True)
    removed, freed = 0, 0
    for entry in os.scandir(tmp_dir):
        if skip_prefixes and entry.name.startswith(skip_prefixes):
            continue
        try:
            if entry.is_dir(follow_symlinks=False):
                for root, _, files in os.walk(entry.path):
                    for fn in files:
                        try:
                            freed += os.path.getsize(os.path.join(root, fn))
                        except OSError:
                            pass
                shutil.rmtree(entry.path, ignore_errors=True)
            else:
                freed += entry.stat().st_size
                os.remove(entry.path)
            removed += 1
        except OSError:
            pass
    return removed, freed / (1024 * 1024)


def upload_temp_host(file_path: str) -> Tuple[Optional[str], Optional[str]]:
    hosts = [
        (["curl", "-sS", "-m", "600", "-F", "reqtype=fileupload", "-F", "time=72h", "-F", f"fileToUpload=@{file_path}", "https://litterbox.catbox.moe/resources/internals/api.php"], "raw", "Litterbox (72 giờ)"),
        (["curl", "-sS", "-m", "600", "-F", f"file=@{file_path}", "https://upload.gofile.io/uploadfile"], "gofile", "Gofile"),
        (["curl", "-sS", "-m", "600", "-F", f"file=@{file_path}", "https://tmpfiles.org/api/v1/upload"], "tmpfiles", "tmpfiles.org (60 phút)"),
    ]
    for cmd, kind, label in hosts:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=620)
            out = (r.stdout or "").strip()
            if kind == "raw" and out.startswith(("http://", "https://")):
                return out, label
            if kind == "gofile":
                link = ((json.loads(out or "{}")).get("data") or {}).get("downloadPage")
                if link:
                    return link, label
            if kind == "tmpfiles":
                link = ((json.loads(out or "{}")).get("data") or {}).get("url")
                if link:
                    return link, label
        except Exception:
            pass
    return None, None


# ============================ TELEGRAM HTML CLIENT ============================

def _curl_escape_cfg(val: str) -> str:
    return (
        str(val)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def _curl_escape_form_quoted(val: str) -> str:
    return str(val).replace("\\", "\\\\").replace('"', '\\"')


class TelegramClient:
    """Telegram Bot API Client hỗ trợ HTML, streaming upload (curl -K -) và Local Bot API Server."""

    def __init__(self, token: str, api_base: str = "https://api.telegram.org"):
        self.token = token
        base_url = (api_base or "https://api.telegram.org").strip().rstrip("/")
        if not base_url:
            base_url = "https://api.telegram.org"
        self.api_base = base_url
        self.base = f"{base_url}/bot{token}"
        self.file_base = f"{base_url}/file/bot{token}"

    @staticmethod
    def is_too_large_error(err: str) -> bool:
        low = (err or "").lower()
        if any(k in low for k in (
            "request entity too large",
            "entity too large",
            "too large",
            "too big",
            "file is too big",
            "http 413",
            "code 413",
        )):
            return True
        return bool(re.search(r'"error_code"\s*:\s*413\b|\bhttp[/\s:]*413\b|\bstatus[:\s]*413\b', low))

    def _post(self, method: str, json_data: Optional[dict] = None, data: Optional[dict] = None,
              files: Optional[dict] = None, timeout: int = 20) -> Optional[dict]:
        try:
            r = requests.post(f"{self.base}/{method}", json=json_data, data=data, files=files, timeout=timeout)
            return r.json()
        except Exception as e:
            print(f"[TG {method}] Lỗi: {e}")
            return None

    def _is_parse_error(self, res: Optional[dict]) -> bool:
        if not res or res.get("ok"):
            return False
        desc = str(res.get("description") or "").lower()
        return "parse" in desc or "entit" in desc or "tag" in desc

    def send_text(self, chat_id: int, text: str, reply_markup: Optional[dict] = None,
                  disable_preview: bool = True, parse_mode: Optional[str] = "HTML") -> Optional[int]:
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4096],
            "disable_web_page_preview": disable_preview,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup
        res = self._post("sendMessage", json_data=payload, timeout=15)
        if parse_mode and self._is_parse_error(res):
            payload.pop("parse_mode", None)
            payload["text"] = ui_mod.strip_html_tags(text)[:4096]
            res = self._post("sendMessage", json_data=payload, timeout=15)
        if res and res.get("ok"):
            return (res.get("result") or {}).get("message_id")
        return None

    def edit_text(self, chat_id: int, msg_id: Optional[int], text: str,
                  reply_markup: Optional[dict] = None, parse_mode: Optional[str] = "HTML") -> bool:
        if not msg_id:
            return False
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": msg_id,
            "text": text[:4096],
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        res = self._post("editMessageText", json_data=payload, timeout=15)
        if parse_mode and self._is_parse_error(res):
            payload.pop("parse_mode", None)
            payload["text"] = ui_mod.strip_html_tags(text)[:4096]
            res = self._post("editMessageText", json_data=payload, timeout=15)
        return bool(res and res.get("ok"))

    def edit_caption(self, chat_id: int, msg_id: Optional[int], caption: str,
                     reply_markup: Optional[dict] = None, parse_mode: Optional[str] = "HTML") -> bool:
        if not msg_id:
            return False
        payload: Dict[str, Any] = {"chat_id": chat_id, "message_id": msg_id, "caption": caption[:1024]}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        res = self._post("editMessageCaption", json_data=payload, timeout=15)
        if parse_mode and self._is_parse_error(res):
            payload.pop("parse_mode", None)
            payload["caption"] = ui_mod.strip_html_tags(caption)[:1024]
            res = self._post("editMessageCaption", json_data=payload, timeout=15)
        return bool(res and res.get("ok"))

    def edit_auto(self, chat_id: int, msg_id: Optional[int], text: str,
                  is_photo: bool = False, reply_markup: Optional[dict] = None) -> bool:
        if is_photo:
            return self.edit_caption(chat_id, msg_id, text, reply_markup=reply_markup)
        return self.edit_text(chat_id, msg_id, text, reply_markup=reply_markup)

    def delete_message(self, chat_id: int, msg_id: Optional[int]) -> None:
        if msg_id:
            self._post("deleteMessage", json_data={"chat_id": chat_id, "message_id": msg_id}, timeout=10)

    def answer_callback(self, cb_id: str, text: str = "") -> None:
        payload: Dict[str, Any] = {"callback_query_id": cb_id}
        if text:
            payload["text"] = text[:200]
        self._post("answerCallbackQuery", json_data=payload, timeout=10)

    def send_action(self, chat_id: int, action: str) -> None:
        self._post("sendChatAction", json_data={"chat_id": chat_id, "action": action}, timeout=8)

    def send_photo(self, chat_id: int, photo_or_url: str, caption: str = "",
                   reply_markup: Optional[dict] = None, parse_mode: Optional[str] = "HTML") -> Optional[int]:
        data: Dict[str, Any] = {"chat_id": chat_id}
        if caption:
            data["caption"] = caption[:1024]
        if parse_mode and caption:
            data["parse_mode"] = parse_mode
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)

        if photo_or_url.startswith(("http://", "https://")):
            data["photo"] = photo_or_url
            res = self._post("sendPhoto", data=data, timeout=25)
            if parse_mode and self._is_parse_error(res):
                data.pop("parse_mode", None)
                data["caption"] = ui_mod.strip_html_tags(caption)[:1024]
                res = self._post("sendPhoto", data=data, timeout=25)
            return (res.get("result") or {}).get("message_id") if (res and res.get("ok")) else None

        try:
            with open(photo_or_url, "rb") as f:
                r = requests.post(f"{self.base}/sendPhoto", data=data, files={"photo": f}, timeout=90)
            res = r.json()
            if parse_mode and self._is_parse_error(res):
                data.pop("parse_mode", None)
                data["caption"] = ui_mod.strip_html_tags(caption)[:1024]
                with open(photo_or_url, "rb") as f:
                    res = requests.post(f"{self.base}/sendPhoto", data=data, files={"photo": f}, timeout=90).json()
            return (res.get("result") or {}).get("message_id") if res.get("ok") else None
        except Exception as e:
            print(f"[TG sendPhoto] Lỗi: {e}")
            return None

    def send_sticker(self, chat_id: int, sticker_path: str) -> Tuple[bool, str]:
        try:
            with open(sticker_path, "rb") as f:
                r = requests.post(f"{self.base}/sendSticker", data={"chat_id": chat_id}, files={"sticker": f}, timeout=90)
            return (True, "") if r.ok else (False, r.text[:200])
        except Exception as e:
            return False, str(e)

    def send_location(self, chat_id: int, lat: float, lon: float) -> Optional[int]:
        res = self._post("sendLocation", json_data={"chat_id": chat_id, "latitude": lat, "longitude": lon}, timeout=15)
        return (res.get("result") or {}).get("message_id") if (res and res.get("ok")) else None

    def _extract_file_id(self, res_obj: Dict[str, Any]) -> Optional[str]:
        for key in ("document", "video", "audio", "animation", "voice", "video_note"):
            if isinstance(res_obj.get(key), dict):
                return res_obj[key].get("file_id")
        if isinstance(res_obj.get("photo"), list) and res_obj["photo"]:
            return res_obj["photo"][-1].get("file_id")
        return None

    def _send_media_curl(self, endpoint: str, field: str, file_path: str,
                         data: Dict[str, Any], thumb_path: Optional[str],
                         timeout: int) -> Tuple[int, Optional[dict], str]:
        """Streaming multipart upload qua curl -K - (ẩn token khỏi ps, không nạp file vào RAM)."""
        url = f"{self.base}/{endpoint}"
        lines = [
            f'url = "{_curl_escape_cfg(url)}"',
            f'max-time = {int(timeout)}',
            "silent",
            "show-error",
            'write-out = "\\n%{http_code}"',
        ]
        for k, v in data.items():
            lines.append(f'form-string = "{_curl_escape_cfg(f"{k}={v}")}"')

        abs_file = os.path.abspath(file_path)
        fname = os.path.basename(abs_file) or "media"
        file_form = f'{field}=@"{_curl_escape_form_quoted(abs_file)}";filename="{_curl_escape_form_quoted(fname)}"'
        lines.append(f'form = "{_curl_escape_cfg(file_form)}"')

        if thumb_path and os.path.exists(thumb_path):
            abs_thumb = os.path.abspath(thumb_path)
            thumb_form = f'thumbnail=@"{_curl_escape_form_quoted(abs_thumb)}";filename="thumb.jpg";type=image/jpeg'
            lines.append(f'form = "{_curl_escape_cfg(thumb_form)}"')

        cfg_stdin = "\n".join(lines) + "\n"
        proc = subprocess.run(
            ["curl", "-K", "-"],
            input=cfg_stdin,
            capture_output=True,
            text=True,
            timeout=timeout + 30,
        )
        raw_out = proc.stdout or ""
        body_part, sep, code_str = raw_out.rpartition("\n")
        if sep and code_str.strip().isdigit():
            http_code = int(code_str.strip())
            body_text = body_part
        else:
            http_code = 0
            body_text = raw_out
        if proc.returncode != 0 and http_code == 0:
            return 0, None, (proc.stderr or body_text or f"curl exit {proc.returncode}")[:240]
        try:
            j = json.loads(body_text) if body_text.strip() else {}
        except Exception:
            j = {}
        err_src = body_text or proc.stderr or ""
        if http_code == 413 and not j.get("ok"):
            return 413, j, f"HTTP 413: {err_src[:200]}"
        return http_code, j, err_src[:200]

    def _send_media(self, endpoint: str, field: str, chat_id: int, file_path: str,
                    extra_data: Dict[str, Any], thumb_path: Optional[str] = None,
                    parse_mode: Optional[str] = "HTML", timeout: int = 1800) -> Tuple[bool, str, Optional[str]]:
        data: Dict[str, Any] = {"chat_id": chat_id, **extra_data}
        if parse_mode and data.get("caption"):
            data["parse_mode"] = parse_mode

        if shutil.which("curl"):
            try:
                http_code, j, raw_err = self._send_media_curl(endpoint, field, file_path, data, thumb_path, timeout)
                if parse_mode and self._is_parse_error(j):
                    data.pop("parse_mode", None)
                    data["caption"] = ui_mod.strip_html_tags(str(data.get("caption") or ""))[:1024]
                    http_code, j, raw_err = self._send_media_curl(endpoint, field, file_path, data, thumb_path, timeout)
                if 200 <= http_code < 300 and isinstance(j, dict) and j.get("ok"):
                    return True, "", self._extract_file_id(j.get("result") or {})
                err_msg = str((j or {}).get("description") or raw_err or f"HTTP {http_code}")
                if http_code == 413 and "413" not in err_msg:
                    err_msg = f"HTTP 413: {err_msg}"
                return False, err_msg[:220], None
            except Exception as e:
                return False, str(e), None

        # Fallback requests.post nếu thiếu curl
        files_open = []
        try:
            mf = open(file_path, "rb")
            files_open.append(mf)
            files: Dict[str, Any] = {field: mf}
            if thumb_path and os.path.exists(thumb_path):
                tf = open(thumb_path, "rb")
                files_open.append(tf)
                files["thumbnail"] = ("thumb.jpg", tf, "image/jpeg")
            r = requests.post(f"{self.base}/{endpoint}", data=data, files=files, timeout=timeout)
            j = r.json() if r.content else {}
            if parse_mode and self._is_parse_error(j):
                data.pop("parse_mode", None)
                data["caption"] = ui_mod.strip_html_tags(str(data.get("caption") or ""))[:1024]
                mf.seek(0)
                if "thumbnail" in files:
                    files["thumbnail"][1].seek(0)
                r = requests.post(f"{self.base}/{endpoint}", data=data, files=files, timeout=timeout)
                j = r.json() if r.content else {}
            if r.ok and j.get("ok"):
                return True, "", self._extract_file_id(j.get("result") or {})
            err_msg = str(j.get("description") or r.text or f"HTTP {r.status_code}")
            if r.status_code == 413 and "413" not in err_msg:
                err_msg = f"HTTP 413: {err_msg}"
            return False, err_msg[:220], None
        except Exception as e:
            return False, str(e), None
        finally:
            for f in files_open:
                try:
                    f.close()
                except Exception:
                    pass

    def send_video(self, chat_id: int, file_path: str, caption: str = "",
                   width: Optional[int] = None, height: Optional[int] = None,
                   duration: Optional[int] = None, thumb_path: Optional[str] = None) -> Tuple[bool, str]:
        d: Dict[str, Any] = {"supports_streaming": "true"}
        if caption:
            d["caption"] = caption[:1024]
        if width and height:
            d["width"], d["height"] = width, height
        if duration:
            d["duration"] = duration
        ok, err, _ = self._send_media("sendVideo", "video", chat_id, file_path, d, thumb_path=thumb_path, timeout=1800)
        return ok, err

    def send_audio(self, chat_id: int, file_path: str, caption: str = "",
                   title: str = "", performer: str = "",
                   duration: Optional[int] = None, thumb_path: Optional[str] = None) -> Tuple[bool, str]:
        d: Dict[str, Any] = {}
        if caption:
            d["caption"] = caption[:1024]
        if title:
            d["title"] = title[:128]
        if performer:
            d["performer"] = performer[:128]
        if duration:
            d["duration"] = duration
        ok, err, _ = self._send_media("sendAudio", "audio", chat_id, file_path, d, thumb_path=thumb_path, timeout=1800)
        return ok, err

    def send_animation(self, chat_id: int, file_path: str, caption: str = "",
                       width: Optional[int] = None, height: Optional[int] = None,
                       duration: Optional[int] = None) -> Tuple[bool, str]:
        d: Dict[str, Any] = {}
        if caption:
            d["caption"] = caption[:1024]
        if width and height:
            d["width"], d["height"] = width, height
        if duration:
            d["duration"] = duration
        ok, err, _ = self._send_media("sendAnimation", "animation", chat_id, file_path, d, timeout=1800)
        return ok, err

    def send_document(self, chat_id: int, file_path: str, caption: str = "") -> Tuple[bool, str]:
        ok, err, _ = self.send_document_with_id(chat_id, file_path, caption=caption)
        return ok, err

    def send_document_with_id(self, chat_id: int, file_path: str, caption: str = "") -> Tuple[bool, str, Optional[str]]:
        d: Dict[str, Any] = {}
        if caption:
            d["caption"] = caption[:1024]
        return self._send_media("sendDocument", "document", chat_id, file_path, d, timeout=1800)

    def send_photo_group(self, chat_id: int, image_paths: List[str], caption: str = "") -> Tuple[bool, str]:
        if not image_paths:
            return False, "Không có ảnh"
        if len(image_paths) == 1:
            mid = self.send_photo(chat_id, image_paths[0], caption=caption)
            return (True, "") if mid else (False, "Gửi ảnh lỗi")
        files_open = []
        try:
            media, files = [], {}
            for idx, img in enumerate(image_paths[:10]):
                key = f"photo{idx}"
                f = open(img, "rb")
                files_open.append(f)
                files[key] = f
                item: Dict[str, Any] = {"type": "photo", "media": f"attach://{key}"}
                if idx == 0 and caption:
                    item["caption"] = caption[:1024]
                media.append(item)
            r = requests.post(f"{self.base}/sendMediaGroup", data={"chat_id": chat_id, "media": json.dumps(media)}, files=files, timeout=180)
            return (True, "") if r.ok else (False, r.text[:200])
        except Exception as e:
            return False, str(e)
        finally:
            for f in files_open:
                try:
                    f.close()
                except Exception:
                    pass

    def set_my_commands(self, commands: List[Dict[str, str]]) -> bool:
        res = self._post("setMyCommands", json_data={"commands": commands}, timeout=15)
        return bool(res and res.get("ok"))

    def download_tg_file(self, file_id: str, dest_path: str) -> Tuple[bool, str]:
        res = self._post("getFile", json_data={"file_id": file_id}, timeout=20)
        if not res or not res.get("ok"):
            desc = str((res or {}).get("description") or "Không lấy được thông tin file từ Telegram")
            return False, desc
        file_path = str((res.get("result") or {}).get("file_path") or "").strip()
        if not file_path:
            return False, "Thiếu file_path"
        tmp = dest_path + ".tmp"
        # Hỗ trợ Local Bot API Server chế độ --local (trả đường dẫn file cục bộ)
        if os.path.isabs(file_path) and os.path.isfile(file_path):
            try:
                shutil.copyfile(file_path, tmp)
                os.replace(tmp, dest_path)
                try:
                    os.chmod(dest_path, 0o600)
                except OSError:
                    pass
                return True, ""
            except Exception as e:
                return False, f"Lỗi copy file cục bộ Local Bot API: {e}"
        url = f"{self.file_base}/{file_path.lstrip('/')}"
        try:
            with requests.get(url, stream=True, timeout=600) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)
            os.replace(tmp, dest_path)
            try:
                os.chmod(dest_path, 0o600)
            except OSError:
                pass
            return True, ""
        except Exception as e:
            return False, str(e)

    def is_public_api(self) -> bool:
        return self.api_base.rstrip("/") == "https://api.telegram.org"

    def send_by_file_id(self, chat_id: int, kind: str, file_id: str,
                        caption: str = "") -> Tuple[bool, str, Optional[str]]:
        k = (kind or "document").strip().lower()
        ep_map = {
            "video": ("sendVideo", "video"),
            "video_note": ("sendVideoNote", "video_note"),
            "animation": ("sendAnimation", "animation"),
            "audio": ("sendAudio", "audio"),
            "voice": ("sendVoice", "voice"),
            "photo": ("sendPhoto", "photo"),
            "document": ("sendDocument", "document"),
        }
        endpoint, field = ep_map.get(k, ("sendDocument", "document"))
        payload: Dict[str, Any] = {"chat_id": chat_id, field: file_id}
        if caption and endpoint != "sendVideoNote":
            payload["caption"] = caption[:1024]
            payload["parse_mode"] = "HTML"
        res = self._post(endpoint, json_data=payload, timeout=30)
        if endpoint != "sendVideoNote" and payload.get("parse_mode") and self._is_parse_error(res):
            payload.pop("parse_mode", None)
            payload["caption"] = ui_mod.strip_html_tags(caption)[:1024]
            res = self._post(endpoint, json_data=payload, timeout=30)
        if res and res.get("ok"):
            return True, "", self._extract_file_id(res.get("result") or {})
        desc = str((res or {}).get("description") or f"{endpoint} thất bại")
        return False, desc[:220], None


# ============================ DOWNLOAD ENGINE ============================

MODE_LABELS = {
    "best": "🎬 Video (Tốt nhất)",
    "720": "📱 Video 720p",
    "480": "⚡ Video 480p",
    "small": "📦 Video <50MB",
    "mp3": "🎵 Audio (MP3)",
    "save_best": "💾 Lưu VPS (Video)",
    "save_mp3": "💾 Lưu VPS (MP3)",
    "photo": "🖼 Ảnh / Slideshow",
    "pl_vid": "📋 Playlist (Video)",
    "pl_mp3": "📋 Playlist (MP3)",
    "clip": "✂️ Cắt đoạn video",
    "gif": "🎞 Tạo ảnh động GIF",
    "sub": "📝 Tải phụ đề",
    "thumb": "🖼 Ảnh bìa gốc HD",
    "spotify": "🟢 Spotify (MP3 + Bìa HD)",
    "aria": "🚀 aria2c 16 luồng",
    "aria_save": "🚀 aria2c → Lưu VPS",
    "vault_put": "♾️ Cất Kho Vault",
    "vault_get": "📥 Khôi phục từ Vault",
    "fx_bass": "🔊 Bass Boost",
    "fx_slowed": "🌙 Slowed + Reverb",
    "fx_nightcore": "⚡ Nightcore",
    "fx_8d": "🎧 Âm thanh 8D",
    "fx_ringtone": "🔔 Nhạc chuông 30s",
    "tg_tomp3": "🎵 Tách MP3",
    "tg_compress": "📉 Nén nhẹ video",
    "tg_togif": "🎞 Video → GIF",
    "tg_stk_img": "🎨 Ảnh → Sticker",
    "tg_stk_vid": "🎨 Video → Sticker",
    "tg_speed": "⏩ Tua tốc độ video",
    "tg_rotate": "🔄 Xoay video",
    "tg_mute": "🔇 Tắt tiếng video",
    "doc_pod": "🎧 Tài liệu → Podcast MP3",
    "doc_tr": "🌐 Dịch tài liệu",
    "doc_ai": "🤖 Tóm tắt tài liệu AI",
    "doc_txt": "📄 Tách chữ .txt",
    "doc_cmp": "🗜 Nén PDF",
    "doc_spl": "✂️ Tách trang PDF",
    "doc_sav": "💾 Lưu Docs",
    "doc_vlt": "♾️ Cất tài liệu vào Vault",
    "ai_vid": "🤖 Tóm tắt Video AI",
    "ai_stt": "🎙 Chép lời AI",
    "jk_mix": "🎧 Ghép Mixtape",
}


def build_ytdlp_format(mode: str, has_ffmpeg: Optional[bool] = None) -> Tuple[bool, List[str]]:
    if has_ffmpeg is None:
        has_ffmpeg = has_working_ffmpeg()
    if mode in ("mp3", "save_mp3", "pl_mp3"):
        return (True, ["-x", "--audio-format", "mp3", "--audio-quality", "0"]) if has_ffmpeg else (True, ["-f", "ba[ext=m4a]/ba[ext=mp3]/ba/b"])
    if not has_ffmpeg:
        if mode == "480":
            return False, ["-f", "b[height<=480][ext=mp4]/b[height<=480]/b[ext=mp4]/b"]
        if mode == "small":
            return False, ["-f", "b[filesize<48M][ext=mp4]/b[height<=480][ext=mp4]/b[ext=mp4]/b"]
        if mode == "720":
            return False, ["-f", "b[height<=720][ext=mp4]/b[ext=mp4]/b"]
        return False, ["-f", "b[ext=mp4]/b"]
    if mode == "720":
        return False, ["-f", "bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/b", "--merge-output-format", "mp4"]
    if mode == "480":
        return False, ["-f", "bv*[height<=480][ext=mp4]+ba[ext=m4a]/bv*[height<=480]+ba/b[height<=480]/b", "--merge-output-format", "mp4"]
    if mode == "small":
        return False, ["-f", "bv*[filesize<42M][ext=mp4]+ba[filesize<7M][ext=m4a]/b[filesize<48M][ext=mp4]/bv*[height<=480]+ba/b[height<=480]/b", "--merge-output-format", "mp4"]
    return False, ["-f", "bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b[ext=mp4]/b", "--merge-output-format", "mp4"]


class DownloadJob:
    def __init__(self, job_id: str, chat_id: int, msg_id: Optional[int], url: str, mode: str,
                 extra: Optional[Dict[str, Any]] = None, is_photo: bool = False):
        self.job_id = job_id
        self.chat_id = chat_id
        self.msg_id = msg_id
        self.url = url
        self.mode = mode
        self.extra = extra or {}
        self.is_photo = is_photo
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


_YTDLP_JS_FLAG_OK: Optional[bool] = None


def is_youtube_target(target: str) -> bool:
    low = (target or "").strip().lower()
    return low.startswith("ytsearch") or ("youtube.com" in low) or ("youtu.be" in low)


def _ytdlp_supports_js_runtimes() -> bool:
    global _YTDLP_JS_FLAG_OK
    if _YTDLP_JS_FLAG_OK is not None:
        return _YTDLP_JS_FLAG_OK
    try:
        r = subprocess.run(["yt-dlp", "--help"], capture_output=True, text=True, timeout=10)
        _YTDLP_JS_FLAG_OK = "--js-runtimes" in ((r.stdout or "") + (r.stderr or ""))
    except Exception:
        _YTDLP_JS_FLAG_OK = False
    return _YTDLP_JS_FLAG_OK


def build_ytdlp_runtime_args() -> List[str]:
    args = ["--force-ipv4"]
    if shutil.which("deno") is None and shutil.which("node") is not None and _ytdlp_supports_js_runtimes():
        args.extend(["--js-runtimes", "node"])
    return args


def should_retry_yt_403(cmd: List[str], logs: List[str]) -> bool:
    if not cmd or "--extractor-args" in cmd:
        return False
    if not is_youtube_target(cmd[-1]):
        return False
    joined = "\n".join(logs).lower()
    return any(
        marker in joined
        for marker in ("http error 403", "403: forbidden", "forbidden", "unable to download video data", "sabr")
    )


def build_yt_403_retry_cmd(cmd: List[str]) -> List[str]:
    has_cookies = "--cookies" in cmd
    clients = "tv,web_safari" if has_cookies else "android_vr,tv,web_safari"
    return [
        cmd[0],
        "--rm-cache-dir",
        "--no-continue",
        "--extractor-args",
        f"youtube:player_client={clients}",
        *cmd[1:],
    ]


def build_ytdlp_error_hint(url: str, err_text: str, has_cookies: bool) -> str:
    low = (err_text or "").lower()
    if is_photo_hint_url(url) or "no video" in low:
        return "\n💡 Có vẻ là bài ảnh/slideshow — thử bấm <b>🖼 Ảnh/Slide</b>!"
    if is_youtube_target(url) and any(
        m in low for m in ("403", "forbidden", "sign in", "bot", "sabr", "js challenge", "n challenge")
    ):
        if not shutil.which("deno") and not shutil.which("node"):
            return (
                "\n💡 VPS đang thiếu <code>deno</code> (JS runtime cho YouTube). "
                "Hãy chạy lại <code>install_vps.sh</code> để cài Deno + <code>yt-dlp[default]</code>!"
            )
        if not has_cookies:
            return (
                "\n💡 IP VPS có thể bị YouTube chặn/403 — hãy gửi trực tiếp file "
                "<code>cookies.txt</code> vào chat này để bot dùng cookie YouTube, hoặc chạy <code>/update</code>."
            )
        return (
            "\n💡 Cookie YouTube có thể đã hết hạn hoặc IP VPS bị chặn — hãy xuất lại "
            "<code>cookies.txt</code> mới rồi gửi vào chat, hoặc chạy <code>/update</code>."
        )
    return ""


def parse_vault_direct_kind(sha256: str) -> Optional[str]:
    s = str(sha256 or "")
    if s.startswith("tg-direct:"):
        return s.split(":", 1)[1].strip() or "document"
    return None


class DownloadManager:
    def __init__(self, cfg: Dict[str, Any], tg: TelegramClient,
                 history: Optional[HistoryStore] = None,
                 db: Optional[db_mod.BotDB] = None):
        self.cfg = cfg
        self.tg = tg
        self.history = history
        self.db = db
        self._queue: "queue.Queue[DownloadJob]" = queue.Queue()
        self._jobs: Dict[str, DownloadJob] = {}
        self._lock = threading.Lock()
        self._counter = 0
        self._stop_event = threading.Event()
        os.makedirs(self.cfg["TMP_DIR_ABS"], exist_ok=True)
        for i in range(self.cfg["MAX_CONCURRENT"]):
            threading.Thread(target=self._worker_loop, name=f"dl-{i+1}", daemon=True).start()

    def _cancel_markup(self, job_id: str) -> dict:
        return {"inline_keyboard": [[{"text": "🛑 Hủy tác vụ", "callback_data": f"cancel:{job_id}"}]]}

    def _upd(self, job: DownloadJob, html_text: str, reply_markup: Optional[dict] = None) -> None:
        self.tg.edit_auto(job.chat_id, job.msg_id, html_text, is_photo=job.is_photo, reply_markup=reply_markup)

    def enqueue(self, chat_id: int, url: str, mode: str, msg_id: Optional[int] = None,
                extra: Optional[Dict[str, Any]] = None, is_photo: bool = False) -> DownloadJob:
        with self._lock:
            self._counter += 1
            job_id = f"{int(time.time()) % 100000}_{self._counter}"
            busy = sum(1 for j in self._jobs.values() if j.state in ("running", "queued"))
        label = MODE_LABELS.get(mode, mode)
        if busy >= self.cfg["MAX_CONCURRENT"]:
            pos = busy - self.cfg["MAX_CONCURRENT"] + 1
            txt = f"<b>🕒 Đang xếp hàng (#{pos})</b> • {ui_mod.esc(label)}"
        else:
            txt = f"<b>⏳ Đang chuẩn bị</b> • {ui_mod.esc(label)}..."

        if msg_id:
            self.tg.edit_auto(chat_id, msg_id, txt, is_photo=is_photo, reply_markup=self._cancel_markup(job_id))
        else:
            msg_id = self.tg.send_text(chat_id, txt, reply_markup=self._cancel_markup(job_id))
            is_photo = False

        job = DownloadJob(job_id, chat_id, msg_id, url, mode, extra=extra, is_photo=is_photo)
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
        if not job or (chat_id is not None and job.chat_id != chat_id):
            return False
        job.cancel()
        self._upd(job, "<b>🛑 Đã hủy tác vụ.</b>", reply_markup={"inline_keyboard": []})
        return True

    def cancel_all_for_chat(self, chat_id: int) -> int:
        with self._lock:
            targets = [j for j in self._jobs.values() if j.chat_id == chat_id and not j.cancelled]
        for j in targets:
            j.cancel()
            self._upd(j, "<b>🛑 Đã hủy tác vụ.</b>", reply_markup={"inline_keyboard": []})
        return len(targets)

    def get_stats(self) -> Tuple[int, int]:
        with self._lock:
            return (
                sum(1 for j in self._jobs.values() if j.state == "running"),
                sum(1 for j in self._jobs.values() if j.state == "queued"),
            )

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            for j in list(self._jobs.values()):
                j.cancel()

    def _cookies_args(self) -> List[str]:
        cp = self.cfg["COOKIES_ABS"]
        return ["--cookies", cp] if os.path.exists(cp) and os.path.getsize(cp) > 0 else []

    def _ffmpeg_args(self) -> List[str]:
        fd = get_ffmpeg_dir()
        return ["--ffmpeg-location", fd] if fd else []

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
                m = job.mode
                if m == "photo":
                    self._run_photo_job(job)
                elif m in ("pl_vid", "pl_mp3"):
                    self._run_playlist_job(job)
                elif m == "clip":
                    self._run_clip_job(job)
                elif m == "gif":
                    self._run_gif_job(job)
                elif m == "sub":
                    self._run_sub_job(job)
                elif m == "thumb":
                    self._run_thumb_job(job)
                elif m == "spotify":
                    self._run_spotify_job(job)
                elif m in ("aria", "aria_save"):
                    self._run_aria2_job(job)
                elif m == "vault_put":
                    self._run_vault_put_job(job)
                elif m == "vault_get":
                    self._run_vault_get_job(job)
                elif m == "ai_vid":
                    self._run_ai_video_summary(job)
                elif m == "ai_stt":
                    self._run_ai_transcribe(job)
                elif m == "jk_mix":
                    self._run_jukebox_mix(job)
                elif m.startswith("doc_"):
                    self._run_doc_job(job)
                elif m.startswith("fx_"):
                    self._run_audio_fx_job(job)
                elif m.startswith("tg_"):
                    self._run_tg_media_job(job)
                else:
                    self._run_single_media_job(job)
            except Exception as e:
                if not job.cancelled:
                    self._upd(job, f"<b>❌ Lỗi xử lý:</b> {ui_mod.esc(e)}", reply_markup={"inline_keyboard": []})
            finally:
                job.set_proc(None)
                with self._lock:
                    self._jobs.pop(job.job_id, None)
                self._queue.task_done()

    def _save_to_device(self, job: DownloadJob, file_path: str, title: str = "",
                        is_audio: bool = False, is_doc: bool = False,
                        send_new_msg: bool = False) -> Optional[str]:
        save_dir = studio_mod.categorize_save_folder(
            self.cfg["SAVE_DIR"], url=job.url, is_audio=is_audio, is_doc=is_doc
        )
        try:
            os.makedirs(save_dir, exist_ok=True)
        except OSError as e:
            err_html = f"<b>❌ Không tạo được thư mục:</b> {ui_mod.code(save_dir)}\n{ui_mod.esc(e)}"
            if send_new_msg:
                self.tg.send_text(job.chat_id, err_html)
            else:
                self._upd(job, err_html, reply_markup={"inline_keyboard": []})
            return None
        ext = os.path.splitext(file_path)[1] or ".mp4"
        base = sanitize_filename(title or os.path.splitext(os.path.basename(file_path))[0])
        dest = os.path.join(save_dir, f"{base}{ext}")
        if os.path.exists(dest):
            dest = os.path.join(save_dir, f"{base}_{int(time.time()) % 10000}{ext}")
        shutil.move(file_path, dest)
        sz = os.path.getsize(dest) / (1024 * 1024)
        ok_html = f"<b>✅ Đã lưu trên VPS ({sz:.1f} MB)!</b>\n📂 {ui_mod.code(dest)}"
        if send_new_msg:
            self.tg.send_text(job.chat_id, ok_html)
        else:
            self._upd(job, ok_html, reply_markup={"inline_keyboard": []})
        return dest

    def _format_tg_download_err(self, err: str) -> str:
        msg = ui_mod.esc(err)
        if self.tg.is_too_large_error(err) and self.tg.is_public_api():
            msg += (
                "\n💡 Telegram Bot API công khai giới hạn tải file từ chat xuống VPS tối đa <b>20 MB</b> "
                "(dùng Local Bot API <code>TELEGRAM_API_BASE</code> cho file tới 2 GB). "
                "Riêng <b>♾️ Cất Vault</b> lưu trực tiếp file chat tới 2 GB không cần tải về VPS!"
            )
        return msg

    def _store_tg_direct_in_vault(self, job: DownloadJob, file_id: str, display_name: str,
                                  file_size: int = 0, tg_kind: str = "document") -> bool:
        if self.db is None:
            self._upd(job, "<b>❌ Kho Vault cần SQLite BotDB.</b>", reply_markup={"inline_keyboard": []})
            return False
        kind = (tg_kind or "document").strip().lower()
        vid = self.db.add_vault_file(
            job.chat_id, display_name, int(file_size or 0), f"tg-direct:{kind}", [file_id]
        )
        sz_txt = f"{file_size / (1024 * 1024):.1f} MB" if file_size and file_size > 0 else "Telegram Cloud"
        self.tg.send_text(
            job.chat_id,
            f"<b>✅ ĐÃ CẤT VÀO KHO VAULT (#{vid})</b>\n"
            + ui_mod.quote([
                f"📦 <b>Tên:</b> {ui_mod.esc(display_name)}",
                f"💾 Dung lượng: {ui_mod.code(sz_txt)} (Telegram Cloud gốc — tối đa 2 GB)",
                f"⚡ Lưu thẳng bằng <code>file_id</code> — không cần tải về VPS!",
            ]),
            reply_markup={
                "inline_keyboard": [
                    [
                        {"text": "📤 Gửi lại chat", "callback_data": f"vsend:{vid}"},
                        {"text": "💾 Tải về VPS", "callback_data": f"vget:{vid}"},
                    ],
                    [{"text": "🗑 Xóa Vault", "callback_data": f"vdel:{vid}"}],
                ]
            },
        )
        return True

    def _store_file_in_vault(self, job: DownloadJob, file_path: str, display_name: str) -> bool:
        if self.db is None:
            self._upd(job, "<b>❌ Kho Vault cần SQLite BotDB.</b>", reply_markup={"inline_keyboard": []})
            return False
        work_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"vlt_{job.job_id}")
        os.makedirs(work_dir, exist_ok=True)
        chunk_mb = float(self.cfg.get("VAULT_CHUNK_MB") or 19.0)
        if self.tg.is_public_api() and chunk_mb > 19.0:
            chunk_mb = 19.0
        try:
            self._upd(job, f"<b>♾️ Đang cắt mảnh {chunk_mb:g} MB &amp; tính SHA-256...</b>", reply_markup=self._cancel_markup(job.job_id))
            digest, total_bytes, chunks = studio_mod.split_file_for_vault(file_path, work_dir, chunk_mb=chunk_mb)
            if not chunks:
                self._upd(job, "<b>❌ File trống, không thể cất vào Vault.</b>", reply_markup={"inline_keyboard": []})
                return False
            chunk_ids: List[str] = []
            for idx, cp in enumerate(chunks, 1):
                if job.cancelled:
                    return False
                self._upd(job, f"<b>♾️ Đang tải mảnh {idx}/{len(chunks)} lên Kho Telegram Vault...</b>", reply_markup=self._cancel_markup(job.job_id))
                cap = f"♾️ <b>VAULT</b> {ui_mod.esc(display_name)} [{idx}/{len(chunks)}]"
                ok, err, fid = self.tg.send_document_with_id(job.chat_id, cp, caption=cap)
                if not ok or not fid:
                    self._upd(job, f"<b>❌ Lỗi đẩy mảnh {idx}:</b> {ui_mod.esc(err)}", reply_markup={"inline_keyboard": []})
                    return False
                chunk_ids.append(fid)
            vid = self.db.add_vault_file(job.chat_id, display_name, total_bytes, digest, chunk_ids)
            mb = total_bytes / (1024 * 1024)
            self.tg.send_text(
                job.chat_id,
                f"<b>✅ ĐÃ CẤT VÀO KHO VAULT (#{vid})</b>\n"
                + ui_mod.quote([
                    f"📦 <b>Tên:</b> {ui_mod.esc(display_name)}",
                    f"💾 Dung lượng: {ui_mod.code(f'{mb:.1f} MB')} ({len(chunk_ids)} mảnh)",
                    f"🔐 SHA-256: {ui_mod.code(digest[:16] + '...')}",
                ]),
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "📥 Khôi phục về VPS", "callback_data": f"vget:{vid}"},
                            {"text": "📤 Gửi mảnh", "callback_data": f"vsend:{vid}"},
                        ],
                        [{"text": "🗑 Xóa Vault", "callback_data": f"vdel:{vid}"}],
                    ]
                },
            )
            return True
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def _fallback_deliver(self, job: DownloadJob, file_path: str, title: str = "",
                          is_audio: bool = False, is_doc: bool = False,
                          hist_mode: Optional[str] = None, hist_url: Optional[str] = None,
                          keep_source: bool = False) -> bool:
        """Chuỗi auto-fallback khi vượt giới hạn Telegram: Rclone Cloud -> Host tạm -> downloads/."""
        size_mb = os.path.getsize(file_path) / (1024 * 1024)
        disp_title = title or os.path.splitext(os.path.basename(file_path))[0]
        rec_url = hist_url or job.url

        rclone_dest = str(self.cfg.get("RCLONE_REMOTE") or "").strip()
        if rclone_dest and tools_mod.has_rclone():
            self._upd(job, f"<b>☁️ File {size_mb:.1f} MB → Rclone Cloud ({ui_mod.esc(rclone_dest)})...</b>", reply_markup={"inline_keyboard": []})
            link, nguon = tools_mod.upload_rclone_cloud(file_path, rclone_dest)
            if link:
                self.tg.send_text(
                    job.chat_id,
                    f"<b>✅ Tải xong ({size_mb:.1f} MB)</b>\n"
                    + ui_mod.quote([f"📌 {ui_mod.esc(disp_title[:140])}" if disp_title else "", f"🔗 {link}", f"☁️ {ui_mod.esc(nguon)}"]),
                    disable_preview=False,
                )
                if self.history and hist_mode:
                    self.history.add(job.chat_id, hist_mode, rec_url, title=disp_title, size_mb=size_mb)
                return True

        self._upd(job, f"<b>☁️ File {size_mb:.1f} MB vượt giới hạn TG</b> — đang upload host tạm...", reply_markup={"inline_keyboard": []})
        link, nguon = upload_temp_host(file_path)
        if link:
            kb = {"inline_keyboard": [[{"text": "♾️ Cất vĩnh viễn vào Vault", "callback_data": "ui:vault"}]]}
            self.tg.send_text(
                job.chat_id,
                f"<b>✅ Tải xong ({size_mb:.1f} MB)!</b>\n"
                + ui_mod.quote([f"📌 {ui_mod.esc(disp_title[:140])}" if disp_title else "", f"🔗 {link}", f"☁️ Nguồn: {ui_mod.esc(nguon)}"]),
                reply_markup=kb, disable_preview=False,
            )
            if self.history and hist_mode:
                self.history.add(job.chat_id, hist_mode, rec_url, title=disp_title, size_mb=size_mb)
            return True

        if keep_source:
            self.tg.send_text(
                job.chat_id,
                f"<b>⚠️ File {size_mb:.1f} MB vượt giới hạn Telegram</b> — đã giữ sẵn trên VPS:\n📂 {ui_mod.code(file_path)}",
            )
            if self.history and hist_mode:
                self.history.add(job.chat_id, hist_mode, rec_url, title=disp_title, size_mb=size_mb)
            return True

        dest = self._save_to_device(
            job, file_path, title=disp_title, is_audio=is_audio, is_doc=is_doc, send_new_msg=True
        )
        if dest and self.history and hist_mode:
            self.history.add(job.chat_id, hist_mode, rec_url, title=disp_title, size_mb=os.path.getsize(dest) / (1024 * 1024))
        return bool(dest)

    def _send_media_or_fallback(self, job: DownloadJob, kind: str, file_path: str,
                                caption: str = "", title: str = "", performer: str = "",
                                duration: Optional[int] = None, width: Optional[int] = None,
                                height: Optional[int] = None, thumb_path: Optional[str] = None,
                                is_audio: bool = False, is_doc: bool = False,
                                hist_mode: Optional[str] = None, hist_url: Optional[str] = None,
                                keep_source: bool = False) -> Tuple[bool, str]:
        """
        Thống nhất gửi file không giới hạn cho mọi luồng:
          - TG_LIMIT_MB <= 0 hoặc size_mb <= TG_LIMIT_MB -> stream upload tới TELEGRAM_API_BASE
          - Gặp lỗi 413 / too large / too big (hoặc vượt TG_LIMIT_MB > 0) -> auto-fallback
            Rclone Cloud -> upload_temp_host -> lưu thư mục downloads/
        """
        size_mb = os.path.getsize(file_path) / (1024 * 1024)
        limit_mb = float(self.cfg.get("TG_LIMIT_MB") or 0.0)
        disp_title = title or os.path.splitext(os.path.basename(file_path))[0]

        if limit_mb <= 0 or size_mb <= limit_mb:
            self._upd(job, f"<b>📤 Đang gửi lên Telegram</b> ({size_mb:.1f} MB)...", reply_markup={"inline_keyboard": []})
            action_map = {"video": "upload_video", "audio": "upload_audio", "animation": "upload_video", "document": "upload_document"}
            self.tg.send_action(job.chat_id, action_map.get(kind, "upload_document"))
            if kind == "video":
                ok, err = self.tg.send_video(job.chat_id, file_path, caption=caption, width=width, height=height, duration=duration, thumb_path=thumb_path)
            elif kind == "audio":
                ok, err = self.tg.send_audio(job.chat_id, file_path, caption=caption, title=title, performer=performer, duration=duration, thumb_path=thumb_path)
            elif kind == "animation":
                ok, err = self.tg.send_animation(job.chat_id, file_path, caption=caption, width=width, height=height, duration=duration)
            else:
                ok, err = self.tg.send_document(job.chat_id, file_path, caption=caption)

            if ok:
                if self.history and hist_mode:
                    self.history.add(job.chat_id, hist_mode, hist_url or job.url, title=disp_title, size_mb=size_mb)
                return True, ""

            if self.tg.is_too_large_error(err):
                ok_fb = self._fallback_deliver(
                    job, file_path, title=disp_title, is_audio=is_audio or kind == "audio",
                    is_doc=is_doc or kind == "document", hist_mode=hist_mode, hist_url=hist_url,
                    keep_source=keep_source,
                )
                return ok_fb, "" if ok_fb else err

            return False, err

        ok_fb = self._fallback_deliver(
            job, file_path, title=disp_title, is_audio=is_audio or kind == "audio",
            is_doc=is_doc or kind == "document", hist_mode=hist_mode, hist_url=hist_url,
            keep_source=keep_source,
        )
        return ok_fb, "" if ok_fb else "Không gửi được qua fallback."

    def send_saved_file(self, chat_id: int, file_path: str) -> None:
        """Gửi file từ /files qua _send_media_or_fallback (không xóa/di chuyển file gốc khi fallback)."""
        mid = self.tg.send_text(chat_id, f"<b>📤 Đang gửi:</b> {ui_mod.esc(os.path.basename(file_path))}...")
        dummy = DownloadJob(f"fs_{int(time.time() * 1000)}", chat_id, mid, f"file://{file_path}", "files")
        ok, err = self._send_media_or_fallback(
            dummy, "document", file_path,
            caption=f"📄 {ui_mod.esc(os.path.basename(file_path))}",
            title=os.path.splitext(os.path.basename(file_path))[0],
            is_doc=True, keep_source=True,
        )
        if ok:
            self.tg.delete_message(chat_id, mid)
        else:
            self._upd(dummy, f"<b>❌ Gửi file lỗi:</b> {ui_mod.esc(err)}", reply_markup={"inline_keyboard": []})

    def _deliver_file(self, job: DownloadJob, job_dir: str, file_path: str,
                      is_audio: bool, save_only: bool, prefix: str = "") -> bool:
        meta = read_ytdlp_metadata(job_dir, file_path)
        title = str(meta.get("title") or "").strip()
        uploader = str(meta.get("artist") or meta.get("uploader") or meta.get("channel") or "").strip()
        if save_only:
            dest = self._save_to_device(job, file_path, title=title, is_audio=is_audio)
            if dest and self.history:
                self.history.add(job.chat_id, job.mode, meta.get("webpage_url") or job.url, title=title, size_mb=os.path.getsize(dest) / (1024 * 1024))
            return bool(dest)

        size_mb = os.path.getsize(file_path) / (1024 * 1024)
        dur, w, h = meta.get("duration"), meta.get("width"), meta.get("height")
        if not is_audio and (not w or not h or not dur):
            pr = probe_media_info(file_path)
            w, h, dur = pr.get("width") or w, pr.get("height") or h, pr.get("duration") or dur
        elif is_audio and not dur:
            dur = probe_media_info(file_path).get("duration") or dur
        dur_int = int(round(float(dur))) if dur else None
        thumb = prepare_thumbnail(job_dir, file_path)

        parts = []
        if prefix:
            parts.append(ui_mod.bold(prefix))
        if title:
            parts.append(f"<b>📌 {ui_mod.esc(title[:160])}</b>")
        bits = [ui_mod.esc(x) for x in (uploader[:40], ui_mod.fmt_duration(dur_int), f"{size_mb:.1f} MB") if x]
        parts.append(" • ".join(bits))
        caption = "\n".join(parts)

        ok, err = self._send_media_or_fallback(
            job,
            "audio" if is_audio else "video",
            file_path,
            caption=caption,
            title=title,
            performer=uploader,
            duration=dur_int,
            width=int(w) if w else None,
            height=int(h) if h else None,
            thumb_path=thumb,
            is_audio=is_audio,
            hist_mode=job.mode,
            hist_url=meta.get("webpage_url") or job.url,
        )
        if not ok:
            self.tg.send_text(job.chat_id, f"<b>❌ Gửi Telegram lỗi:</b> {ui_mod.esc(err)}")
            return False
        return True

    def _exec_ytdlp_once(self, job: DownloadJob, cmd: List[str], header: str) -> Tuple[int, List[str], List[str]]:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)
        job.set_proc(proc)
        logs, fps = [], []
        last_edit = 0.0
        interval = self.cfg["PROGRESS_EDIT_INTERVAL_SEC"]
        deadline = time.time() + self.cfg["DOWNLOAD_TIMEOUT_SEC"]
        assert proc.stdout is not None
        for raw in proc.stdout:
            if job.cancelled:
                break
            if time.time() > deadline:
                job.cancel()
                return -2, fps, ["Quá thời gian tải cho phép"]
            line = raw.strip()
            if not line:
                continue
            if line.startswith("FILE|"):
                fp = line[5:].strip()
                if fp:
                    fps.append(fp)
                continue
            prog = parse_progress_line(line)
            if prog is not None:
                now = time.time()
                if now - last_edit >= interval:
                    pct, speed, eta, total = prog
                    det = [f"{pct:.1f}%"]
                    if total:
                        det.append(total)
                    if speed:
                        det.append(speed)
                    if eta:
                        det.append(f"ETA {eta}")
                    msg = f"<b>{ui_mod.esc(header)}</b>\n<code>{ui_mod.bar(pct, 12)}</code>\n{ui_mod.esc(' • '.join(det))}"
                    self._upd(job, msg, reply_markup=self._cancel_markup(job.job_id))
                    last_edit = now
                continue
            if line.startswith(("[Merger]", "[ExtractAudio]", "[SponsorBlock]", "[EmbedThumbnail]")):
                self._upd(job, f"<b>{ui_mod.esc(header)}</b>\n⚙️ Đang hậu kỳ bằng ffmpeg...", reply_markup=self._cancel_markup(job.job_id))
            logs.append(line)
        if job.cancelled:
            return -1, fps, logs
        return proc.wait(), fps, logs

    def _run_ytdlp_with_progress(self, job: DownloadJob, cmd: List[str], header: str) -> Tuple[int, List[str], List[str]]:
        rc, fps, logs = self._exec_ytdlp_once(job, cmd, header)
        if rc not in (0, -1, -2) and not job.cancelled and should_retry_yt_403(cmd, logs):
            self._upd(
                job,
                f"<b>{ui_mod.esc(header)}</b>\n🔄 Gặp lỗi 403 YouTube — đang thử lại bằng client dự phòng...",
                reply_markup=self._cancel_markup(job.job_id),
            )
            retry_cmd = build_yt_403_retry_cmd(cmd)
            rc2, fps2, logs2 = self._exec_ytdlp_once(job, retry_cmd, header)
            if rc2 == 0 or job.cancelled or rc2 in (-1, -2):
                return rc2, fps2, logs2
            return rc2, fps2, (logs2 if any("ERROR:" in l for l in logs2) else (logs + logs2))
        return rc, fps, logs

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
        turbo = tools_mod.build_turbo_ytdlp_args(self.cfg)
        hdr = f"⏳ {label}" + (" ⚡4x" if turbo else "")
        try:
            cmd = [
                "yt-dlp", "--no-playlist", "--newline", "--no-warnings",
                "--write-info-json", "--write-thumbnail",
                "--progress-template", "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                "--print", "after_move:FILE|%(filepath)s",
                *build_ytdlp_runtime_args(), *self._cookies_args(), *self._ffmpeg_args(), *turbo, *extra_post, *fmt_args,
                "-o", os.path.join(job_dir, "%(id)s.%(ext)s"), job.url,
            ]
            self._upd(job, f"<b>{ui_mod.esc(hdr)}</b>...", reply_markup=self._cancel_markup(job.job_id))
            rc, fps, logs = self._run_ytdlp_with_progress(job, cmd, hdr)
            if job.cancelled or rc == -1:
                return
            if rc == -2:
                self._upd(job, f"<b>❌ Quá thời gian tải ({self.cfg['DOWNLOAD_TIMEOUT_SEC']//60} phút).</b>", reply_markup={"inline_keyboard": []})
                return
            if rc != 0:
                errs = [l for l in logs if "ERROR:" in l] or logs[-2:]
                em = "\n".join(errs)[-350:]
                hint = build_ytdlp_error_hint(job.url, em, bool(self._cookies_args()))
                self._upd(job, f"<b>❌ Tải thất bại:</b>\n{ui_mod.code(em)}{hint}", reply_markup={"inline_keyboard": []})
                return
            fp = fps[-1] if fps else None
            if not fp or not os.path.exists(fp):
                exts = (".mp3", ".m4a", ".opus") if is_audio else (".mp4", ".mkv", ".webm", ".mov")
                cands = [os.path.join(job_dir, f) for f in os.listdir(job_dir) if f.lower().endswith(exts)]
                fp = cands[0] if cands else None
            if not fp or not os.path.exists(fp):
                self._upd(job, "<b>❌ Không tìm thấy file sau khi tải.</b>", reply_markup={"inline_keyboard": []})
                return
            ok = self._deliver_file(job, job_dir, fp, is_audio=is_audio, save_only=save_only)
            if ok and not save_only:
                self.tg.delete_message(job.chat_id, job.msg_id)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_playlist_job(self, job: DownloadJob) -> None:
        max_items = self.cfg["MAX_PLAYLIST_ITEMS"]
        is_audio = (job.mode == "pl_mp3")
        self._upd(job, f"<b>📋 Đang đọc Playlist (tối đa {max_items} mục)...</b>", reply_markup=self._cancel_markup(job.job_id))
        r = subprocess.run(["yt-dlp", "--flat-playlist", "--dump-single-json", "--playlist-end", str(max_items), *build_ytdlp_runtime_args(), *self._cookies_args(), job.url], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            self._upd(job, f"<b>❌ Lỗi đọc playlist:</b>\n{ui_mod.code((r.stderr or r.stdout)[-250:])}", reply_markup={"inline_keyboard": []})
            return
        urls = []
        for e in (json.loads(r.stdout or "{}").get("entries") or [])[:max_items]:
            if isinstance(e, dict):
                u = e.get("webpage_url") or e.get("url")
                if u and not u.startswith("http") and (e.get("ie_key") or "").lower() == "youtube":
                    u = f"https://www.youtube.com/watch?v={u}"
                if u and u.startswith("http"):
                    urls.append(u)
        if not urls:
            self._upd(job, "<b>❌ Không tìm thấy mục nào trong Playlist.</b>", reply_markup={"inline_keyboard": []})
            return
        _, fmt_args = build_ytdlp_format("mp3" if is_audio else "720")
        ok_cnt = 0
        for idx, u in enumerate(urls, 1):
            if job.cancelled:
                return
            item_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}_{idx}")
            os.makedirs(item_dir, exist_ok=True)
            try:
                hdr = f"📋 Playlist {idx}/{len(urls)} ({'MP3' if is_audio else '720p'})"
                cmd = [
                    "yt-dlp", "--no-playlist", "--newline", "--no-warnings",
                    "--write-info-json", "--write-thumbnail",
                    "--progress-template", "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                    "--print", "after_move:FILE|%(filepath)s",
                    *build_ytdlp_runtime_args(), *self._cookies_args(), *self._ffmpeg_args(), *tools_mod.build_turbo_ytdlp_args(self.cfg), *fmt_args,
                    "-o", os.path.join(item_dir, "%(id)s.%(ext)s"), u,
                ]
                rc, fps, _ = self._run_ytdlp_with_progress(job, cmd, hdr)
                if not job.cancelled and rc == 0 and fps and os.path.exists(fps[-1]):
                    if self._deliver_file(job, item_dir, fps[-1], is_audio=is_audio, save_only=False, prefix=f"[{idx}/{len(urls)}]"):
                        ok_cnt += 1
            finally:
                shutil.rmtree(item_dir, ignore_errors=True)
        if not job.cancelled:
            self._upd(job, f"<b>✅ Hoàn tất Playlist:</b> {ok_cnt}/{len(urls)} mục thành công.", reply_markup={"inline_keyboard": []})

    def _run_photo_job(self, job: DownloadJob) -> None:
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        max_p = self.cfg["MAX_PHOTOS"]
        try:
            self._upd(job, "<b>🖼 Đang tải ảnh / slideshow...</b>", reply_markup=self._cancel_markup(job.job_id))
            images, audio_path, title = [], None, ""
            if "tiktok.com" in job.url.lower():
                try:
                    data = (requests.post("https://www.tikwm.com/api/", data={"url": job.url, "hd": 1}, timeout=20).json() or {}).get("data") or {}
                    title = str(data.get("title") or "").strip()
                    for idx, iu in enumerate((data.get("images") or [])[:max_p], 1):
                        ir = requests.get(iu, timeout=30)
                        if ir.ok and ir.content:
                            p = os.path.join(job_dir, f"slide_{idx:02d}.jpg")
                            open(p, "wb").write(ir.content)
                            images.append(p)
                    if images and data.get("music"):
                        mr = requests.get(data["music"], timeout=30)
                        if mr.ok and mr.content:
                            audio_path = os.path.join(job_dir, "music.mp3")
                            open(audio_path, "wb").write(mr.content)
                except Exception:
                    pass
            if not images and shutil.which("gallery-dl"):
                cmd = ["gallery-dl", "-D", job_dir, "--range", f"1-{max_p}", *self._cookies_args(), job.url]
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                job.set_proc(proc)
                proc.communicate(timeout=180)
                if job.cancelled:
                    return
                images = [os.path.join(job_dir, f) for f in sorted(os.listdir(job_dir)) if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))]
            if not images:
                self._upd(job, "<b>❌ Không tìm thấy ảnh nào từ link này.</b>", reply_markup={"inline_keyboard": []})
                return
            self.tg.send_action(job.chat_id, "upload_photo")
            for i in range(0, len(images), 10):
                cap = f"🖼 {title[:180]} ({len(images)} ảnh)" if (i == 0 and title) else ""
                self.tg.send_photo_group(job.chat_id, images[i:i+10], caption=cap)
            if audio_path and os.path.exists(audio_path):
                self.tg.send_audio(job.chat_id, audio_path, caption="🎵 Nhạc nền slideshow", title=title or "TikTok Audio")
            if self.history:
                self.history.add(job.chat_id, job.mode, job.url, title=title or f"Album {len(images)} ảnh")
            self.tg.delete_message(job.chat_id, job.msg_id)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_clip_job(self, job: DownloadJob) -> None:
        if not has_working_ffmpeg():
            self._upd(job, "<b>❌ Lệnh /cat cần ffmpeg hoạt động.</b>", reply_markup={"inline_keyboard": []})
            return
        st, en = int(job.extra.get("start", 0)), int(job.extra.get("end", 30))
        sec = f"*{format_timecode_hhmmss(st)}-{format_timecode_hhmmss(en)}"
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            _, fmt_args = build_ytdlp_format("720", has_ffmpeg=True)
            cmd = [
                "yt-dlp", "--no-playlist", "--newline", "--no-warnings",
                "--write-info-json", "--write-thumbnail", "--download-sections", sec, "--force-keyframes-at-cuts",
                "--progress-template", "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                "--print", "after_move:FILE|%(filepath)s",
                *build_ytdlp_runtime_args(), *self._cookies_args(), *self._ffmpeg_args(), *fmt_args,
                "-o", os.path.join(job_dir, "%(id)s_clip.%(ext)s"), job.url,
            ]
            rc, fps, logs = self._run_ytdlp_with_progress(job, cmd, f"✂️ Cắt {format_duration(st)} → {format_duration(en)}")
            if job.cancelled or rc != 0 or not fps:
                if not job.cancelled:
                    em = chr(10).join(logs[-2:])[-300:]
                    hint = build_ytdlp_error_hint(job.url, em, bool(self._cookies_args()))
                    self._upd(job, f"<b>❌ Cắt video thất bại:</b>\n{ui_mod.code(em)}{hint}", reply_markup={"inline_keyboard": []})
                return
            if self._deliver_file(job, job_dir, fps[-1], is_audio=False, save_only=False, prefix=f"✂️ {format_duration(st)} → {format_duration(en)}"):
                self.tg.delete_message(job.chat_id, job.msg_id)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_gif_job(self, job: DownloadJob) -> None:
        if not has_working_ffmpeg():
            self._upd(job, "<b>❌ Lệnh /gif cần ffmpeg hoạt động.</b>", reply_markup={"inline_keyboard": []})
            return
        st = int(job.extra.get("start") or 0)
        en = min(int(job.extra.get("end") or 12), st + 30)
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            cmd = [
                "yt-dlp", "--no-playlist", "--newline", "--no-warnings", "--write-info-json",
                "--download-sections", f"*{format_timecode_hhmmss(st)}-{format_timecode_hhmmss(en)}", "--force-keyframes-at-cuts",
                "-f", "bv*[height<=480][ext=mp4]/b[height<=480]/b[ext=mp4]/b",
                "--progress-template", "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                "--print", "after_move:FILE|%(filepath)s",
                *build_ytdlp_runtime_args(), *self._cookies_args(), *self._ffmpeg_args(),
                "-o", os.path.join(job_dir, "%(id)s_src.%(ext)s"), job.url,
            ]
            rc, fps, _ = self._run_ytdlp_with_progress(job, cmd, f"🎞 Tạo GIF {format_duration(st)}→{format_duration(en)}")
            if job.cancelled or rc != 0 or not fps:
                if not job.cancelled:
                    self._upd(job, "<b>❌ Không tải được đoạn video tạo GIF.</b>", reply_markup={"inline_keyboard": []})
                return
            out_gif = os.path.join(job_dir, "out_gif.mp4")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", fps[-1], "-an", "-vf", "scale='min(480,iw)':-2:flags=lanczos,fps=15", "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_gif], check=True, timeout=180)
            pr = probe_media_info(out_gif)
            ok, err = self._send_media_or_fallback(
                job, "animation", out_gif, caption="🎞 GIF lặp mượt",
                title=f"gif_{job.job_id}", width=pr.get("width"), height=pr.get("height"),
                duration=pr.get("duration"),
            )
            if ok:
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self._upd(job, f"<b>❌ Gửi GIF lỗi:</b> {ui_mod.esc(err)}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_sub_job(self, job: DownloadJob) -> None:
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            self._upd(job, "<b>📝 Đang tải phụ đề VI/EN...</b>", reply_markup=self._cancel_markup(job.job_id))
            cmd = [
                "yt-dlp", "--no-playlist", "--skip-download", "--no-warnings",
                "--write-subs", "--write-auto-subs", "--sub-langs", "vi,vi-orig,en,en-orig",
                *build_ytdlp_runtime_args(), *self._cookies_args(), *self._ffmpeg_args(),
                "-o", os.path.join(job_dir, "%(title).45s.%(ext)s"), job.url,
            ]
            if has_working_ffmpeg():
                cmd.extend(["--convert-subs", "srt"])
            subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            subs = sorted(os.path.join(job_dir, f) for f in os.listdir(job_dir) if f.lower().endswith((".srt", ".vtt")))
            if not subs:
                self._upd(job, "<b>❌ Video không có phụ đề VI/EN.</b>", reply_markup={"inline_keyboard": []})
                return
            subs.sort(key=lambda p: (0 if ".vi" in os.path.basename(p).lower() else 1, os.path.basename(p)))
            for sf in subs[:2]:
                self.tg.send_document(job.chat_id, sf, caption=f"📝 {ui_mod.esc(os.path.basename(sf))}")
            plain = srt_to_plain_text(open(subs[0], "r", encoding="utf-8", errors="ignore").read())
            if plain:
                tp = os.path.splitext(subs[0])[0] + "_clean.txt"
                open(tp, "w", encoding="utf-8").write(plain + "\n")
                self.tg.send_document(job.chat_id, tp, caption="📄 Bản chữ sạch (đã bỏ mốc thời gian)")
            self.tg.delete_message(job.chat_id, job.msg_id)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_thumb_job(self, job: DownloadJob) -> None:
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            cmd = ["yt-dlp", "--no-playlist", "--skip-download", "--no-warnings", "--write-thumbnail", "--write-info-json", *build_ytdlp_runtime_args(), *self._cookies_args(), *self._ffmpeg_args(), "-o", os.path.join(job_dir, "cover.%(ext)s"), job.url]
            if has_working_ffmpeg():
                cmd.extend(["--convert-thumbnails", "jpg"])
            subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            imgs = [os.path.join(job_dir, f) for f in os.listdir(job_dir) if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))]
            if not imgs:
                self._upd(job, "<b>❌ Không tìm thấy ảnh bìa.</b>", reply_markup={"inline_keyboard": []})
                return
            self.tg.send_photo(job.chat_id, imgs[0], caption="<b>🖼 Ảnh bìa gốc HD</b>")
            self.tg.delete_message(job.chat_id, job.msg_id)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_spotify_job(self, job: DownloadJob) -> None:
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            self._upd(job, "<b>🟢 Đang đọc metadata Spotify...</b>", reply_markup=self._cancel_markup(job.job_id))
            sp = tools_mod.resolve_spotify_track(job.url)
            if not sp:
                self._upd(job, "<b>❌ Không đọc được link Spotify Track này.</b>", reply_markup={"inline_keyboard": []})
                return
            title, artist = sp["title"], sp["artist"]
            disp = f"{title} - {artist}" if artist else title
            ff_ok = has_working_ffmpeg()
            _, fmt_args = build_ytdlp_format("mp3", has_ffmpeg=ff_ok)
            cmd = [
                "yt-dlp", "--no-playlist", "--newline", "--no-warnings", "--write-info-json",
                "--progress-template", "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                "--print", "after_move:FILE|%(filepath)s",
                *build_ytdlp_runtime_args(), *self._cookies_args(), *self._ffmpeg_args(), *fmt_args,
                "-o", os.path.join(job_dir, "sp_raw.%(ext)s"), f"ytsearch1:{sp['query']}",
            ]
            rc, fps, _ = self._run_ytdlp_with_progress(job, cmd, f"🟢 Spotify: {disp[:40]}")
            if job.cancelled or rc != 0 or not fps:
                if not job.cancelled:
                    self._upd(job, "<b>❌ Không tải được nhạc Spotify.</b>", reply_markup={"inline_keyboard": []})
                return
            final_fp = fps[-1]
            cov_jpg = None
            if sp.get("cover_url"):
                try:
                    cr = requests.get(sp["cover_url"], timeout=20)
                    if cr.ok and cr.content:
                        cov_jpg = os.path.join(job_dir, "cover.jpg")
                        open(cov_jpg, "wb").write(cr.content)
                except Exception:
                    pass
            if ff_ok and final_fp.lower().endswith(".mp3"):
                out_fp = os.path.join(job_dir, f"{sanitize_filename(disp)}.mp3")
                ff_cmd = ["ffmpeg", "-y", "-v", "error", "-i", final_fp]
                if cov_jpg:
                    ff_cmd.extend(["-i", cov_jpg, "-map", "0:a", "-map", "1:0", "-c", "copy", "-id3v2_version", "3"])
                else:
                    ff_cmd.extend(["-c", "copy", "-id3v2_version", "3"])
                ff_cmd.extend(["-metadata", f"title={title}"])
                if artist:
                    ff_cmd.extend(["-metadata", f"artist={artist}"])
                ff_cmd.append(out_fp)
                subprocess.run(ff_cmd, capture_output=True, timeout=45)
                if os.path.exists(out_fp) and os.path.getsize(out_fp) > 0:
                    final_fp = out_fp
            thumb = prepare_thumbnail(job_dir, final_fp)
            dur = probe_media_info(final_fp).get("duration")
            sz = os.path.getsize(final_fp) / (1024 * 1024)
            cap = f"<b>🟢 {ui_mod.esc(title)}</b>\n👤 {ui_mod.esc(artist or 'Spotify')} • {ui_mod.fmt_duration(dur)} • {sz:.1f} MB"
            ok, err = self._send_media_or_fallback(
                job, "audio", final_fp, caption=cap, title=title,
                performer=artist or "Spotify", duration=dur, thumb_path=thumb,
                is_audio=True, hist_mode="spotify", hist_url=job.url,
            )
            if ok:
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self._upd(job, f"<b>❌ Gửi nhạc lỗi:</b> {ui_mod.esc(err)}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_aria2_job(self, job: DownloadJob) -> None:
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            if tools_mod.has_aria2():
                cmd = ["aria2c", "-x", "16", "-s", "16", "-k", "1M", "--seed-time=0", "--summary-interval=2", "--console-log-level=warn", "--allow-overwrite=true", "-d", job_dir, job.url]
                rc, _, logs = self._run_ytdlp_with_progress(job, cmd, "🚀 aria2c 16 luồng")
            else:
                if job.url.lower().startswith("magnet:"):
                    self._upd(job, "<b>❌ Link Magnet cần cài aria2:</b> <code>sudo apt install -y aria2</code>", reply_markup={"inline_keyboard": []})
                    return
                proc = subprocess.Popen(["curl", "-fL", "--max-time", "900", "-O", "-J", job.url], cwd=job_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                job.set_proc(proc)
                out, _ = proc.communicate(timeout=910)
                rc, logs = proc.returncode, (out or "").splitlines()
            if job.cancelled or rc != 0:
                if not job.cancelled:
                    self._upd(job, f"<b>❌ Tải file thất bại:</b>\n{ui_mod.code(chr(10).join(logs[-3:])[-300:])}", reply_markup={"inline_keyboard": []})
                return
            files = sorted([os.path.join(job_dir, f) for f in os.listdir(job_dir) if os.path.isfile(os.path.join(job_dir, f)) and not f.endswith(".aria2")], key=os.path.getsize, reverse=True)
            if not files:
                self._upd(job, "<b>❌ Không tìm thấy file sau khi tải.</b>", reply_markup={"inline_keyboard": []})
                return
            fp, fname = files[0], os.path.basename(files[0])
            sz = os.path.getsize(fp) / (1024 * 1024)
            if job.mode == "aria_save":
                self._save_to_device(job, fp, title=os.path.splitext(fname)[0])
                return
            ok, err = self._send_media_or_fallback(
                job, "document", fp,
                caption=f"<b>📦 {ui_mod.esc(fname)}</b> ({sz:.1f} MB)",
                title=os.path.splitext(fname)[0], is_doc=True,
                hist_mode="aria", hist_url=job.url,
            )
            if ok:
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self._upd(job, f"<b>❌ Gửi file lỗi:</b> {ui_mod.esc(err)}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_vault_put_job(self, job: DownloadJob) -> None:
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            tg_fid = job.extra.get("tg_file_id")
            if tg_fid:
                fname = str(job.extra.get("name") or f"vault_file{job.extra.get('tg_ext', '')}")
                fsize = int(job.extra.get("file_size") or 0)
                tg_kind = str(job.extra.get("tg_kind") or "document")
                if self._store_tg_direct_in_vault(job, tg_fid, fname, file_size=fsize, tg_kind=tg_kind):
                    self.tg.delete_message(job.chat_id, job.msg_id)
                return
            # Từ URL web
            _, fmt_args = build_ytdlp_format("best")
            cmd = [
                "yt-dlp", "--no-playlist", "--newline", "--no-warnings", "--write-info-json",
                "--progress-template", "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                "--print", "after_move:FILE|%(filepath)s",
                *build_ytdlp_runtime_args(), *self._cookies_args(), *self._ffmpeg_args(), *tools_mod.build_turbo_ytdlp_args(self.cfg), *fmt_args,
                "-o", os.path.join(job_dir, "%(title).60s.%(ext)s"), job.url,
            ]
            rc, fps, logs = self._run_ytdlp_with_progress(job, cmd, "♾️ Tải để cất Vault")
            if job.cancelled or rc != 0 or not fps:
                if not job.cancelled:
                    errs = [l for l in logs if "ERROR:" in l] or logs[-2:]
                    em = "\n".join(errs)[-350:]
                    hint = build_ytdlp_error_hint(job.url, em, bool(self._cookies_args()))
                    err_part = f"\n{ui_mod.code(em)}" if em else ""
                    self._upd(job, f"<b>❌ Không tải được link để cất vào Vault.</b>{err_part}{hint}", reply_markup={"inline_keyboard": []})
                return
            self._store_file_in_vault(job, fps[-1], os.path.basename(fps[-1]))
            self.tg.delete_message(job.chat_id, job.msg_id)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_vault_get_job(self, job: DownloadJob) -> None:
        if self.db is None:
            return
        vid = int(job.extra.get("vid") or 0)
        entry = self.db.get_vault_file(vid, chat_id=job.chat_id)
        if not entry:
            self._upd(job, "<b>❌ Không tìm thấy file Vault.</b>", reply_markup={"inline_keyboard": []})
            return
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            chunks_ids = entry.get("chunks") or []
            direct_kind = parse_vault_direct_kind(entry.get("sha256") or "")
            if direct_kind and chunks_ids:
                vault_dir = os.path.join(self.cfg["SAVE_DIR"], "Vault")
                os.makedirs(vault_dir, exist_ok=True)
                dest = os.path.join(vault_dir, sanitize_filename(entry["name"]))
                self._upd(job, f"<b>📥 Đang tải {ui_mod.esc(entry['name'])} từ Vault về VPS...</b>", reply_markup=self._cancel_markup(job.job_id))
                ok, err = self.tg.download_tg_file(chunks_ids[0], dest)
                if ok:
                    sz = os.path.getsize(dest) / (1024 * 1024)
                    self._upd(job, f"<b>✅ Đã tải từ Vault về VPS ({sz:.1f} MB)!</b>\n📂 {ui_mod.code(dest)}", reply_markup={"inline_keyboard": []})
                elif self.tg.is_too_large_error(err):
                    cap = f"♾️ <b>VAULT #{vid}:</b> {ui_mod.esc(entry['name'])}"
                    ok_s, err_s, _ = self.tg.send_by_file_id(job.chat_id, direct_kind, chunks_ids[0], caption=cap)
                    if not ok_s and direct_kind != "document":
                        ok_s, err_s, _ = self.tg.send_by_file_id(job.chat_id, "document", chunks_ids[0], caption=cap)
                    if ok_s:
                        self._upd(
                            job,
                            "<b>⚠️ File vượt giới hạn tải xuống 20 MB của Telegram Bot API công khai</b> "
                            "(cần Local Bot API <code>TELEGRAM_API_BASE</code> để lưu xuống ổ VPS).\n"
                            "📤 Bot đã <b>gửi lại thẳng file gốc vào chat</b> giúp bạn!",
                            reply_markup={"inline_keyboard": []},
                        )
                    else:
                        self._upd(job, f"<b>❌ Không tải được về VPS và gửi lại chat cũng lỗi:</b> {ui_mod.esc(err_s)}", reply_markup={"inline_keyboard": []})
                else:
                    self._upd(job, f"<b>❌ Tải từ Vault thất bại:</b> {self._format_tg_download_err(err)}", reply_markup={"inline_keyboard": []})
                return
            part_paths = []
            for idx, fid in enumerate(chunks_ids, 1):
                self._upd(job, f"<b>📥 Đang tải mảnh {idx}/{len(chunks_ids)} từ Vault...</b>", reply_markup=self._cancel_markup(job.job_id))
                pp = os.path.join(job_dir, f"part_{idx:03d}")
                ok, err = self.tg.download_tg_file(fid, pp)
                if not ok:
                    self._upd(job, f"<b>❌ Tải mảnh {idx} thất bại:</b> {self._format_tg_download_err(err)}", reply_markup={"inline_keyboard": []})
                    return
                part_paths.append(pp)
            vault_dir = os.path.join(self.cfg["SAVE_DIR"], "Vault")
            dest = os.path.join(vault_dir, sanitize_filename(entry["name"]))
            ok, msg = studio_mod.reassemble_vault_file(part_paths, dest, entry["sha256"])
            if not ok:
                self._upd(job, f"<b>❌ Ghép file Vault lỗi:</b> {ui_mod.esc(msg)}", reply_markup={"inline_keyboard": []})
                return
            sz = os.path.getsize(dest) / (1024 * 1024)
            self._upd(job, f"<b>✅ Khôi phục Vault thành công ({sz:.1f} MB)!</b>\n🔐 SHA-256 khớp 100%\n📂 {ui_mod.code(dest)}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_audio_fx_job(self, job: DownloadJob) -> None:
        if not has_working_ffmpeg():
            self._upd(job, "<b>❌ Hiệu ứng âm thanh cần ffmpeg hoạt động.</b>", reply_markup={"inline_keyboard": []})
            return
        fx_key = job.mode.replace("fx_", "", 1)
        fx_label, af_filter = tools_mod.AUDIO_FX_PRESETS.get(fx_key, tools_mod.AUDIO_FX_PRESETS["bass"])
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            src_fp = None
            title = str(job.extra.get("title") or "").strip()
            tg_fid = job.extra.get("tg_file_id")
            if tg_fid:
                src_fp = os.path.join(job_dir, f"tg_in{job.extra.get('tg_ext', '.mp3')}")
                ok, err = self.tg.download_tg_file(tg_fid, src_fp)
                if not ok:
                    self._upd(job, f"<b>❌ Tải file từ chat lỗi:</b> {self._format_tg_download_err(err)}", reply_markup={"inline_keyboard": []})
                    return
            else:
                dl_url = job.url
                if tools_mod.is_spotify_track_url(dl_url):
                    sp = tools_mod.resolve_spotify_track(dl_url)
                    if not sp:
                        self._upd(job, "<b>❌ Không đọc được link Spotify.</b>", reply_markup={"inline_keyboard": []})
                        return
                    dl_url = f"ytsearch1:{sp['query']}"
                    title = sp["title"] or title
                cmd = [
                    "yt-dlp", "--no-playlist", "--newline", "--no-warnings", "--write-info-json", "--write-thumbnail",
                    "-f", "ba[ext=m4a]/ba/b",
                    "--progress-template", "download:PROG|%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_estimate_str)s",
                    "--print", "after_move:FILE|%(filepath)s",
                    *build_ytdlp_runtime_args(), *self._cookies_args(), *self._ffmpeg_args(),
                    "-o", os.path.join(job_dir, "fx_src.%(ext)s"), dl_url,
                ]
                rc, fps, _ = self._run_ytdlp_with_progress(job, cmd, f"⏳ {fx_label}")
                if job.cancelled or rc != 0 or not fps:
                    return
                src_fp = fps[-1]
                title = str(read_ytdlp_metadata(job_dir, src_fp).get("title") or title).strip()
            self._upd(job, f"<b>🎛 Đang xử lý {ui_mod.esc(fx_label)}...</b>", reply_markup=self._cancel_markup(job.job_id))
            out_mp3 = os.path.join(job_dir, f"{sanitize_filename(title or 'audio')}_{fx_key}.mp3")
            ff_cmd = ["ffmpeg", "-y", "-v", "error"]
            if fx_key == "ringtone":
                st = int(job.extra.get("start") or 0)
                ln = max(5, min(45, int(job.extra.get("end") or (st + 30)) - st))
                af_filter = f"afade=t=in:st=0:d=1.5,afade=t=out:st={max(0.0, ln - 2.0):.1f}:d=2.0,alimiter=limit=0.95"
                ff_cmd.extend(["-ss", str(st), "-t", str(ln)])
            ff_cmd.extend(["-i", src_fp, "-vn", "-af", af_filter, "-acodec", "libmp3lame", "-q:a", "2", out_mp3])
            subprocess.run(ff_cmd, capture_output=True, text=True, timeout=300, check=True)
            sz = os.path.getsize(out_mp3) / (1024 * 1024)
            dur = probe_media_info(out_mp3).get("duration")
            ok, err = self._send_media_or_fallback(
                job, "audio", out_mp3,
                caption=f"<b>{ui_mod.esc(fx_label)}</b>\n📌 {ui_mod.esc(title[:120])} • {sz:.1f} MB",
                title=f"{title} [{fx_key.upper()}]", duration=dur,
                thumb_path=prepare_thumbnail(job_dir, src_fp), is_audio=True,
                hist_mode=job.mode, hist_url=job.url,
            )
            if ok:
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self._upd(job, f"<b>❌ Gửi audio lỗi:</b> {ui_mod.esc(err)}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_tg_media_job(self, job: DownloadJob) -> None:
        tg_fid = job.extra.get("tg_file_id")
        if not tg_fid:
            return
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            ext = job.extra.get("tg_ext") or ".mp4"
            base = sanitize_filename(str(job.extra.get("title") or "media"))
            in_p = os.path.join(job_dir, f"in{ext}")
            self._upd(job, "<b>📥 Đang tải file từ chat...</b>", reply_markup=self._cancel_markup(job.job_id))
            ok, err = self.tg.download_tg_file(tg_fid, in_p)
            if not ok:
                self._upd(job, f"<b>❌ Tải file lỗi:</b> {self._format_tg_download_err(err)}", reply_markup={"inline_keyboard": []})
                return
            m = job.mode
            if m == "tg_stk_img":
                out_w = os.path.join(job_dir, "stk.webp")
                ok_s, err_s = studio_mod.image_to_sticker_webp(in_p, out_w)
                if not ok_s:
                    self._upd(job, f"<b>❌ {ui_mod.esc(err_s)}</b>", reply_markup={"inline_keyboard": []})
                    return
                ok_t, err_t = self.tg.send_sticker(job.chat_id, out_w)
                if ok_t:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi sticker lỗi:</b> {ui_mod.esc(err_t)}", reply_markup={"inline_keyboard": []})
                return
            if m == "tg_stk_vid":
                out_wm = os.path.join(job_dir, "stk.webm")
                ok_s, err_s = studio_mod.video_to_sticker_webm(in_p, out_wm)
                if not ok_s:
                    self._upd(job, f"<b>❌ {ui_mod.esc(err_s)}</b>", reply_markup={"inline_keyboard": []})
                    return
                ok_t, err_t = self.tg.send_sticker(job.chat_id, out_wm)
                if ok_t:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi sticker lỗi:</b> {ui_mod.esc(err_t)}", reply_markup={"inline_keyboard": []})
                return
            if not has_working_ffmpeg():
                self._upd(job, "<b>❌ Cần ffmpeg hoạt động.</b>", reply_markup={"inline_keyboard": []})
                return
            if m == "tg_tomp3":
                out_p = os.path.join(job_dir, f"{base}.mp3")
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", in_p, "-vn", "-acodec", "libmp3lame", "-q:a", "2", out_p], check=True, timeout=240)
                ok_d, err_d = self._send_media_or_fallback(
                    job, "audio", out_p, caption="<b>🎵 Đã tách MP3</b>",
                    title=base, duration=probe_media_info(out_p).get("duration"), is_audio=True,
                )
                if ok_d:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi audio lỗi:</b> {ui_mod.esc(err_d)}", reply_markup={"inline_keyboard": []})
                return
            if m == "tg_togif":
                out_p = os.path.join(job_dir, f"{base}.mp4")
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-t", "15", "-i", in_p, "-an", "-vf", "scale='min(480,iw)':-2:flags=lanczos,fps=15", "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_p], check=True, timeout=240)
                pr = probe_media_info(out_p)
                ok_d, err_d = self._send_media_or_fallback(
                    job, "animation", out_p, caption="<b>🎞 GIF lặp</b>",
                    title=base, width=pr.get("width"), height=pr.get("height"), duration=pr.get("duration"),
                )
                if ok_d:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi GIF lỗi:</b> {ui_mod.esc(err_d)}", reply_markup={"inline_keyboard": []})
                return
            if m == "tg_compress":
                orig_mb = os.path.getsize(in_p) / (1024 * 1024)
                out_p = os.path.join(job_dir, f"{base}_compressed.mp4")
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", in_p, "-vf", "scale='min(720,iw)':-2", "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", out_p], check=True, timeout=360)
                new_mb = os.path.getsize(out_p) / (1024 * 1024)
                pr = probe_media_info(out_p)
                ok_d, err_d = self._send_media_or_fallback(
                    job, "video", out_p, caption=f"<b>📉 Đã nén:</b> {orig_mb:.1f} MB → {new_mb:.1f} MB",
                    title=base, width=pr.get("width"), height=pr.get("height"), duration=pr.get("duration"),
                )
                if ok_d:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi video lỗi:</b> {ui_mod.esc(err_d)}", reply_markup={"inline_keyboard": []})
                return
            if m in ("tg_speed", "tg_rotate", "tg_mute"):
                op = m.replace("tg_", "")
                param = str(job.extra.get("param") or ("1.5" if op == "speed" else "90"))
                out_p = os.path.join(job_dir, f"{base}_{op}.mp4")
                ok_x, err_x = studio_mod.transform_video(in_p, out_p, op, param)
                if not ok_x:
                    self._upd(job, f"<b>❌ {ui_mod.esc(err_x)}</b>", reply_markup={"inline_keyboard": []})
                    return
                pr = probe_media_info(out_p)
                ok_d, err_d = self._send_media_or_fallback(
                    job, "video", out_p, caption=f"<b>✅ {ui_mod.esc(MODE_LABELS[m])} ({ui_mod.esc(param)})</b>",
                    title=base, width=pr.get("width"), height=pr.get("height"), duration=pr.get("duration"),
                )
                if ok_d:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi video lỗi:</b> {ui_mod.esc(err_d)}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_doc_job(self, job: DownloadJob) -> None:
        tg_fid = job.extra.get("tg_file_id")
        if not tg_fid:
            return
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            fname = str(job.extra.get("name") or "document.pdf")
            if job.mode == "doc_vlt":
                fsize = int(job.extra.get("file_size") or 0)
                tg_kind = str(job.extra.get("tg_kind") or "document")
                if self._store_tg_direct_in_vault(job, tg_fid, fname, file_size=fsize, tg_kind=tg_kind):
                    self.tg.delete_message(job.chat_id, job.msg_id)
                return
            ext = os.path.splitext(fname)[1].lower() or ".pdf"
            base = sanitize_filename(os.path.splitext(fname)[0])
            in_fp = os.path.join(job_dir, f"{base}{ext}")
            self._upd(job, f"<b>📥 Đang tải {ui_mod.esc(fname)}...</b>", reply_markup=self._cancel_markup(job.job_id))
            ok, err = self.tg.download_tg_file(tg_fid, in_fp)
            if not ok:
                self._upd(job, f"<b>❌ Tải file lỗi:</b> {self._format_tg_download_err(err)}", reply_markup={"inline_keyboard": []})
                return

            m = job.mode
            if m == "doc_sav":
                self._save_to_device(job, in_fp, title=base, is_doc=True)
                return
            if m == "doc_cmp":
                out_pdf = os.path.join(job_dir, f"{base}_compressed.pdf")
                ok_c, err_c = studio_mod.compress_pdf(in_fp, out_pdf)
                if not ok_c:
                    self._upd(job, f"<b>❌ {ui_mod.esc(err_c)}</b>", reply_markup={"inline_keyboard": []})
                    return
                o_mb = os.path.getsize(in_fp) / (1024 * 1024)
                n_mb = os.path.getsize(out_pdf) / (1024 * 1024)
                ok_d, err_d = self._send_media_or_fallback(
                    job, "document", out_pdf, caption=f"<b>🗜 PDF nén:</b> {o_mb:.2f} MB → {n_mb:.2f} MB",
                    title=f"{base}_compressed", is_doc=True,
                )
                if ok_d:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi tài liệu lỗi:</b> {ui_mod.esc(err_d)}", reply_markup={"inline_keyboard": []})
                return
            if m == "doc_spl":
                rng = str(job.extra.get("range") or "1-3")
                out_pdf = os.path.join(job_dir, f"{base}_pages.pdf")
                ok_s, msg_s = studio_mod.split_pdf_pages(in_fp, rng, out_pdf)
                if not ok_s:
                    self._upd(job, f"<b>❌ {ui_mod.esc(msg_s)}</b>", reply_markup={"inline_keyboard": []})
                    return
                ok_d, err_d = self._send_media_or_fallback(
                    job, "document", out_pdf, caption=f"<b>✂️ {ui_mod.esc(msg_s)}</b>",
                    title=f"{base}_pages", is_doc=True,
                )
                if ok_d:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi tài liệu lỗi:</b> {ui_mod.esc(err_d)}", reply_markup={"inline_keyboard": []})
                return

            ok_t, text = studio_mod.extract_document_text(in_fp)
            if not ok_t:
                self._upd(job, f"<b>❌ {ui_mod.esc(text)}</b>", reply_markup={"inline_keyboard": []})
                return
            if m == "doc_txt":
                tp = os.path.join(job_dir, f"{base}.txt")
                open(tp, "w", encoding="utf-8").write(text + "\n")
                ok_d, err_d = self._send_media_or_fallback(
                    job, "document", tp, caption=f"<b>📄 Đã tách chữ</b> ({len(text):,} ký tự)",
                    title=base, is_doc=True,
                )
                if ok_d:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi file lỗi:</b> {ui_mod.esc(err_d)}", reply_markup={"inline_keyboard": []})
                return
            if m == "doc_tr":
                self._upd(job, "<b>🌐 Đang dịch tài liệu...</b>")
                tl = str(job.extra.get("lang") or "vi")
                ok_tr, res_tr = studio_mod.translate_text(text, target_lang=tl)
                if not ok_tr:
                    self._upd(job, f"<b>❌ {ui_mod.esc(res_tr)}</b>")
                    return
                tp = os.path.join(job_dir, f"{base}_{tl}.txt")
                open(tp, "w", encoding="utf-8").write(res_tr + "\n")
                ok_d, err_d = self._send_media_or_fallback(
                    job, "document", tp, caption=f"<b>🌐 Bản dịch ({tl.upper()})</b>",
                    title=f"{base}_{tl}", is_doc=True,
                )
                if ok_d:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi file lỗi:</b> {ui_mod.esc(err_d)}", reply_markup={"inline_keyboard": []})
                return
            if m == "doc_ai":
                self._upd(job, "<b>🤖 AI đang tóm tắt tài liệu...</b>")
                ok_a, res_a = ai_mod.summarize_content(self.cfg, fname, text)
                if not ok_a:
                    self._upd(job, f"<b>❌ {ui_mod.esc(res_a)}</b>")
                    return
                self._upd(job, f"<b>🤖 TÓM TẮT: {ui_mod.esc(fname)}</b>\n" + ui_mod.expandable_quote(res_a))
                return
            if m == "doc_pod":
                self._upd(job, "<b>🎧 Đang chuyển tài liệu thành Podcast MP3...</b>", reply_markup=self._cancel_markup(job.job_id))
                out_mp3 = os.path.join(job_dir, f"{base}_podcast.mp3")
                ok_p, eng = studio_mod.text_to_podcast_mp3(text, out_mp3, self.cfg.get("TTS_VOICE", "vi-VN-HoaiMyNeural"), job_dir, tools_mod.synthesize_tts_mp3)
                if not ok_p:
                    self._upd(job, f"<b>❌ {ui_mod.esc(eng)}</b>", reply_markup={"inline_keyboard": []})
                    return
                ok_d, err_d = self._send_media_or_fallback(
                    job, "audio", out_mp3,
                    caption=f"<b>🎧 Podcast ôn bài:</b> {ui_mod.esc(base)}\n🎙 {ui_mod.esc(eng)}",
                    title=f"Podcast - {base}", duration=probe_media_info(out_mp3).get("duration"),
                    is_audio=True,
                )
                if ok_d:
                    self.tg.delete_message(job.chat_id, job.msg_id)
                else:
                    self._upd(job, f"<b>❌ Gửi audio lỗi:</b> {ui_mod.esc(err_d)}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_ai_video_summary(self, job: DownloadJob) -> None:
        if not ai_mod.has_ai(self.cfg):
            self._upd(job, "<b>🤖 Chưa cắm AI key!</b>\nDùng <code>/setai gemini KEY</code> hoặc <code>/setai groq KEY</code>.", reply_markup={"inline_keyboard": []})
            return
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            self._upd(job, "<b>🤖 Đang lấy phụ đề video để tóm tắt...</b>", reply_markup=self._cancel_markup(job.job_id))
            cmd = ["yt-dlp", "--no-playlist", "--skip-download", "--write-subs", "--write-auto-subs", "--write-info-json", "--sub-langs", "vi,vi-orig,en,en-orig", *build_ytdlp_runtime_args(), *self._cookies_args(), "-o", os.path.join(job_dir, "vid.%(ext)s"), job.url]
            subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            subs = sorted(os.path.join(job_dir, f) for f in os.listdir(job_dir) if f.lower().endswith((".srt", ".vtt")))
            meta = read_ytdlp_metadata(job_dir, os.path.join(job_dir, "vid.mp4"))
            title = str(meta.get("title") or job.url)
            content = srt_to_plain_text(open(subs[0], "r", encoding="utf-8", errors="ignore").read()) if subs else str(meta.get("description") or "")
            if not content:
                self._upd(job, "<b>❌ Video không có phụ đề hoặc mô tả để AI tóm tắt.</b>", reply_markup={"inline_keyboard": []})
                return
            ok, res = ai_mod.summarize_content(self.cfg, title, content)
            if not ok:
                self._upd(job, f"<b>❌ {ui_mod.esc(res)}</b>", reply_markup={"inline_keyboard": []})
                return
            self._upd(job, f"<b>🤖 TÓM TẮT VIDEO:</b> {ui_mod.esc(title[:90])}\n" + ui_mod.expandable_quote(res), reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_ai_transcribe(self, job: DownloadJob) -> None:
        if not ai_mod.has_ai(self.cfg):
            self._upd(job, "<b>🤖 Cần key AI để chép lời:</b> <code>/setai groq KEY</code>", reply_markup={"inline_keyboard": []})
            return
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            in_p = os.path.join(job_dir, f"stt{job.extra.get('tg_ext', '.ogg')}")
            self._upd(job, "<b>🎙 AI đang nghe &amp; chép lời...</b>", reply_markup=self._cancel_markup(job.job_id))
            ok, err = self.tg.download_tg_file(job.extra["tg_file_id"], in_p)
            if not ok:
                self._upd(job, f"<b>❌ Tải audio lỗi:</b> {self._format_tg_download_err(err)}", reply_markup={"inline_keyboard": []})
                return
            ok_t, text = ai_mod.transcribe_audio(self.cfg, in_p)
            if not ok_t:
                self._upd(job, f"<b>❌ {ui_mod.esc(text)}</b>", reply_markup={"inline_keyboard": []})
                return
            self._upd(job, f"<b>🎙 BẢN CHÉP LỜI AI</b>\n" + ui_mod.expandable_quote(text), reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _run_jukebox_mix(self, job: DownloadJob) -> None:
        if self.db is None:
            return
        tracks = self.db.list_jukebox(job.chat_id, limit=6)
        if len(tracks) < 2:
            self._upd(job, "<b>🎧 Cần ít nhất 2 bài trong Jukebox để ghép Mixtape.</b>", reply_markup={"inline_keyboard": []})
            return
        job_dir = os.path.join(self.cfg["TMP_DIR_ABS"], f"job_{job.job_id}")
        os.makedirs(job_dir, exist_ok=True)
        try:
            paths = []
            for idx, tr in enumerate(tracks, 1):
                if tr.get("local_path") and os.path.exists(tr["local_path"]):
                    paths.append(tr["local_path"])
                    continue
                self._upd(job, f"<b>🎧 Đang tải bài {idx}/{len(tracks)}:</b> {ui_mod.esc(tr['title'][:35])}", reply_markup=self._cancel_markup(job.job_id))
                out_t = os.path.join(job_dir, f"jk_{idx}.%(ext)s")
                _, fmt_args = build_ytdlp_format("mp3")
                r = subprocess.run(["yt-dlp", "--no-playlist", "--no-warnings", *build_ytdlp_runtime_args(), *self._cookies_args(), *self._ffmpeg_args(), *fmt_args, "-o", out_t, "--print", "after_move:filepath", tr["source_url"]], capture_output=True, text=True, timeout=180)
                fp = (r.stdout or "").strip().splitlines()[-1] if r.returncode == 0 and (r.stdout or "").strip() else ""
                if fp and os.path.exists(fp):
                    paths.append(fp)
            if len(paths) < 2:
                self._upd(job, "<b>❌ Không tải đủ bài để ghép Mixtape.</b>", reply_markup={"inline_keyboard": []})
                return
            self._upd(job, f"<b>🎛 Đang trộn Crossfade {len(paths)} bài...</b>")
            out_mix = os.path.join(job_dir, "mixtape.mp3")
            ok_m, note = studio_mod.build_mixtape(paths, out_mix)
            if not ok_m:
                self._upd(job, f"<b>❌ {ui_mod.esc(note)}</b>", reply_markup={"inline_keyboard": []})
                return
            ok_d, err_d = self._send_media_or_fallback(
                job, "audio", out_mix,
                caption=f"<b>🎧 Jukebox Mixtape</b>\n{ui_mod.esc(note)}",
                title="Jukebox Mixtape", duration=probe_media_info(out_mix).get("duration"),
                is_audio=True, hist_mode="jk_mix", hist_url="jukebox://mix",
            )
            if ok_d:
                self.tg.delete_message(job.chat_id, job.msg_id)
            else:
                self._upd(job, f"<b>❌ Gửi Mixtape lỗi:</b> {ui_mod.esc(err_d)}", reply_markup={"inline_keyboard": []})
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)


# ============================ HELPER WRAPPERS ============================

def build_format_keyboard(key: str, url: str) -> dict:
    _, kb = ui_mod.render_link_preview(None, url, key, tab="dl")
    return kb


def build_fx_keyboard(key: str) -> dict:
    _, kb = ui_mod.render_link_preview(None, "https://youtu.be/x", key, tab="fx")
    return kb


def is_allowed(chat_id: int, cfg: Dict[str, Any]) -> bool:
    return not cfg["ALLOWED_IDS"] or chat_id in cfg["ALLOWED_IDS"]


def is_admin(chat_id: int, cfg: Dict[str, Any]) -> bool:
    if cfg["ADMIN_IDS"]:
        return chat_id in cfg["ADMIN_IDS"]
    return (chat_id in cfg["ALLOWED_IDS"]) if cfg["ALLOWED_IDS"] else True


def extract_tg_image(msg: dict, check_reply: bool = True) -> Optional[Tuple[str, int, str]]:
    targets = [msg] + ([msg["reply_to_message"]] if check_reply and isinstance(msg.get("reply_to_message"), dict) else [])
    for m in targets:
        if isinstance(m.get("photo"), list) and m["photo"]:
            best = m["photo"][-1]
            return best["file_id"], int(best.get("file_size") or 0), ".jpg"
        doc = m.get("document")
        if isinstance(doc, dict):
            mime, fn = (doc.get("mime_type") or "").lower(), (doc.get("file_name") or "").lower()
            if mime.startswith("image/") or fn.endswith((".jpg", ".jpeg", ".png", ".webp", ".bmp")):
                return doc["file_id"], int(doc.get("file_size") or 0), os.path.splitext(fn)[1] or ".jpg"
    return None


def extract_tg_media(msg: dict, check_reply: bool = True) -> Optional[Dict[str, Any]]:
    targets = [msg] + ([msg["reply_to_message"]] if check_reply and isinstance(msg.get("reply_to_message"), dict) else [])
    for m in targets:
        for field, is_vid, def_ext in (("video", True, ".mp4"), ("video_note", True, ".mp4"), ("animation", True, ".mp4"), ("audio", False, ".mp3"), ("voice", False, ".ogg")):
            obj = m.get(field)
            if isinstance(obj, dict):
                fn = obj.get("file_name") or obj.get("title") or f"{field}{def_ext}"
                return {"file_id": obj["file_id"], "file_size": int(obj.get("file_size") or 0), "ext": os.path.splitext(fn)[1] or def_ext, "title": obj.get("title") or os.path.splitext(fn)[0], "is_video": is_vid, "kind": field}
        doc = m.get("document")
        if isinstance(doc, dict):
            mime, fn = (doc.get("mime_type") or "").lower(), (doc.get("file_name") or "")
            low = fn.lower()
            if low == "cookies.txt":
                continue
            if mime.startswith("video/") or low.endswith((".mp4", ".mkv", ".mov", ".webm", ".avi")):
                return {"file_id": doc["file_id"], "file_size": int(doc.get("file_size") or 0), "ext": os.path.splitext(fn)[1] or ".mp4", "title": os.path.splitext(fn)[0] or "video", "is_video": True, "kind": "document"}
            if mime.startswith("audio/") or low.endswith((".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus")):
                return {"file_id": doc["file_id"], "file_size": int(doc.get("file_size") or 0), "ext": os.path.splitext(fn)[1] or ".mp3", "title": os.path.splitext(fn)[0] or "audio", "is_video": False, "kind": "document"}
    return None


def extract_tg_doc(msg: dict, check_reply: bool = True) -> Optional[Dict[str, Any]]:
    targets = [msg] + ([msg["reply_to_message"]] if check_reply and isinstance(msg.get("reply_to_message"), dict) else [])
    for m in targets:
        doc = m.get("document")
        if isinstance(doc, dict):
            fn = doc.get("file_name") or "file"
            low = fn.lower()
            if low == "cookies.txt":
                continue
            if low.endswith((".pdf", ".docx", ".txt", ".md")):
                return {"file_id": doc["file_id"], "file_size": int(doc.get("file_size") or 0), "name": fn, "is_pdf": low.endswith(".pdf"), "is_txt": low.endswith(".txt"), "kind": "document"}
    return None


def extract_any_tg_vault_item(msg: dict, check_reply: bool = True) -> Optional[Dict[str, Any]]:
    targets = [msg] + ([msg["reply_to_message"]] if check_reply and isinstance(msg.get("reply_to_message"), dict) else [])
    for m in targets:
        for field, def_ext in (("video", ".mp4"), ("video_note", ".mp4"), ("animation", ".mp4"), ("audio", ".mp3"), ("voice", ".ogg")):
            obj = m.get(field)
            if isinstance(obj, dict) and obj.get("file_id"):
                fn = obj.get("file_name") or obj.get("title") or f"{field}_{int(time.time())}{def_ext}"
                return {
                    "file_id": obj["file_id"],
                    "file_size": int(obj.get("file_size") or 0),
                    "tg_kind": field,
                    "name": str(fn),
                }
        doc = m.get("document")
        if isinstance(doc, dict) and doc.get("file_id"):
            fn = str(doc.get("file_name") or f"document_{int(time.time())}")
            if fn.lower() == "cookies.txt":
                continue
            return {
                "file_id": doc["file_id"],
                "file_size": int(doc.get("file_size") or 0),
                "tg_kind": "document",
                "name": fn,
            }
        if isinstance(m.get("photo"), list) and m["photo"]:
            best = m["photo"][-1]
            if best.get("file_id"):
                return {
                    "file_id": best["file_id"],
                    "file_size": int(best.get("file_size") or 0),
                    "tg_kind": "photo",
                    "name": f"photo_{int(time.time())}.jpg",
                }
    return None


def parse_clip_args(text: str) -> Tuple[Optional[int], Optional[int], Optional[str]]:
    urls = extract_urls(text)
    times = []
    for tok in text.split()[1:]:
        if not tok.startswith(("http://", "https://")):
            sec = parse_timecode(tok)
            if sec is not None:
                times.append(sec)
                if len(times) == 2:
                    break
    return (times[0], times[1], urls[0] if urls else None) if len(times) == 2 else (None, None, urls[0] if urls else None)


def fetch_link_preview_meta(cfg: Dict[str, Any], url: str) -> Optional[Dict[str, Any]]:
    if tools_mod.is_spotify_track_url(url):
        sp = tools_mod.resolve_spotify_track(url)
        return {"title": sp["title"], "artist": sp["artist"], "thumbnail": sp.get("cover_url")} if sp else None
    cmd = ["yt-dlp", "--no-playlist", "--dump-single-json", "--no-warnings", "--skip-download", *build_ytdlp_runtime_args()]
    cp = cfg["COOKIES_ABS"]
    if os.path.exists(cp) and os.path.getsize(cp) > 0:
        cmd.extend(["--cookies", cp])
    cmd.append(url)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            return None
        d = json.loads(r.stdout or "{}")
        best_a, h_sz = 0, {}
        for f in d.get("formats") or []:
            sz = f.get("filesize") or f.get("filesize_approx") or 0
            if not sz:
                continue
            vc, ac, h = f.get("vcodec") or "none", f.get("acodec") or "none", f.get("height") or 0
            if vc == "none" and ac != "none":
                best_a = max(best_a, int(sz))
            elif vc != "none" and h:
                b = 1080 if h >= 1000 else (720 if h >= 680 else (480 if h >= 440 else 360))
                h_sz[b] = max(h_sz.get(b, 0), int(sz) + (0 if ac != "none" else best_a))
        sizes = [f"{h}p ~{h_sz[h]/(1024*1024):.0f}MB" for h in (1080, 720, 480) if h in h_sz]
        if best_a:
            sizes.append(f"Audio ~{best_a/(1024*1024):.0f}MB")
        return {
            "title": d.get("title") or "",
            "uploader": d.get("uploader") or d.get("channel") or "",
            "duration": d.get("duration"),
            "view_count": d.get("view_count"),
            "thumbnail": d.get("thumbnail") or "",
            "sizes": sizes,
        }
    except Exception:
        return None


def build_saved_files_view(cfg: Dict[str, Any], file_map: Dict[str, str],
                           map_lock: threading.Lock, next_key_fn, subdir: str = "ALL") -> Tuple[str, dict]:
    root = cfg["SAVE_DIR"]
    if not os.path.exists(root):
        return f"<b>📂 Thư mục</b> {ui_mod.code(root)} chưa có file nào.", {"inline_keyboard": []}
    entries = []
    scan_root = root if subdir == "ALL" else os.path.join(root, os.path.basename(subdir))
    if not os.path.isdir(scan_root):
        return f"<b>📂 Chưa có file trong</b> {ui_mod.code(subdir)}", {"inline_keyboard": [[{"text": "📁 Tất cả", "callback_data": "fdir:ALL"}]]}
    for r, _, fns in os.walk(scan_root):
        for fn in fns:
            fp = os.path.join(r, fn)
            try:
                st = os.stat(fp)
                entries.append((st.st_mtime, os.path.relpath(fp, root), fp, st.st_size))
            except OSError:
                pass
    if not entries:
        return f"<b>📂 Thư mục trống:</b> {ui_mod.code(subdir)}", {"inline_keyboard": [[{"text": "📁 Tất cả", "callback_data": "fdir:ALL"}]]}
    entries.sort(key=lambda x: x[0], reverse=True)
    tot_mb = sum(x[3] for x in entries) / (1024 * 1024)
    lines, rows = [], []
    for idx, (_, rel, path, sz) in enumerate(entries[:10], 1):
        mb = sz / (1024 * 1024)
        short = rel if len(rel) <= 40 else "..." + rel[-37:]
        lines.append(f"{idx}. {ui_mod.esc(short)} ({ui_mod.code(f'{mb:.1f} MB')})")
        with map_lock:
            k = next_key_fn()
            file_map[k] = path
            while len(file_map) > 120:
                file_map.pop(next(iter(file_map)))
        limit_mb = float(cfg.get("TG_LIMIT_MB") or 0.0)
        br = [{"text": f"📤 Gửi #{idx}", "callback_data": f"fsend:{k}"}] if (limit_mb <= 0 or mb <= limit_mb) else []
        br.append({"text": f"🗑 Xóa #{idx}", "callback_data": f"fdel:{k}"})
        rows.append(br)
    rows.append([{"text": "📁 Tất cả", "callback_data": "fdir:ALL"}, {"text": "🎬 YT", "callback_data": "fdir:YouTube"}, {"text": "📱 TT", "callback_data": "fdir:TikTok"}, {"text": "🎵 Aud", "callback_data": "fdir:Audio"}])
    rows.append([{"text": "🔄 Làm mới", "callback_data": f"fdir:{subdir}"}, {"text": "❌ Đóng", "callback_data": "dismiss:0"}])
    return f"<b>📂 FILE ĐÃ LƯU [{ui_mod.esc(subdir)}]</b> ({len(entries)} file • {tot_mb:.1f} MB)\n" + ui_mod.quote(lines), {"inline_keyboard": rows}


def build_history_view(chat_id: int, history: HistoryStore, pending: Dict[str, str],
                       pending_lock: threading.Lock, next_key_fn) -> Tuple[str, dict]:
    items = history.recent(chat_id, limit=10)
    if not items:
        return "<b>🕘 Chưa có lịch sử tải nào.</b>", {"inline_keyboard": []}
    lines, btns = [], []
    for idx, it in enumerate(items, 1):
        ts = datetime.fromtimestamp(it.get("ts", 0)).strftime("%d/%m %H:%M")
        lbl = MODE_LABELS.get(it.get("mode", ""), it.get("mode", ""))
        lines.append(f"{idx}. <b>{ui_mod.esc((it.get('title') or it.get('url', ''))[:48])}</b>\n   {lbl} ({ts})")
        if idx <= 5 and it.get("url"):
            with pending_lock:
                k = next_key_fn()
                pending[k] = it["url"]
            btns.append({"text": f"🔄 #{idx}", "callback_data": f"srch:{k}"})
    rows = ([btns] if btns else []) + [[{"text": "❌ Đóng", "callback_data": "dismiss:0"}]]
    return "<b>🕘 10 LƯỢT TẢI GẦN NHẤT</b>\n" + ui_mod.quote(lines), {"inline_keyboard": rows}


def build_vault_view(chat_id: int, db: db_mod.BotDB) -> Tuple[str, dict]:
    items = db.list_vault_files(chat_id, limit=15)
    if not items:
        return (
            "<b>♾️ KHO TELEGRAM VAULT TRỐNG</b>\n"
            + ui_mod.quote([
                "Bấm <b>♾️ Cất Vault</b> khi dán link hoặc gửi file (ảnh, video, audio, zip, PDF...) "
                "để lưu vĩnh viễn: <b>lưu thẳng file chat tới 2GB</b> (không cần tải về VPS) + "
                "<b>tự cắt mảnh 19MB</b> kèm SHA-256 cho link web."
            ]),
            {"inline_keyboard": []},
        )
    lines, rows = [], []
    for it in items:
        mb = (it.get("total_bytes") or 0) / (1024 * 1024)
        sz_str = f"{mb:.1f} MB" if (it.get("total_bytes") or 0) > 0 else "TG Cloud"
        direct_kind = parse_vault_direct_kind(it.get("sha256") or "")
        tag = f"TG {direct_kind}" if direct_kind else f"{it['chunk_count']} mảnh"
        lines.append(f"• <b>#{it['id']} {ui_mod.esc(it['name'][:40])}</b> — {ui_mod.code(sz_str)} ({tag})")
        if direct_kind:
            rows.append([
                {"text": f"📤 Gửi #{it['id']}", "callback_data": f"vsend:{it['id']}"},
                {"text": f"💾 VPS #{it['id']}", "callback_data": f"vget:{it['id']}"},
                {"text": f"🗑 #{it['id']}", "callback_data": f"vdel:{it['id']}"},
            ])
        else:
            rows.append([
                {"text": f"📥 VPS #{it['id']}", "callback_data": f"vget:{it['id']}"},
                {"text": f"📤 Mảnh #{it['id']}", "callback_data": f"vsend:{it['id']}"},
                {"text": f"🗑 #{it['id']}", "callback_data": f"vdel:{it['id']}"},
            ])
    rows.append([{"text": "❌ Đóng", "callback_data": "dismiss:0"}])
    return "<b>♾️ KHO LƯU TRỮ TELEGRAM VAULT</b>\n" + ui_mod.quote(lines), {"inline_keyboard": rows}


def build_jukebox_view(chat_id: int, db: db_mod.BotDB) -> Tuple[str, dict]:
    tracks = db.list_jukebox(chat_id, limit=20)
    if not tracks:
        return "<b>🎧 JUKEBOX TRỐNG</b>\n" + ui_mod.quote(["Dán link bài hát/Spotify rồi bấm <b>🎧 Lưu Jukebox</b> để thêm vào Playlist cá nhân!"]), {"inline_keyboard": []}
    lines, rows = [], []
    for idx, t in enumerate(tracks[:10], 1):
        lines.append(f"{idx}. <b>{ui_mod.esc(t['title'][:45])}</b>" + (f" — {ui_mod.esc(t['artist'])}" if t.get("artist") else ""))
        rows.append([{"text": f"▶️ #{idx}", "callback_data": f"jkplay:{t['id']}"}, {"text": f"🗑 #{idx}", "callback_data": f"jkdel:{t['id']}"}])
    rows.append([{"text": "🎛 Ghép Mixtape (Crossfade)", "callback_data": "ui:mixtape"}, {"text": "❌ Đóng", "callback_data": "dismiss:0"}])
    return "<b>🎧 JUKEBOX — PLAYLIST CÁ NHÂN</b>\n" + ui_mod.quote(lines), {"inline_keyboard": rows}


def _build_status_info(cfg: Dict[str, Any], dm: DownloadManager, scheduler: tools_mod.DownloadScheduler, started_at: float) -> Dict[str, Any]:
    run, qd = dm.get_stats()
    up = int(time.time() - started_at)
    h, rem = divmod(up, 3600)
    m, s = divmod(rem, 60)
    rp, rt = _ram_pct_and_text()
    dp, dt = _disk_pct_and_text()
    limit_mb = float(cfg.get("TG_LIMIT_MB") or 0.0)
    limit_txt = "Không giới hạn" if limit_mb <= 0 else f"{limit_mb:g} MB"
    return {
        "uptime": f"{h}h {m}m {s}s",
        "running": run, "max_conc": cfg["MAX_CONCURRENT"], "queued": qd, "sched": scheduler.count_all(),
        "cpu_load": tools_mod.get_cpu_load_info(),
        "ram_bar": ui_mod.bar(rp, 8), "ram_txt": rt,
        "disk_bar": ui_mod.bar(dp, 8), "disk_txt": dt,
        "ytdlp": get_tool_version(["yt-dlp", "--version"]) or "chưa cài",
        "ffmpeg": get_ffmpeg_diag(),
        "turbo": "BẬT (4x)" if cfg.get("USE_ARIA2", True) else "TẮT",
        "sponsor": "BẬT" if cfg.get("SPONSORBLOCK") else "TẮT",
        "tg_limit": limit_txt,
        "cookies": "Có" if (os.path.exists(cfg["COOKIES_ABS"]) and os.path.getsize(cfg["COOKIES_ABS"]) > 0) else "Không",
        "ai": ai_mod.ai_status_label(cfg),
        "lock": f"🔒 {len(cfg['ALLOWED_IDS'])} ID" if cfg["ALLOWED_IDS"] else "🔓 Mở",
    }


def _build_dash_ctx(cfg: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "locked": bool(cfg["ALLOWED_IDS"]),
        "ai_label": ai_mod.ai_status_label(cfg),
        "city": cfg.get("CITY", "Hà Nội"),
        "toggles": {
            "turbo": cfg.get("USE_ARIA2", True),
            "sponsor": cfg.get("SPONSORBLOCK", False),
            "preview": cfg.get("LINK_PREVIEW", True),
            "ai_chat": cfg.get("AI_CHAT_MODE", False),
            "briefing": cfg.get("MORNING_BRIEFING", False),
        },
    }


def run_update_tools(tg: TelegramClient, chat_id: int) -> None:
    mid = tg.send_text(chat_id, "<b>🔄 Đang cập nhật thư viện Python...</b>")
    old_v = get_tool_version(["yt-dlp", "--version"]) or "?"
    req_path = os.path.join(ROOT_DIR, "requirements.txt")
    if os.path.isfile(req_path):
        cmd = [sys.executable, "-m", "pip", "install", "--no-cache-dir", "-U", "-r", req_path]
        pkg_label = "requirements.txt"
    else:
        cmd = [sys.executable, "-m", "pip", "install", "--no-cache-dir", "-U", "yt-dlp[default]", "gallery-dl", "gtts", "segno", "pypdf", "python-docx"]
        pkg_label = "gallery-dl, gtts, segno, pypdf, python-docx"
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    new_v = get_tool_version(["yt-dlp", "--version"]) or "?"
    status = f"✅ yt-dlp: {old_v} → {new_v}\n✅ Đã cập nhật {pkg_label}" if r.returncode == 0 else f"❌ Lỗi:\n{(r.stderr or r.stdout)[-200:]}"
    tg.edit_text(chat_id, mid, f"<b>⬆️ KẾT QUẢ CẬP NHẬT</b>\n" + ui_mod.quote([ui_mod.esc(status)]))


# ============================ VÒNG LẶP CHÍNH v5 ============================

def main() -> None:
    trim_log_if_large(LOG_PATH)
    acquire_single_instance_lock(PID_PATH)
    cfg = load_config(CONFIG_PATH)
    if not cfg["TELE_TOKEN"] or cfg["TELE_TOKEN"] == "YOUR_BOT_TOKEN_HERE":
        print(f"❌ Thiếu TELE_TOKEN trong {CONFIG_PATH}!")
        sys.exit(1)

    cleanup_stale_tmp(cfg["TMP_DIR_ABS"])
    db = db_mod.BotDB(DB_PATH)
    db.migrate_legacy_json(HISTORY_PATH, SCHEDULE_PATH)
    tg = TelegramClient(cfg["TELE_TOKEN"], api_base=cfg["TELEGRAM_API_BASE"])
    history = HistoryStore(HISTORY_PATH, db=db)
    dm = DownloadManager(cfg, tg, history=history, db=db)
    scheduler = tools_mod.DownloadScheduler(
        enqueue_cb=lambda cid, u, m: dm.enqueue(cid, u, mode=m),
        notify_cb=lambda cid, txt: tg.send_text(cid, f"<b>⏰ HẸN GIỜ TẢI</b>\n{ui_mod.esc(txt)}"),
        db=db,
    )
    automation = remote_mod.AutomationEngine(
        cfg=cfg, db=db, tg=tg,
        briefing_fn=lambda cid: life_mod.build_morning_briefing_html(cfg, db, cid),
        tmp_dir=cfg["TMP_DIR_ABS"],
    )
    started_at = time.time()

    def _web_status():
        run, qd = dm.get_stats()
        _, rt = _ram_pct_and_text()
        _, dt = _disk_pct_and_text()
        return {"cpu_load": tools_mod.get_cpu_load_info(), "ram": rt, "disk": dt, "running": run, "queued": qd, "uptime": tools_mod._get_sys_uptime()}

    def _web_bot_action(name: str, action: str):
        if action == "start":
            return remote_mod.start_managed_bot(name)
        if action == "stop":
            return remote_mod.stop_managed_bot(name)
        return remote_mod.restart_managed_bot(name)

    def _web_enqueue(url: str, mode: str):
        adm = sorted(cfg["ADMIN_IDS"] or cfg["ALLOWED_IDS"])
        if adm:
            dm.enqueue(adm[0], url, mode=mode)

    web_srv = web_mod.WebControlServer(
        save_dir=cfg["SAVE_DIR"], port=cfg["WEB_PORT"], idle_timeout_sec=1800,
        callbacks={
            "status": _web_status,
            "expenses": lambda: db.expense_summary(sorted(cfg["ADMIN_IDS"] or cfg["ALLOWED_IDS"] or [0])[0], days=30),
            "bots": remote_mod.discover_python_bots,
            "bot_log": lambda n: remote_mod.read_bot_log_tail(n, lines=30),
            "bot_action": _web_bot_action,
            "enqueue_dl": _web_enqueue,
        },
    )

    pending: Dict[str, str] = {}
    meta_cache: Dict[str, Dict[str, Any]] = {}
    media_pending: Dict[str, Dict[str, Any]] = {}
    file_map: Dict[str, str] = {}
    awaiting_input: Dict[int, Dict[str, Any]] = {}
    pdf_queues: Dict[int, List[str]] = {}
    state_lock = threading.Lock()
    seq_box = [0]
    stop_flag = threading.Event()

    def next_key() -> str:
        seq_box[0] += 1
        return f"{int(time.time()) % 100000}_{seq_box[0]}"

    def store_pending(url: str, meta: Optional[Dict[str, Any]] = None) -> str:
        with state_lock:
            k = next_key()
            pending[k] = url
            if meta:
                meta_cache[k] = meta
            while len(pending) > 120:
                old = next(iter(pending))
                pending.pop(old, None)
                meta_cache.pop(old, None)
            return k

    def send_rich_link_card(chat_id: int, url: str) -> None:
        if not cfg.get("LINK_PREVIEW", True):
            k = store_pending(url)
            txt, kb = ui_mod.render_link_preview(None, url, k, tab="dl")
            tg.send_text(chat_id, txt, reply_markup=kb)
            return
        meta = fetch_link_preview_meta(cfg, url)
        k = store_pending(url, meta=meta)
        txt, kb = ui_mod.render_link_preview(meta, url, k, tab="dl")
        thumb = (meta or {}).get("thumbnail")
        if thumb and thumb.startswith("http"):
            mid = tg.send_photo(chat_id, thumb, caption=txt, reply_markup=kb)
            if mid:
                return
        tg.send_text(chat_id, txt, reply_markup=kb)

    def start_web_panel(chat_id: int, with_tunnel: bool) -> None:
        ok_a, err_h, kb_a = remote_mod.check_sensitive_access(chat_id, cfg)
        if not ok_a:
            tg.send_text(chat_id, err_h, reply_markup=kb_a)
            return
        mid = tg.send_text(chat_id, "<b>🌐 Đang khởi động Web Control Center...</b>" + (" (đang tạo Cloudflare Tunnel 4G...)" if with_tunnel else ""))
        ok, url = web_srv.start(with_tunnel=with_tunnel)
        if not ok:
            tg.edit_text(chat_id, mid, f"<b>❌ {ui_mod.esc(url)}</b>")
            return
        lines = [
            f"🌐 <b>URL trực tiếp:</b> {ui_mod.code(web_srv.lan_url)}",
            f"🌍 <b>Cloudflare Tunnel:</b> {ui_mod.code(web_srv.tunnel_url)}" if web_srv.tunnel_url else ("ℹ️ Chưa cài <code>cloudflared</code> (dùng URL trực tiếp)" if with_tunnel else "ℹ️ Chế độ truy cập trực tiếp (không tunnel)"),
            f"🔐 <b>Mã PIN (chạm copy):</b> {ui_mod.code(web_srv.pin)}",
            "⏱ Tự động tắt sau 30 phút không dùng.",
        ]
        kb = {"inline_keyboard": [[{"text": "🛑 Tắt Web Server", "callback_data": "web:stop"}]]}
        tg.edit_text(chat_id, mid, "<b>🚀 WEB CONTROL CENTER ĐÃ MỞ!</b>\n" + ui_mod.quote(lines), reply_markup=kb)
        # Gửi kèm QR để quét mở nhanh
        qr_fp = os.path.join(cfg["TMP_DIR_ABS"], f"webqr_{int(time.time())}.png")
        if tools_mod.generate_qr_image(url, qr_fp)[0]:
            tg.send_photo(chat_id, qr_fp, caption=f"🔳 Quét mở Web Panel • PIN: <code>{web_srv.pin}</code>")
            try:
                os.remove(qr_fp)
            except OSError:
                pass

    def execute_agent_actions(chat_id: int, actions: List[Dict[str, Any]]) -> None:
        for act in actions:
            a = act.get("action")
            if a == "reply_text":
                tg.send_text(chat_id, f"<b>🤖 AI:</b>\n" + ui_mod.expandable_quote(str(act.get("text") or "")))
            elif a == "download_best" and act.get("url"):
                dm.enqueue(chat_id, str(act["url"]), mode="best")
            elif a == "download_mp3":
                q = str(act.get("query") or act.get("url") or "")
                if q:
                    dm.enqueue(chat_id, q if q.startswith("http") else f"ytsearch1:{q}", mode="mp3")
            elif a == "download_fx":
                q = str(act.get("query") or act.get("url") or "")
                fx = str(act.get("fx") or "slowed")
                if q:
                    dm.enqueue(chat_id, q if q.startswith("http") else f"ytsearch1:{q}", mode=f"fx_{fx}")
            elif a == "search_yt" and act.get("query"):
                run_yt_search(chat_id, str(act["query"]))
            elif a == "weather":
                tg.send_text(chat_id, life_mod.fetch_weather_html(str(act.get("city") or cfg["CITY"])))
            elif a == "rates":
                tg.send_text(chat_id, life_mod.fetch_finance_html())
            elif a in ("vps_status", "phone_status"):
                tg.send_text(chat_id, tools_mod.build_vps_dashboard(cfg, get_ffmpeg_diag))
            elif a == "expense" and act.get("amount"):
                amt = int(float(act["amount"]))
                kind = "thu" if str(act.get("kind") or "chi") == "thu" else "chi"
                note = str(act.get("note") or "Ghi qua AI")
                cat = life_mod.auto_categorize(note, kind=kind)
                eid = db.add_expense(chat_id, amt, kind=kind, category=cat, note=note)
                tg.send_text(chat_id, f"<b>✅ Đã ghi {'thu' if kind=='thu' else 'chi'}:</b> {ui_mod.fmt_vnd(amt)} — {ui_mod.esc(note)} ({cat})", reply_markup={"inline_keyboard": [[{"text": "↩️ Hoàn tác", "callback_data": f"expundo:{eid}"}]]})
            elif a == "note" and act.get("text"):
                db.add_note(chat_id, str(act["text"]))
                tg.send_text(chat_id, f"<b>📒 Đã lưu ghi chú:</b> {ui_mod.esc(act['text'])}")
            elif a == "remind" and act.get("text"):
                dt = tools_mod.parse_schedule_time(str(act.get("time") or "30m"))
                if dt:
                    db.add_reminder(chat_id, dt.timestamp(), dt.strftime("%H:%M %d/%m"), str(act["text"]))
                    tg.send_text(chat_id, f"<b>⏰ Đã hẹn nhắc ({dt.strftime('%H:%M %d/%m')}):</b> {ui_mod.esc(act['text'])}")
            elif a == "qr" and act.get("text"):
                _do_qr(chat_id, str(act["text"]))
            elif a == "tts" and act.get("text"):
                _do_tts(chat_id, str(act["text"]))
            elif a == "lyrics" and act.get("query"):
                _do_lyrics(chat_id, str(act["query"]))

    def run_yt_search(chat_id: int, query: str) -> None:
        mid = tg.send_text(chat_id, f"<b>🔍 Đang tìm YouTube:</b> {ui_mod.esc(query)}...")
        cmd = ["yt-dlp", "--flat-playlist", "--dump-single-json", "--no-warnings", *build_ytdlp_runtime_args(), f"ytsearch5:{query}"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if r.returncode != 0:
            tg.edit_text(chat_id, mid, "<b>❌ Tìm kiếm thất bại.</b>")
            return
        entries = [e for e in (json.loads(r.stdout or "{}").get("entries") or []) if isinstance(e, dict)][:5]
        if not entries:
            tg.edit_text(chat_id, mid, f"<b>❌ Không thấy kết quả cho:</b> {ui_mod.esc(query)}")
            return
        lines, row = [], []
        for idx, e in enumerate(entries, 1):
            u = e.get("webpage_url") or e.get("url") or ""
            if u and not u.startswith("http"):
                u = f"https://www.youtube.com/watch?v={u}"
            lines.append(f"{idx}. <b>{ui_mod.esc((e.get('title') or '')[:60])}</b>\n   {ui_mod.esc(e.get('channel') or '')} • {ui_mod.fmt_duration(e.get('duration'))}")
            if u:
                row.append({"text": f"#{idx}", "callback_data": f"srch:{store_pending(u)}"})
        tg.edit_text(chat_id, mid, f"<b>🔍 KẾT QUẢ: {ui_mod.esc(query)}</b>\n" + ui_mod.quote(lines), reply_markup={"inline_keyboard": [row, [{"text": "❌ Đóng", "callback_data": "dismiss:0"}]]})

    def _do_ocr(chat_id: int, fid: str, ext: str, mid: Optional[int] = None) -> None:
        mid = mid if (mid and tg.edit_text(chat_id, mid, "<b>📝 Đang nhận diện OCR Việt/Anh...</b>")) else tg.send_text(chat_id, "<b>📝 Đang nhận diện OCR Việt/Anh...</b>")
        wd = os.path.join(cfg["TMP_DIR_ABS"], f"ocr_{int(time.time()*1000)}")
        os.makedirs(wd, exist_ok=True)
        try:
            p = os.path.join(wd, f"img{ext}")
            if not tg.download_tg_file(fid, p)[0]:
                tg.edit_text(chat_id, mid, "<b>❌ Tải ảnh lỗi.</b>")
                return
            ok, txt = tools_mod.run_ocr_image(p, cfg["TMP_DIR_ABS"])
            if not ok:
                tg.edit_text(chat_id, mid, ui_mod.esc(txt))
                return
            tg.edit_text(chat_id, mid, "<b>📝 KẾT QUẢ OCR</b>\n" + ui_mod.expandable_quote(txt))
        finally:
            shutil.rmtree(wd, ignore_errors=True)

    def _do_qr_decode(chat_id: int, fid: str, ext: str, mid: Optional[int] = None) -> None:
        mid = mid or tg.send_text(chat_id, "<b>🔳 Đang quét mã QR...</b>")
        wd = os.path.join(cfg["TMP_DIR_ABS"], f"qrd_{int(time.time()*1000)}")
        os.makedirs(wd, exist_ok=True)
        try:
            p = os.path.join(wd, f"qr{ext}")
            if tg.download_tg_file(fid, p)[0]:
                ok, res = tools_mod.decode_qr_image(p)
                tg.edit_text(chat_id, mid, f"<b>{'✅ NỘI DUNG QR' if ok else 'ℹ️'}</b>\n" + ui_mod.quote([ui_mod.code(res) if ok else ui_mod.esc(res)]))
        finally:
            shutil.rmtree(wd, ignore_errors=True)

    def _do_qr(chat_id: int, content: str) -> None:
        fp = os.path.join(cfg["TMP_DIR_ABS"], f"qr_{int(time.time()*1000)}.png")
        ok, err = tools_mod.generate_qr_image(content, fp)
        if ok:
            tg.send_photo(chat_id, fp, caption=f"<b>🔳 Mã QR</b>\n{ui_mod.code(content[:180])}")
            try:
                os.remove(fp)
            except OSError:
                pass
        else:
            tg.send_text(chat_id, f"<b>❌ {ui_mod.esc(err)}</b>")

    def _do_tts(chat_id: int, text: str) -> None:
        mid = tg.send_text(chat_id, "<b>🗣 Đang tạo giọng nói MP3...</b>")
        fp = os.path.join(cfg["TMP_DIR_ABS"], f"tts_{int(time.time()*1000)}.mp3")
        try:
            ok, eng = tools_mod.synthesize_tts_mp3(text, fp, voice=cfg.get("TTS_VOICE", "vi-VN-HoaiMyNeural"))
            if ok:
                tg.send_audio(job_chat := chat_id, fp, caption=f"<b>🎙 {ui_mod.esc(eng)}</b>", title=text[:50], duration=probe_media_info(fp).get("duration"))
                tg.delete_message(job_chat, mid)
            else:
                tg.edit_text(chat_id, mid, f"<b>❌ {ui_mod.esc(eng)}</b>")
        finally:
            try:
                if os.path.exists(fp):
                    os.remove(fp)
            except OSError:
                pass

    def _do_lyrics(chat_id: int, query: str) -> None:
        mid = tg.send_text(chat_id, f"<b>📝 Đang tìm lời bài hát:</b> {ui_mod.esc(query)}...")
        ok, data = studio_mod.fetch_lyrics(query)
        if not ok:
            tg.edit_text(chat_id, mid, f"<b>❌ {ui_mod.esc(data.get('error', 'Không tìm thấy'))}</b>")
            return
        tg.edit_text(chat_id, mid, f"<b>🎵 {ui_mod.esc(data['title'])}</b> — {ui_mod.esc(data['artist'])}\n" + ui_mod.expandable_quote(data["lyrics"], max_chars=3600))

    def _send_notes_view(chat_id: int) -> None:
        ns = db.list_notes(chat_id, limit=15)
        if not ns:
            tg.send_text(chat_id, "<b>📒 Chưa có ghi chú nào.</b>\nDùng <code>/note nội dung</code> để lưu nhanh.")
            return
        lines = [f"<b>#{n['id']}</b> {ui_mod.esc(n['content'][:120])}" for n in ns]
        rows = [[{"text": f"🗑 Xóa #{n['id']}", "callback_data": f"ndel:{n['id']}"}] for n in ns[:6]]
        tg.send_text(chat_id, "<b>📒 GHI CHÚ CỦA BẠN</b>\n" + ui_mod.quote(lines), reply_markup={"inline_keyboard": rows})

    def _send_reminders_view(chat_id: int) -> None:
        rs = db.list_pending_reminders(chat_id, limit=15)
        if not rs:
            tg.send_text(chat_id, "<b>🔔 Không có nhắc việc nào đang chờ.</b>\nDùng <code>/nhacviec 30m Nội dung</code>")
            return
        lines = [f"• <b>#{r['id']}</b> [{ui_mod.code(r['run_str'])}] {ui_mod.esc(r['content'])}" for r in rs]
        rows = [[{"text": f"✅ Xong #{r['id']}", "callback_data": f"remdone:{r['id']}"}] for r in rs[:6]]
        tg.send_text(chat_id, "<b>🔔 NHẮC VIỆC ĐANG CHỜ</b>\n" + ui_mod.quote(lines), reply_markup={"inline_keyboard": rows})

    def _send_toggle_reply(chat_id: int, tog: str, msg_id: Optional[int] = None, from_dash: bool = False) -> None:
        if not is_admin(chat_id, cfg):
            tg.send_text(chat_id, "<b>⛔ Chỉ Admin mới được đổi cài đặt.</b>")
            return
        if tog == "turbo":
            cfg["USE_ARIA2"] = not cfg.get("USE_ARIA2", True)
        elif tog == "sponsor":
            cfg["SPONSORBLOCK"] = not cfg.get("SPONSORBLOCK", False)
        elif tog == "preview":
            cfg["LINK_PREVIEW"] = not cfg.get("LINK_PREVIEW", True)
        elif tog == "ai_chat":
            cfg["AI_CHAT_MODE"] = not cfg.get("AI_CHAT_MODE", False)
        elif tog == "briefing":
            cfg["MORNING_BRIEFING"] = not cfg.get("MORNING_BRIEFING", False)
        elif tog == "voice":
            cur = cfg.get("TTS_VOICE", "vi-VN-HoaiMyNeural")
            cfg["TTS_VOICE"] = tools_mod.TTS_VOICES[1][0] if cur == tools_mod.TTS_VOICES[0][0] else tools_mod.TTS_VOICES[0][0]
        elif tog == "lock":
            if cfg["ALLOWED_IDS"]:
                cfg["ALLOWED_IDS"].clear()
            else:
                cfg["ALLOWED_IDS"].add(chat_id)
                cfg["ADMIN_IDS"].add(chat_id)
        save_config_access(cfg)
        if from_dash and msg_id:
            txt, kb = ui_mod.render_dashboard("auto", _build_dash_ctx(cfg))
            tg.edit_text(chat_id, msg_id, txt, reply_markup=kb)

    tg.set_my_commands(ui_mod.BOT_COMMANDS)

    def _sig(signum, _frame):
        stop_flag.set()
        automation.shutdown()
        scheduler.shutdown()
        web_srv.stop()
        dm.shutdown()
        db.close()

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)

    offset = 0
    try:
        r0 = requests.get(f"{tg.base}/getUpdates", timeout=10).json()
        if r0.get("result"):
            offset = r0["result"][-1]["update_id"] + 1
    except Exception:
        pass
    print(f"[{datetime.now().strftime('%H:%M:%S')}] Siêu Bot VPS v5 đã sẵn sàng! (DB={DB_PATH}, API={tg.api_base}, TG_LIMIT={cfg['TG_LIMIT_MB']}MB, AI={ai_mod.ai_status_label(cfg)})")

    while not stop_flag.is_set():
        try:
            r = requests.get(f"{tg.base}/getUpdates", params={"offset": offset, "timeout": 25}, timeout=35).json()
            for u in r.get("result", []):
                offset = u["update_id"] + 1

                # ================= 1. CALLBACK QUERY =================
                if "callback_query" in u:
                    cb = u["callback_query"]
                    cb_id, data = cb.get("id", ""), cb.get("data", "")
                    m_cb = cb.get("message") or {}
                    chat_id = (m_cb.get("chat") or {}).get("id")
                    msg_id = m_cb.get("message_id")
                    is_photo_msg = bool(m_cb.get("photo"))
                    if not chat_id or not is_allowed(chat_id, cfg):
                        tg.answer_callback(cb_id, "⛔ Không có quyền.")
                        continue
                    if ":" not in data:
                        tg.answer_callback(cb_id)
                        continue
                    parts_cb = data.split(":", 2)
                    act = parts_cb[0]
                    arg1 = parts_cb[1]
                    arg2 = parts_cb[2] if len(parts_cb) > 2 else ""

                    if act == "cancel":
                        ok = dm.cancel_job(arg1, chat_id=chat_id)
                        tg.answer_callback(cb_id, "Đã hủy!" if ok else "Đã kết thúc.")
                    elif act == "dismiss":
                        with state_lock:
                            pending.pop(arg1, None)
                            meta_cache.pop(arg1, None)
                            media_pending.pop(arg1, None)
                        tg.answer_callback(cb_id)
                        tg.delete_message(chat_id, msg_id)
                    elif act == "dash":
                        tg.answer_callback(cb_id)
                        txt, kb = ui_mod.render_dashboard(arg1, _build_dash_ctx(cfg))
                        tg.edit_auto(chat_id, msg_id, txt, is_photo=is_photo_msg, reply_markup=kb)
                    elif act == "tog":
                        tg.answer_callback(cb_id, "Đã cập nhật!")
                        _send_toggle_reply(chat_id, arg1, msg_id=msg_id, from_dash=True)
                    elif act == "lptab":
                        # arg1 = dl|fx, arg2 = key
                        with state_lock:
                            url = pending.get(arg2)
                            meta = meta_cache.get(arg2)
                        if not url:
                            tg.answer_callback(cb_id, "Link hết hạn.")
                            continue
                        tg.answer_callback(cb_id)
                        txt, kb = ui_mod.render_link_preview(meta, url, arg2, tab=arg1)
                        tg.edit_auto(chat_id, msg_id, txt, is_photo=is_photo_msg, reply_markup=kb)
                    elif act == "prompt":
                        tg.answer_callback(cb_id)
                        labels = {
                            "tim": "🔍 Gõ từ khóa muốn tìm trên YouTube:",
                            "nhac": "🎵 Gõ tên bài hát muốn tải MP3:",
                            "qr": "🔳 Gõ nội dung / link muốn tạo mã QR:",
                            "tts": "🗣 Gõ đoạn văn bản muốn đọc thành MP3:",
                            "ai": "🤖 Nhập câu hỏi cho AI (hoặc yêu cầu tự hành):",
                            "lyrics": "📝 Gõ tên bài hát cần tìm lời:",
                            "expense": "💰 Nhắn giao dịch kiểu: <code>35k cafe</code> hoặc <code>+2tr lương</code>",
                            "note": "📒 Nhập nội dung ghi chú:",
                            "remind": "⏰ Nhập dạng: <code>30m Uống nước</code> hoặc <code>21:00 Học bài</code>",
                            "translate": "🌐 Nhập văn bản cần dịch (mặc định sang Tiếng Việt):",
                            "shorten": "🔗 Gửi link dài cần rút gọn:",
                        }
                        awaiting_input[chat_id] = {"type": arg1}
                        tg.send_text(chat_id, labels.get(arg1, "Nhập nội dung:") + "\n<i>(Gõ /cancel để hủy)</i>")
                    elif act == "ui":
                        tg.answer_callback(cb_id)
                        if arg1 == "status":
                            txt, kb = ui_mod.render_status_panel(_build_status_info(cfg, dm, scheduler, started_at))
                            tg.edit_text(chat_id, msg_id, txt, reply_markup=kb)
                        elif arg1 == "media":
                            txt, kb = ui_mod.render_media_hub()
                            tg.send_text(chat_id, txt, reply_markup=kb)
                        elif arg1 in ("vps", "phone"):
                            dash_h = tools_mod.build_vps_dashboard(cfg, get_ffmpeg_diag)
                            txt, kb = ui_mod.render_vps_control_hub(dash_h, bool(cfg["ALLOWED_IDS"]))
                            tg.edit_text(chat_id, msg_id, txt, reply_markup=kb)
                        elif arg1 == "panel":
                            threading.Thread(target=start_web_panel, args=(chat_id, True), daemon=True).start()
                        elif arg1 == "web":
                            threading.Thread(target=start_web_panel, args=(chat_id, False), daemon=True).start()
                        elif arg1 == "bots":
                            txt, kb = ui_mod.render_bots_panel(remote_mod.discover_python_bots() if cfg["ALLOWED_IDS"] else [], bool(cfg["ALLOWED_IDS"]))
                            tg.send_text(chat_id, txt, reply_markup=kb)
                        elif arg1 == "vault":
                            txt, kb = build_vault_view(chat_id, db)
                            tg.send_text(chat_id, txt, reply_markup=kb)
                        elif arg1 == "jukebox":
                            txt, kb = build_jukebox_view(chat_id, db)
                            tg.send_text(chat_id, txt, reply_markup=kb)
                        elif arg1 == "mixtape":
                            dm.enqueue(chat_id, "jukebox://mix", mode="jk_mix")
                        elif arg1 == "expenses":
                            tg.send_text(chat_id, "<b>📊 THỐNG KÊ CHI TIÊU (30 NGÀY)</b>\n" + life_mod.render_expense_summary_html(db, chat_id, 30))
                        elif arg1 == "notes":
                            _send_notes_view(chat_id)
                        elif arg1 == "reminders":
                            _send_reminders_view(chat_id)
                        elif arg1 == "history":
                            txt, kb = build_history_view(chat_id, history, pending, state_lock, next_key)
                            tg.send_text(chat_id, txt, reply_markup=kb)
                        elif arg1 == "schedules":
                            sc = scheduler.list_for_chat(chat_id)
                            if not sc:
                                tg.send_text(chat_id, "<b>⏰ Chưa có lịch hẹn tải nào.</b>\nDùng <code>/hen 02:00 link</code>")
                            else:
                                lines = [f"• [{ui_mod.code(x['run_str'])}] {ui_mod.esc(x['url'][:45])}" for x in sc]
                                rows = [[{"text": f"🗑 Hủy {x['run_str']}", "callback_data": f"sdel:{x['id']}"}] for x in sc[:6]]
                                tg.send_text(chat_id, "<b>⏰ LỊCH HẸN TẢI</b>\n" + ui_mod.quote(lines), reply_markup={"inline_keyboard": rows})
                        elif arg1 == "weather":
                            threading.Thread(target=lambda: tg.send_text(chat_id, life_mod.fetch_weather_html(cfg["CITY"])), daemon=True).start()
                        elif arg1 == "finance":
                            threading.Thread(target=lambda: tg.send_text(chat_id, life_mod.fetch_finance_html()), daemon=True).start()
                        elif arg1 == "briefing":
                            threading.Thread(target=lambda: tg.send_text(chat_id, life_mod.build_morning_briefing_html(cfg, db, chat_id)), daemon=True).start()
                        elif arg1 == "genpass":
                            pw = life_mod.generate_strong_password(16)
                            tg.send_text(chat_id, f"<b>🔐 Mật khẩu mạnh (chạm copy):</b>\n{ui_mod.code(pw)}")
                        elif arg1 == "speedtest":
                            threading.Thread(target=lambda: tg.send_text(chat_id, remote_mod.run_cloudflare_speedtest()), daemon=True).start()
                        elif arg1 == "watches":
                            ws = db.list_watches(chat_id)
                            if not ws:
                                tg.send_text(chat_id, "<b>👁 Chưa canh web nào.</b>\nDùng <code>/watch Tên URL</code>")
                            else:
                                lines = [f"• <b>#{w['id']} {ui_mod.esc(w['name'])}</b> — {ui_mod.esc(w['url'][:45])}" for w in ws]
                                rows = [[{"text": f"🗑 Xóa #{w['id']}", "callback_data": f"wdel:{w['id']}"}] for w in ws[:6]]
                                tg.send_text(chat_id, "<b>👁 DANH SÁCH CANH WEB</b>\n" + ui_mod.quote(lines), reply_markup={"inline_keyboard": rows})
                        elif arg1 == "channels":
                            cs = db.list_channels(chat_id)
                            if not cs:
                                tg.send_text(chat_id, "<b>📡 Chưa theo dõi kênh nào.</b>\nDùng <code>/subkenh URL_kênh_YT_hoặc_RSS</code>")
                            else:
                                lines = [f"• <b>#{c['id']} {ui_mod.esc(c['name'])}</b>" for c in cs]
                                rows = [[{"text": f"🗑 Hủy #{c['id']}", "callback_data": f"cdel:{c['id']}"}] for c in cs[:6]]
                                tg.send_text(chat_id, "<b>📡 KÊNH ĐANG THEO DÕI</b>\n" + ui_mod.quote(lines), reply_markup={"inline_keyboard": rows})
                        elif arg1 == "aiinfo":
                            tg.send_text(chat_id, "<b>🔑 CÀI ĐẶT AI (GEMINI / GROQ)</b>\n" + ui_mod.quote([
                                f"Hiện tại: <b>{ui_mod.esc(ai_mod.ai_status_label(cfg))}</b>",
                                f"• Gemini (free): {ui_mod.code('/setai gemini YOUR_KEY')}",
                                f"• Groq (free + Whisper): {ui_mod.code('/setai groq YOUR_KEY')}",
                                f"• Tắt key: {ui_mod.code('/setai off')}",
                            ]))
                        elif arg1 == "pdfmerge":
                            q_imgs = pdf_queues.get(chat_id) or []
                            if not q_imgs:
                                tg.send_text(chat_id, "<b>📄 GỘP ẢNH → PDF</b>\nGửi ảnh vào chat → bấm <b>📄 Thêm gộp PDF</b> cho từng ảnh, xong gõ <code>/pdf</code> để xuất!")
                            else:
                                out_pdf = os.path.join(cfg["TMP_DIR_ABS"], f"merged_{int(time.time())}.pdf")
                                ok_p, err_p = studio_mod.merge_images_to_pdf(q_imgs, out_pdf)
                                if ok_p:
                                    tg.send_document(chat_id, out_pdf, caption=f"<b>📄 Đã gộp {len(q_imgs)} ảnh thành PDF!</b>")
                                    for p in q_imgs:
                                        try:
                                            os.remove(p)
                                        except OSError:
                                            pass
                                    pdf_queues.pop(chat_id, None)
                                else:
                                    tg.send_text(chat_id, f"<b>❌ {ui_mod.esc(err_p)}</b>")
                    elif act == "act":
                        tg.answer_callback(cb_id)
                        if arg1 == "clean":
                            n, mb = cleanup_stale_tmp(cfg["TMP_DIR_ABS"], skip_prefixes=dm.active_job_prefixes())
                            tg.send_text(chat_id, f"<b>🧹 Đã dọn {n} mục tạm</b> ({mb:.1f} MB).")
                        elif arg1 == "update":
                            threading.Thread(target=run_update_tools, args=(tg, chat_id), daemon=True).start()
                    elif act == "web":
                        tg.answer_callback(cb_id, "Đã tắt Web Server!")
                        web_srv.stop()
                        tg.send_text(chat_id, "<b>🛑 Đã tắt Web Control Center.</b>")
                    elif act == "fdir":
                        tg.answer_callback(cb_id)
                        txt, kb = build_saved_files_view(cfg, file_map, state_lock, next_key, subdir=arg1)
                        tg.edit_text(chat_id, msg_id, txt, reply_markup=kb)
                    elif act == "fdel":
                        with state_lock:
                            fp = file_map.pop(arg1, None)
                        if fp and os.path.exists(fp):
                            os.remove(fp)
                            tg.answer_callback(cb_id, "🗑 Đã xóa!")
                        else:
                            tg.answer_callback(cb_id, "Không tồn tại.")
                        txt, kb = build_saved_files_view(cfg, file_map, state_lock, next_key)
                        tg.edit_text(chat_id, msg_id, txt, reply_markup=kb)
                    elif act == "fsend":
                        with state_lock:
                            fp = file_map.get(arg1)
                        if fp and os.path.exists(fp):
                            tg.answer_callback(cb_id, "📤 Đang gửi...")
                            threading.Thread(target=dm.send_saved_file, args=(chat_id, fp), daemon=True).start()
                        else:
                            tg.answer_callback(cb_id, "File không tồn tại.")
                    elif act == "sdel":
                        scheduler.remove(arg1, chat_id=chat_id)
                        tg.answer_callback(cb_id, "Đã hủy hẹn!")
                        tg.delete_message(chat_id, msg_id)
                    elif act == "ndel":
                        db.delete_note(int(arg1), chat_id=chat_id)
                        tg.answer_callback(cb_id, "Đã xóa ghi chú!")
                        tg.delete_message(chat_id, msg_id)
                    elif act == "wdel":
                        db.remove_watch(int(arg1), chat_id=chat_id)
                        tg.answer_callback(cb_id, "Đã xóa theo dõi web!")
                        tg.delete_message(chat_id, msg_id)
                    elif act == "cdel":
                        db.remove_channel(int(arg1), chat_id=chat_id)
                        tg.answer_callback(cb_id, "Đã hủy theo dõi kênh!")
                        tg.delete_message(chat_id, msg_id)
                    elif act == "remdone":
                        db.mark_reminder_done(int(arg1), chat_id=chat_id)
                        tg.answer_callback(cb_id, "Đã xong!")
                        tg.edit_text(chat_id, msg_id, "<b>✅ Đã hoàn thành nhắc việc.</b>")
                    elif act == "remsnooze":
                        db.snooze_reminder(int(arg1), minutes=15, chat_id=chat_id)
                        tg.answer_callback(cb_id, "Hoãn 15 phút!")
                        tg.edit_text(chat_id, msg_id, "<b>⏰ Đã hoãn nhắc việc thêm 15 phút.</b>")
                    elif act == "expundo":
                        db.delete_expense(int(arg1), chat_id=chat_id)
                        tg.answer_callback(cb_id, "Đã hoàn tác!")
                        tg.edit_text(chat_id, msg_id, "<b>↩️ Đã hoàn tác giao dịch.</b>")
                    elif act == "vget":
                        tg.answer_callback(cb_id, "Đang khôi phục...")
                        dm.enqueue(chat_id, "vault://get", mode="vault_get", extra={"vid": int(arg1)})
                    elif act == "vsend":
                        entry = db.get_vault_file(int(arg1), chat_id=chat_id)
                        if not entry:
                            tg.answer_callback(cb_id, "Không tìm thấy file Vault.")
                        else:
                            tg.answer_callback(cb_id, "Đang gửi lại chat...")
                            def _resend_vault(ent=entry):
                                c_ids = ent.get("chunks") or []
                                d_kind = parse_vault_direct_kind(ent.get("sha256") or "")
                                if d_kind and c_ids:
                                    cap = f"♾️ <b>VAULT #{ent['id']}:</b> {ui_mod.esc(ent['name'])}"
                                    ok_s, err_s, _ = tg.send_by_file_id(chat_id, d_kind, c_ids[0], caption=cap)
                                    if not ok_s and d_kind != "document":
                                        ok_s, err_s, _ = tg.send_by_file_id(chat_id, "document", c_ids[0], caption=cap)
                                    if not ok_s:
                                        tg.send_text(chat_id, f"<b>❌ Gửi lại từ Vault lỗi:</b> {ui_mod.esc(err_s)}")
                                else:
                                    for idx_c, fid_c in enumerate(c_ids, 1):
                                        cap_c = f"♾️ <b>VAULT #{ent['id']}</b> {ui_mod.esc(ent['name'])} [{idx_c}/{len(c_ids)}]"
                                        ok_c, err_c, _ = tg.send_by_file_id(chat_id, "document", fid_c, caption=cap_c)
                                        if not ok_c:
                                            tg.send_text(chat_id, f"<b>❌ Gửi mảnh {idx_c} lỗi:</b> {ui_mod.esc(err_c)}")
                                            break
                            threading.Thread(target=_resend_vault, daemon=True).start()
                    elif act == "vdel":
                        db.delete_vault_file(int(arg1), chat_id=chat_id)
                        tg.answer_callback(cb_id, "Đã xóa khỏi Vault!")
                        txt, kb = build_vault_view(chat_id, db)
                        tg.edit_text(chat_id, msg_id, txt, reply_markup=kb)
                    elif act == "jkadd":
                        with state_lock:
                            url = pending.get(arg1)
                            meta = meta_cache.get(arg1) or {}
                        if url:
                            db.add_jukebox_track(chat_id, meta.get("title") or url[:45], artist=meta.get("uploader") or meta.get("artist") or "", source_url=url, duration=int(meta.get("duration") or 0))
                            tg.answer_callback(cb_id, "🎧 Đã lưu vào Jukebox!")
                        else:
                            tg.answer_callback(cb_id, "Link hết hạn.")
                    elif act == "jkplay":
                        tr = db.get_jukebox_track(int(arg1), chat_id=chat_id)
                        if tr and tr.get("source_url"):
                            tg.answer_callback(cb_id, "Đang phát...")
                            dm.enqueue(chat_id, tr["source_url"], mode="spotify" if tools_mod.is_spotify_track_url(tr["source_url"]) else "mp3")
                        else:
                            tg.answer_callback(cb_id, "Không tìm thấy bài.")
                    elif act == "jkdel":
                        db.delete_jukebox_track(int(arg1), chat_id=chat_id)
                        tg.answer_callback(cb_id, "Đã xóa bài!")
                        txt, kb = build_jukebox_view(chat_id, db)
                        tg.edit_text(chat_id, msg_id, txt, reply_markup=kb)
                    elif act == "botctl":
                        ok_a, err_h, kb_a = remote_mod.check_sensitive_access(chat_id, cfg)
                        if not ok_a:
                            tg.answer_callback(cb_id, "Cần /lock!")
                            tg.send_text(chat_id, err_h, reply_markup=kb_a)
                            continue
                        b_act, b_name = arg1, arg2
                        tg.answer_callback(cb_id, f"{b_act} {b_name}...")
                        if b_act == "log":
                            log_txt = remote_mod.read_bot_log_tail(b_name, lines=25)
                            tg.send_text(chat_id, f"<b>📜 LOG: {ui_mod.esc(b_name)}</b>\n" + ui_mod.expandable_quote(log_txt))
                        elif b_act == "start":
                            _, res_m = remote_mod.start_managed_bot(b_name)
                            tg.send_text(chat_id, ui_mod.esc(res_m))
                        elif b_act == "stop":
                            _, res_m = remote_mod.stop_managed_bot(b_name)
                            tg.send_text(chat_id, ui_mod.esc(res_m))
                        elif b_act == "restart":
                            _, res_m = remote_mod.restart_managed_bot(b_name)
                            tg.send_text(chat_id, ui_mod.esc(res_m))
                    elif act in ("img_ocr", "img_qr", "img_stk", "img_pdf", "img_ai", "img_vlt"):
                        with state_lock:
                            info = media_pending.pop(arg1, None)
                        if not info:
                            tg.answer_callback(cb_id, "Ảnh đã xử lý.")
                            continue
                        tg.answer_callback(cb_id, "Đang xử lý ảnh...")
                        if act == "img_ocr":
                            threading.Thread(target=_do_ocr, args=(chat_id, info["file_id"], info["ext"], msg_id), daemon=True).start()
                        elif act == "img_qr":
                            threading.Thread(target=_do_qr_decode, args=(chat_id, info["file_id"], info["ext"], msg_id), daemon=True).start()
                        elif act == "img_stk":
                            dm.enqueue(chat_id, "tg://img", mode="tg_stk_img", msg_id=msg_id, extra={"tg_file_id": info["file_id"], "tg_ext": info["ext"]})
                        elif act == "img_vlt":
                            dm.enqueue(
                                chat_id, "tg://img", mode="vault_put", msg_id=msg_id,
                                extra={
                                    "tg_file_id": info["file_id"],
                                    "tg_ext": info["ext"],
                                    "file_size": info.get("file_size", 0),
                                    "tg_kind": "photo",
                                    "name": f"photo_{int(time.time())}{info['ext']}",
                                },
                            )
                        elif act == "img_pdf":
                            fp = os.path.join(cfg["TMP_DIR_ABS"], f"pdfq_{chat_id}_{int(time.time()*1000)}{info['ext']}")
                            if tg.download_tg_file(info["file_id"], fp)[0]:
                                pdf_queues.setdefault(chat_id, []).append(fp)
                                tg.edit_text(chat_id, msg_id, f"<b>📄 Đã thêm ảnh #{len(pdf_queues[chat_id])} vào hàng gộp PDF!</b>", reply_markup={"inline_keyboard": [[{"text": "🚀 Xuất PDF ngay", "callback_data": "ui:pdfmerge"}]]})
                        elif act == "img_ai":
                            def _img_ai(inf=info):
                                fp = os.path.join(cfg["TMP_DIR_ABS"], f"vai_{int(time.time()*1000)}{inf['ext']}")
                                if tg.download_tg_file(inf["file_id"], fp)[0]:
                                    ok_a, res_a = ai_mod.ask_vision(cfg, fp, "Hãy đọc, giải thích và tóm tắt nội dung chính trong bức ảnh này.")
                                    tg.edit_text(chat_id, msg_id, f"<b>🤖 PHÂN TÍCH ẢNH AI</b>\n" + ui_mod.expandable_quote(res_a) if ok_a else f"<b>❌ {ui_mod.esc(res_a)}</b>")
                                    os.remove(fp)
                            threading.Thread(target=_img_ai, daemon=True).start()
                    elif act.startswith("doc_"):
                        with state_lock:
                            dinfo = media_pending.pop(arg1, None)
                        if not dinfo:
                            tg.answer_callback(cb_id, "Tài liệu hết hạn.")
                            continue
                        if act == "doc_spl":
                            awaiting_input[chat_id] = {"type": "pdfsplit", "doc": dinfo}
                            tg.answer_callback(cb_id, "Nhập khoảng trang!")
                            tg.send_text(chat_id, "✂️ Nhập khoảng trang cần tách (vd: <code>1-5</code> hoặc <code>1,3,7</code>):")
                        else:
                            tg.answer_callback(cb_id, "Đang xử lý...")
                            dm.enqueue(
                                chat_id, "tg://doc", mode=act, msg_id=msg_id,
                                extra={
                                    "tg_file_id": dinfo["file_id"],
                                    "name": dinfo["name"],
                                    "file_size": dinfo.get("file_size", 0),
                                    "tg_kind": dinfo.get("kind", "document"),
                                },
                            )
                    elif act.startswith("m_"):
                        with state_lock:
                            minfo = media_pending.pop(arg1, None)
                        if not minfo:
                            tg.answer_callback(cb_id, "File hết hạn.")
                            continue
                        mmap = {"m_tomp3": "tg_tomp3", "m_nen": "tg_compress", "m_gif": "tg_togif", "m_stk": "tg_stk_vid", "m_spd": "tg_speed", "m_rot": "tg_rotate", "m_mute": "tg_mute", "m_stt": "ai_stt", "m_vlt": "vault_put", "m_bass": "fx_bass", "m_slowed": "fx_slowed", "m_nc": "fx_nightcore", "m_8d": "fx_8d", "m_ring": "fx_ringtone"}
                        tg.answer_callback(cb_id, "Bắt đầu!")
                        dm.enqueue(
                            chat_id, "tg://file", mode=mmap.get(act, "tg_tomp3"), msg_id=msg_id,
                            extra={
                                "tg_file_id": minfo["file_id"],
                                "tg_ext": minfo["ext"],
                                "title": minfo["title"],
                                "name": minfo["title"] + minfo["ext"],
                                "file_size": minfo.get("file_size", 0),
                                "tg_kind": minfo.get("kind") or ("video" if minfo.get("is_video") else "audio"),
                            },
                        )
                    elif act == "srch":
                        with state_lock:
                            url = pending.get(arg1)
                        if url:
                            tg.answer_callback(cb_id, "Đang mở Preview...")
                            threading.Thread(target=send_rich_link_card, args=(chat_id, url), daemon=True).start()
                    elif act in ("fxmenu_sp_bass", "fxmenu_sp_slowed"):
                        with state_lock:
                            url = pending.pop(arg1, None)
                        if url:
                            tg.answer_callback(cb_id, "Bắt đầu FX Spotify!")
                            dm.enqueue(chat_id, url, mode="fx_bass" if act.endswith("bass") else "fx_slowed", msg_id=msg_id, is_photo=is_photo_msg)
                    elif act == "chdl":
                        tg.answer_callback(cb_id, "Mở tải...")
                        dm.enqueue(chat_id, arg2, mode=arg1)
                    else:
                        with state_lock:
                            url = pending.pop(arg1, None)
                        if not url:
                            tg.answer_callback(cb_id, "Link hết hạn.")
                            continue
                        tg.answer_callback(cb_id, f"Bắt đầu: {MODE_LABELS.get(act, act)}")
                        dm.enqueue(chat_id, url, mode=act, msg_id=msg_id, is_photo=is_photo_msg)
                    continue

                # ================= 2. MESSAGE =================
                msg = u.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                if not chat_id:
                    continue
                text = (msg.get("text") or msg.get("caption") or "").strip()

                if text.startswith("/myid"):
                    tg.send_text(chat_id, f"<b>🆔 Chat ID của bạn:</b> {ui_mod.code(chat_id)}")
                    continue
                if not is_allowed(chat_id, cfg):
                    tg.send_text(chat_id, f"<b>⛔ Không có quyền.</b> Chat ID: {ui_mod.code(chat_id)}")
                    continue

                # cookies.txt upload
                doc_raw = msg.get("document")
                if doc_raw and ((doc_raw.get("file_name") or "").lower() == "cookies.txt" or text.startswith("/cookies")):
                    if is_admin(chat_id, cfg) and tg.download_tg_file(doc_raw["file_id"], cfg["COOKIES_ABS"])[0]:
                        tg.send_text(chat_id, "<b>✅ Đã cập nhật cookies.txt!</b>")
                    continue

                # Auto-detect đính kèm không kèm text -> bung Studio Card
                if not text:
                    doc_att = extract_tg_doc(msg, check_reply=False)
                    if doc_att:
                        if doc_att["is_txt"] and doc_att["file_size"] < 512 * 1024:
                            tfp = os.path.join(cfg["TMP_DIR_ABS"], f"batch_{int(time.time()*1000)}.txt")
                            if tg.download_tg_file(doc_att["file_id"], tfp)[0]:
                                b_urls = extract_urls(open(tfp, "r", encoding="utf-8", errors="ignore").read())
                                os.remove(tfp)
                                if b_urls:
                                    for bu in b_urls[:15]:
                                        dm.enqueue(chat_id, bu, mode="best")
                                    tg.send_text(chat_id, f"<b>📦 Đã thêm {len(b_urls[:15])} link từ file .txt vào hàng đợi!</b>")
                                    continue
                        with state_lock:
                            k = next_key()
                            media_pending[k] = doc_att
                        tg.send_text(chat_id, f"<b>📄 STUDIO TÀI LIỆU:</b> {ui_mod.esc(doc_att['name'])}\n<i>Chọn công cụ xử lý bên dưới:</i>", reply_markup=ui_mod.build_doc_studio_keyboard(k, is_pdf=doc_att["is_pdf"]))
                        continue
                    img_att = extract_tg_image(msg, check_reply=False)
                    if img_att:
                        with state_lock:
                            k = next_key()
                            media_pending[k] = {"file_id": img_att[0], "file_size": img_att[1], "ext": img_att[2]}
                        tg.send_text(chat_id, "<b>🖼 STUDIO ẢNH</b> — chọn công cụ:", reply_markup=ui_mod.build_tg_image_keyboard(k))
                        continue
                    med_att = extract_tg_media(msg, check_reply=False)
                    if med_att:
                        with state_lock:
                            k = next_key()
                            media_pending[k] = med_att
                        tg.send_text(chat_id, f"<b>🎛 STUDIO MEDIA:</b> {ui_mod.esc(med_att['title'][:45])}", reply_markup=ui_mod.build_tg_media_keyboard(k, is_video=med_att["is_video"]))
                        continue
                    if isinstance(doc_raw, dict) and doc_raw.get("file_id") and (doc_raw.get("file_name") or "").lower() != "cookies.txt":
                        fn_raw = str(doc_raw.get("file_name") or f"file_{int(time.time())}")
                        with state_lock:
                            k = next_key()
                            media_pending[k] = {
                                "file_id": doc_raw["file_id"],
                                "file_size": int(doc_raw.get("file_size") or 0),
                                "name": fn_raw,
                                "kind": "document",
                                "is_pdf": False,
                                "is_txt": False,
                            }
                        tg.send_text(
                            chat_id,
                            f"<b>📦 FILE ĐÍNH KÈM:</b> {ui_mod.esc(fn_raw[:60])}\n<i>Chọn lưu về VPS hoặc cất thẳng vào Vault (không giới hạn 20 MB):</i>",
                            reply_markup={
                                "inline_keyboard": [
                                    [
                                        {"text": "💾 Lưu vào VPS", "callback_data": f"doc_sav:{k}"},
                                        {"text": "♾️ Cất Vault", "callback_data": f"doc_vlt:{k}"},
                                    ],
                                    [{"text": "❌ Đóng", "callback_data": f"dismiss:{k}"}],
                                ]
                            },
                        )
                        continue
                    continue

                # 8 nút Bàn phím 4 ô vuông (Control Hub)
                if text == ui_mod.BTN_MEDIA:
                    awaiting_input.pop(chat_id, None)
                    txt, kb = ui_mod.render_media_hub()
                    tg.send_text(chat_id, txt, reply_markup=kb)
                    continue
                if text == ui_mod.BTN_STUDIO:
                    awaiting_input.pop(chat_id, None)
                    txt, kb = ui_mod.render_studio_hub(ai_mod.ai_status_label(cfg))
                    tg.send_text(chat_id, txt, reply_markup=kb)
                    continue
                if text == ui_mod.BTN_LIFE:
                    awaiting_input.pop(chat_id, None)
                    txt, kb = ui_mod.render_life_hub(life_mod.render_expense_summary_html(db, chat_id, 30))
                    tg.send_text(chat_id, txt, reply_markup=kb)
                    continue
                if text == ui_mod.BTN_UTILS:
                    awaiting_input.pop(chat_id, None)
                    txt, kb = ui_mod.render_utils_hub(cfg["CITY"])
                    tg.send_text(chat_id, txt, reply_markup=kb)
                    continue
                if text in (ui_mod.BTN_FILES, "📂 File & Web LAN"):
                    awaiting_input.pop(chat_id, None)
                    txt, kb = ui_mod.render_files_lan_hub(cfg["SAVE_DIR"], web_srv.active_url())
                    tg.send_text(chat_id, txt, reply_markup=kb)
                    continue
                if text in (ui_mod.BTN_PHONE, "📱 Điều khiển máy"):
                    awaiting_input.pop(chat_id, None)
                    dash_h = tools_mod.build_vps_dashboard(cfg, get_ffmpeg_diag)
                    txt, kb = ui_mod.render_vps_control_hub(dash_h, bool(cfg["ALLOWED_IDS"]))
                    tg.send_text(chat_id, txt, reply_markup=kb)
                    continue
                if text == ui_mod.BTN_BOTS:
                    awaiting_input.pop(chat_id, None)
                    txt, kb = ui_mod.render_bots_panel(remote_mod.discover_python_bots() if cfg["ALLOWED_IDS"] else [], bool(cfg["ALLOWED_IDS"]))
                    tg.send_text(chat_id, txt, reply_markup=kb)
                    continue
                if text == ui_mod.BTN_DASH:
                    awaiting_input.pop(chat_id, None)
                    txt, kb = ui_mod.render_dashboard("media", _build_dash_ctx(cfg))
                    tg.send_text(chat_id, txt, reply_markup=kb)
                    continue

                # Trả lời prompt 1 bước
                aw = awaiting_input.get(chat_id)
                if aw and not text.startswith("/"):
                    awaiting_input.pop(chat_id, None)
                    pt = aw["type"]
                    if pt == "tim":
                        threading.Thread(target=run_yt_search, args=(chat_id, text), daemon=True).start()
                    elif pt == "nhac":
                        dm.enqueue(chat_id, f"ytsearch1:{text}", mode="mp3")
                    elif pt == "qr":
                        threading.Thread(target=_do_qr, args=(chat_id, text), daemon=True).start()
                    elif pt == "tts":
                        threading.Thread(target=_do_tts, args=(chat_id, text), daemon=True).start()
                    elif pt == "lyrics":
                        threading.Thread(target=_do_lyrics, args=(chat_id, text), daemon=True).start()
                    elif pt == "note":
                        nid = db.add_note(chat_id, text)
                        tg.send_text(chat_id, f"<b>📒 Đã lưu ghi chú #{nid}!</b>")
                    elif pt == "translate":
                        ok_tr, res_tr = studio_mod.translate_text(text, "vi")
                        tg.send_text(chat_id, f"<b>🌐 BẢN DỊCH</b>\n" + ui_mod.expandable_quote(res_tr) if ok_tr else ui_mod.esc(res_tr))
                    elif pt == "shorten":
                        ok_s, res_s = life_mod.shorten_url(text)
                        tg.send_text(chat_id, f"<b>🔗 Link ngắn:</b> {ui_mod.code(res_s)}" if ok_s else ui_mod.esc(res_s))
                    elif pt == "expense":
                        exp = life_mod.parse_natural_expense(text)
                        if exp:
                            eid = db.add_expense(chat_id, exp["amount"], kind=exp["kind"], category=exp["category"], note=exp["note"])
                            tg.send_text(chat_id, f"<b>✅ Đã ghi {exp['kind'].upper()}:</b> {ui_mod.fmt_vnd(exp['amount'])} — {ui_mod.esc(exp['note'])} ({exp['category']})", reply_markup={"inline_keyboard": [[{"text": "↩️ Hoàn tác", "callback_data": f"expundo:{eid}"}]]})
                        else:
                            tg.send_text(chat_id, "<b>⚠️ Chưa hiểu mẫu.</b> Thử: <code>35k cafe</code> hoặc <code>+2tr lương</code>")
                    elif pt == "remind":
                        sp_r = text.split(maxsplit=1)
                        dt = tools_mod.parse_schedule_time(sp_r[0]) if len(sp_r) == 2 else None
                        if dt:
                            db.add_reminder(chat_id, dt.timestamp(), dt.strftime("%H:%M %d/%m"), sp_r[1])
                            tg.send_text(chat_id, f"<b>⏰ Đã hẹn nhắc lúc {ui_mod.code(dt.strftime('%H:%M %d/%m'))}!</b>")
                        else:
                            tg.send_text(chat_id, "<b>⚠️ Cú pháp:</b> <code>30m Uống nước</code> hoặc <code>21:00 Học bài</code>")
                    elif pt == "pdfsplit":
                        dm.enqueue(chat_id, "tg://doc", mode="doc_spl", extra={"tg_file_id": aw["doc"]["file_id"], "name": aw["doc"]["name"], "range": text})
                    elif pt == "ai":
                        def _run_ai(q=text):
                            ok_p, acts, err_p = ai_mod.plan_agent_actions(cfg, q)
                            if not ok_p:
                                tg.send_text(chat_id, f"<b>❌ {ui_mod.esc(err_p)}</b>")
                            else:
                                execute_agent_actions(chat_id, acts)
                        threading.Thread(target=_run_ai, daemon=True).start()
                    continue

                # Slash commands
                parts = text.split(maxsplit=1)
                cmd = parts[0].lower().split("@")[0]
                arg = parts[1].strip() if len(parts) > 1 else ""
                reply_msg = msg.get("reply_to_message") if isinstance(msg.get("reply_to_message"), dict) else {}
                reply_text = (reply_msg.get("text") or reply_msg.get("caption") or "").strip()

                if cmd.startswith("/"):
                    awaiting_input.pop(chat_id, None)

                if cmd in ("/start", "/help"):
                    txt, kb = ui_mod.render_dashboard("media", _build_dash_ctx(cfg))
                    tg.send_text(chat_id, "⌨️ <i>Đã kích hoạt Bàn phím 8 nút Điều khiển &amp; Mini-App Dashboard VPS v5!</i>", reply_markup=ui_mod.build_main_reply_keyboard())
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd == "/menu":
                    tg.send_text(chat_id, "<b>⌨️ Đã bật bàn phím 4 ô vuông v5!</b> (Gõ <code>/hide</code> để ẩn)", reply_markup=ui_mod.build_main_reply_keyboard())
                elif cmd == "/hide":
                    tg.send_text(chat_id, "👌 Đã ẩn bàn phím.", reply_markup=ui_mod.build_remove_reply_keyboard())
                elif cmd == "/status":
                    txt, kb = ui_mod.render_status_panel(_build_status_info(cfg, dm, scheduler, started_at))
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd in ("/vps", "/phone"):
                    dash_h = tools_mod.build_vps_dashboard(cfg, get_ffmpeg_diag)
                    txt, kb = ui_mod.render_vps_control_hub(dash_h, bool(cfg["ALLOWED_IDS"]))
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd in ("/panel", "/web"):
                    threading.Thread(target=start_web_panel, args=(chat_id, cmd == "/panel"), daemon=True).start()
                elif cmd == "/vault":
                    v_urls = extract_urls(arg) or extract_urls(reply_text)
                    v_item = extract_any_tg_vault_item(msg, check_reply=True)
                    if v_urls:
                        dm.enqueue(chat_id, v_urls[0], mode="vault_put")
                    elif v_item:
                        v_name = arg.strip() if arg.strip() else v_item["name"]
                        dm.enqueue(
                            chat_id, "tg://vault", mode="vault_put",
                            extra={
                                "tg_file_id": v_item["file_id"],
                                "file_size": v_item.get("file_size", 0),
                                "tg_kind": v_item.get("tg_kind", "document"),
                                "name": v_name,
                            },
                        )
                    else:
                        txt, kb = build_vault_view(chat_id, db)
                        tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd == "/jukebox":
                    txt, kb = build_jukebox_view(chat_id, db)
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd == "/mixtape":
                    dm.enqueue(chat_id, "jukebox://mix", mode="jk_mix")
                elif cmd == "/lyrics":
                    if arg:
                        threading.Thread(target=_do_lyrics, args=(chat_id, arg), daemon=True).start()
                    else:
                        tg.send_text(chat_id, "⚠️ Cú pháp: <code>/lyrics tên bài hát</code>")
                elif cmd == "/bots":
                    txt, kb = ui_mod.render_bots_panel(remote_mod.discover_python_bots() if cfg["ALLOWED_IDS"] else [], bool(cfg["ALLOWED_IDS"]))
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd == "/speedtest":
                    threading.Thread(target=lambda: tg.send_text(chat_id, remote_mod.run_cloudflare_speedtest()), daemon=True).start()
                elif cmd == "/cmd":
                    ok_a, err_h, kb_a = remote_mod.check_sensitive_access(chat_id, cfg)
                    if not ok_a:
                        tg.send_text(chat_id, err_h, reply_markup=kb_a)
                    elif not arg:
                        tg.send_text(chat_id, "⚠️ Cú pháp: <code>/cmd ls -la ~</code>")
                    else:
                        def _sh(c=arg):
                            ok_c, out_c = remote_mod.run_safe_shell(c)
                            tg.send_text(chat_id, f"<b>{'💻 OUTPUT' if ok_c else '⛔ BỊ CHẶN / LỖI'}</b>\n" + ui_mod.expandable_quote(out_c))
                        threading.Thread(target=_sh, daemon=True).start()
                elif cmd == "/macro":
                    ok_a, err_h, kb_a = remote_mod.check_sensitive_access(chat_id, cfg)
                    if not ok_a:
                        tg.send_text(chat_id, err_h, reply_markup=kb_a)
                    else:
                        ps = arg.split(maxsplit=1)
                        if not arg:
                            ms = db.list_macros(chat_id)
                            lines = [f"• <code>/macro {m['name']}</code> → {ui_mod.esc(m['command'])}" for m in ms]
                            tg.send_text(chat_id, "<b>⚡ MACRO CỦA BẠN</b>\n" + ui_mod.quote(lines or ["Chưa có. Tạo: <code>/macro tên lệnh</code>"]))
                        elif len(ps) == 2:
                            db.set_macro(chat_id, ps[0], ps[1])
                            tg.send_text(chat_id, f"<b>✅ Đã lưu macro:</b> <code>/macro {ui_mod.esc(ps[0])}</code>")
                        else:
                            mcmd = db.get_macro(chat_id, ps[0])
                            if mcmd:
                                ok_c, out_c = remote_mod.run_safe_shell(mcmd)
                                tg.send_text(chat_id, f"<b>⚡ {ui_mod.esc(ps[0])}</b>\n" + ui_mod.expandable_quote(out_c))
                            else:
                                tg.send_text(chat_id, f"<b>❌ Không có macro {ui_mod.esc(ps[0])}.</b>")
                elif cmd in ("/chi", "/thu"):
                    exp = life_mod.parse_natural_expense(("+" if cmd == "/thu" else "-") + arg) if arg else None
                    if exp:
                        eid = db.add_expense(chat_id, exp["amount"], kind=exp["kind"], category=exp["category"], note=exp["note"])
                        tg.send_text(chat_id, f"<b>✅ Đã ghi {exp['kind'].upper()}:</b> {ui_mod.fmt_vnd(exp['amount'])} — {ui_mod.esc(exp['note'])} ({exp['category']})", reply_markup={"inline_keyboard": [[{"text": "↩️ Hoàn tác", "callback_data": f"expundo:{eid}"}]]})
                    else:
                        tg.send_text(chat_id, f"⚠️ Cú pháp: <code>{cmd} 35k cafe</code>")
                elif cmd == "/thongke":
                    days = int(arg) if arg.isdigit() else 30
                    tg.send_text(chat_id, f"<b>📊 THỐNG KÊ CHI TIÊU ({days} NGÀY)</b>\n" + life_mod.render_expense_summary_html(db, chat_id, days))
                elif cmd == "/note":
                    if arg or reply_text:
                        nid = db.add_note(chat_id, arg or reply_text)
                        tg.send_text(chat_id, f"<b>📒 Đã lưu ghi chú #{nid}!</b>")
                    else:
                        tg.send_text(chat_id, "⚠️ Cú pháp: <code>/note nội dung</code>")
                elif cmd == "/notes":
                    _send_notes_view(chat_id)
                elif cmd == "/nhacviec":
                    ps = arg.split(maxsplit=1)
                    dt = tools_mod.parse_schedule_time(ps[0]) if len(ps) == 2 else None
                    if dt:
                        db.add_reminder(chat_id, dt.timestamp(), dt.strftime("%H:%M %d/%m"), ps[1])
                        tg.send_text(chat_id, f"<b>🔔 Đã đặt nhắc việc lúc {ui_mod.code(dt.strftime('%H:%M %d/%m'))}!</b>")
                    else:
                        tg.send_text(chat_id, "⚠️ Cú pháp: <code>/nhacviec 30m Nội dung</code>")
                elif cmd == "/dich":
                    ps = arg.split(maxsplit=1)
                    tl, body = (ps[0].lower(), ps[1]) if (len(ps) == 2 and len(ps[0]) in (2, 5) and ps[0].isalpha()) else ("vi", arg or reply_text)
                    ok_tr, res_tr = studio_mod.translate_text(body, target_lang=tl)
                    tg.send_text(chat_id, f"<b>🌐 DỊCH ({tl.upper()})</b>\n" + ui_mod.expandable_quote(res_tr) if ok_tr else ui_mod.esc(res_tr))
                elif cmd == "/thoitiet":
                    threading.Thread(target=lambda: tg.send_text(chat_id, life_mod.fetch_weather_html(arg or cfg["CITY"])), daemon=True).start()
                elif cmd == "/setcity" and arg:
                    cfg["CITY"] = arg
                    save_config_access(cfg)
                    tg.send_text(chat_id, f"<b>📍 Đã đặt thành phố mặc định:</b> {ui_mod.esc(arg)}")
                elif cmd == "/tygia":
                    threading.Thread(target=lambda: tg.send_text(chat_id, life_mod.fetch_finance_html()), daemon=True).start()
                elif cmd == "/wifi":
                    ps = arg.split(maxsplit=1)
                    if ps:
                        _do_qr(chat_id, life_mod.build_wifi_qr_text(ps[0], ps[1] if len(ps) > 1 else ""))
                    else:
                        tg.send_text(chat_id, "⚠️ Cú pháp: <code>/wifi TenWifi MatKhau</code>")
                elif cmd == "/rutgon":
                    u_s = extract_urls(arg or reply_text)
                    if u_s:
                        ok_s, res_s = life_mod.shorten_url(u_s[0])
                        tg.send_text(chat_id, f"<b>🔗 Link ngắn:</b> {ui_mod.code(res_s)}" if ok_s else ui_mod.esc(res_s))
                elif cmd == "/pass":
                    pw = life_mod.generate_strong_password(int(arg) if arg.isdigit() else 16)
                    tg.send_text(chat_id, f"<b>🔐 Mật khẩu ngẫu nhiên:</b>\n{ui_mod.code(pw)}")
                elif cmd == "/watch":
                    ps = arg.split(maxsplit=1)
                    us = extract_urls(arg)
                    if us:
                        w_url = us[0]
                        w_name = ps[0] if (len(ps) == 2 and not ps[0].startswith("http")) else w_url[:30]
                        ok_w, dg, sn = remote_mod.fetch_page_fingerprint(w_url)
                        wid = db.add_watch(chat_id, w_name, w_url, dg if ok_w else "", sn if ok_w else "")
                        tg.send_text(chat_id, f"<b>👁 Đã canh web #{wid}:</b> {ui_mod.esc(w_name)}\n{ui_mod.code(w_url)}")
                    else:
                        tg.send_text(chat_id, "⚠️ Cú pháp: <code>/watch Tên URL</code>")
                elif cmd == "/watches":
                    ws = db.list_watches(chat_id)
                    tg.send_text(chat_id, "<b>👁 CANH WEB</b>\n" + ui_mod.quote([f"#{w['id']} {ui_mod.esc(w['name'])}" for w in ws] or ["Trống"]))
                elif cmd in ("/subkenh", "/kenh"):
                    us = extract_urls(arg)
                    if us:
                        ok_f, f_url, f_name = remote_mod.resolve_rss_feed_url(us[0])
                        if ok_f:
                            lat = remote_mod.fetch_latest_rss_entry(f_url)
                            cid = db.add_channel(chat_id, f_name, f_url, lat["id"] if lat else "")
                            tg.send_text(chat_id, f"<b>📡 Đã theo dõi kênh #{cid}:</b> {ui_mod.esc(f_name)}")
                        else:
                            tg.send_text(chat_id, f"<b>❌ {ui_mod.esc(f_name)}</b>")
                    else:
                        cs = db.list_channels(chat_id)
                        tg.send_text(chat_id, "<b>📡 KÊNH ĐANG THEO DÕI</b>\n" + ui_mod.quote([f"#{c['id']} {ui_mod.esc(c['name'])}" for c in cs] or ["Trống"]))
                elif cmd == "/setai":
                    if not is_admin(chat_id, cfg):
                        continue
                    ps = arg.split(maxsplit=1)
                    if arg.lower() == "off":
                        cfg["GEMINI_API_KEY"], cfg["GROQ_API_KEY"] = "", ""
                        save_config_access(cfg)
                        tg.send_text(chat_id, "<b>🤖 Đã xóa API Key AI.</b>")
                    elif len(ps) == 2 and ps[0].lower() in ("gemini", "groq"):
                        cfg["GEMINI_API_KEY" if ps[0].lower() == "gemini" else "GROQ_API_KEY"] = ps[1].strip()
                        save_config_access(cfg)
                        tg.send_text(chat_id, f"<b>✅ Đã lưu key {ps[0].upper()}!</b> ({ui_mod.esc(ai_mod.ai_status_label(cfg))})")
                    else:
                        tg.send_text(chat_id, "⚠️ <code>/setai gemini KEY</code> | <code>/setai groq KEY</code> | <code>/setai off</code>")
                elif cmd == "/ai":
                    q = arg or reply_text
                    if q:
                        threading.Thread(target=lambda: (lambda r: execute_agent_actions(chat_id, r[1]) if r[0] else tg.send_text(chat_id, f"<b>❌ {ui_mod.esc(r[2])}</b>"))(ai_mod.plan_agent_actions(cfg, q)), daemon=True).start()
                    else:
                        awaiting_input[chat_id] = {"type": "ai"}
                        tg.send_text(chat_id, "🤖 Nhập câu hỏi / yêu cầu cho AI:")
                elif cmd == "/tomtat":
                    us = extract_urls(text) or extract_urls(reply_text)
                    if us:
                        dm.enqueue(chat_id, us[0], mode="ai_vid")
                    elif reply_text:
                        threading.Thread(target=lambda: (lambda r: tg.send_text(chat_id, f"<b>🤖 TÓM TẮT</b>\n" + ui_mod.expandable_quote(r[1]) if r[0] else ui_mod.esc(r[1])))(ai_mod.summarize_content(cfg, "Tin nhắn", reply_text)), daemon=True).start()
                elif cmd == "/transcribe":
                    med = extract_tg_media(msg, check_reply=True)
                    if med:
                        dm.enqueue(chat_id, "tg://stt", mode="ai_stt", extra={"tg_file_id": med["file_id"], "tg_ext": med["ext"]})
                    else:
                        tg.send_text(chat_id, "⚠️ Reply lệnh <code>/transcribe</code> vào voice/audio.")
                elif cmd == "/sticker":
                    im = extract_tg_image(msg, check_reply=True)
                    if im:
                        dm.enqueue(chat_id, "tg://img", mode="tg_stk_img", extra={"tg_file_id": im[0], "tg_ext": im[2]})
                    else:
                        med = extract_tg_media(msg, check_reply=True)
                        if med and med["is_video"]:
                            dm.enqueue(chat_id, "tg://vid", mode="tg_stk_vid", extra={"tg_file_id": med["file_id"], "tg_ext": med["ext"]})
                        else:
                            tg.send_text(chat_id, "⚠️ Reply ảnh hoặc video ngắn vào lệnh <code>/sticker</code>.")
                elif cmd in ("/speed", "/xoay", "/mute"):
                    med = extract_tg_media(msg, check_reply=True)
                    if med and med["is_video"]:
                        mode_m = {"/speed": "tg_speed", "/xoay": "tg_rotate", "/mute": "tg_mute"}[cmd]
                        dm.enqueue(chat_id, "tg://vid", mode=mode_m, extra={"tg_file_id": med["file_id"], "tg_ext": med["ext"], "title": med["title"], "param": arg})
                    else:
                        tg.send_text(chat_id, f"⚠️ Reply lệnh <code>{cmd}</code> vào 1 video.")
                elif cmd == "/pdf":
                    q_imgs = pdf_queues.get(chat_id) or []
                    if q_imgs:
                        out_pdf = os.path.join(cfg["TMP_DIR_ABS"], f"merged_{int(time.time())}.pdf")
                        ok_p, err_p = studio_mod.merge_images_to_pdf(q_imgs, out_pdf)
                        if ok_p:
                            tg.send_document(chat_id, out_pdf, caption=f"<b>📄 Đã gộp {len(q_imgs)} ảnh thành PDF!</b>")
                            for p in q_imgs:
                                try:
                                    os.remove(p)
                                except OSError:
                                    pass
                            pdf_queues.pop(chat_id, None)
                        else:
                            tg.send_text(chat_id, f"<b>❌ {ui_mod.esc(err_p)}</b>")
                    else:
                        tg.send_text(chat_id, "ℹ️ Gửi ảnh → bấm <b>📄 Thêm gộp PDF</b> cho từng ảnh, xong gõ <code>/pdf</code> để xuất!")
                elif cmd == "/lock":
                    if is_admin(chat_id, cfg):
                        cfg["ALLOWED_IDS"].add(chat_id)
                        cfg["ADMIN_IDS"].add(chat_id)
                        save_config_access(cfg)
                        tg.send_text(chat_id, f"<b>🔒 Đã khóa bot!</b> Chỉ ID: {ui_mod.code(sorted(cfg['ALLOWED_IDS']))}")
                elif cmd == "/unlock":
                    if is_admin(chat_id, cfg):
                        cfg["ALLOWED_IDS"].clear()
                        save_config_access(cfg)
                        tg.send_text(chat_id, "<b>🔓 Đã mở khóa bot.</b>")
                elif cmd in ("/turbo", "/sponsor", "/preview"):
                    _send_toggle_reply(chat_id, cmd.lstrip("/"))
                elif cmd == "/setcloud" and is_admin(chat_id, cfg):
                    cfg["RCLONE_REMOTE"] = "" if arg.lower() == "off" else arg
                    save_config_access(cfg)
                    tg.send_text(chat_id, f"<b>☁️ Rclone Cloud:</b> {ui_mod.code(cfg['RCLONE_REMOTE'] or 'TẮT')}")
                elif cmd == "/files":
                    txt, kb = build_saved_files_view(cfg, file_map, state_lock, next_key)
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd == "/history":
                    txt, kb = build_history_view(chat_id, history, pending, state_lock, next_key)
                    tg.send_text(chat_id, txt, reply_markup=kb)
                elif cmd == "/cancel":
                    n = dm.cancel_all_for_chat(chat_id)
                    tg.send_text(chat_id, f"<b>🛑 Đã hủy {n} tác vụ.</b>" if n else "ℹ️ Không có tác vụ đang chạy.")
                elif cmd == "/clean" and is_admin(chat_id, cfg):
                    n, mb = cleanup_stale_tmp(cfg["TMP_DIR_ABS"], skip_prefixes=dm.active_job_prefixes())
                    tg.send_text(chat_id, f"<b>🧹 Đã dọn {n} mục tạm</b> ({mb:.1f} MB).")
                elif cmd == "/update" and is_admin(chat_id, cfg):
                    threading.Thread(target=run_update_tools, args=(tg, chat_id), daemon=True).start()
                elif cmd == "/ocr":
                    im = extract_tg_image(msg, check_reply=True)
                    if im:
                        threading.Thread(target=_do_ocr, args=(chat_id, im[0], im[2]), daemon=True).start()
                elif cmd == "/quetqr":
                    im = extract_tg_image(msg, check_reply=True)
                    if im:
                        threading.Thread(target=_do_qr_decode, args=(chat_id, im[0], im[2]), daemon=True).start()
                elif cmd == "/qr" and (arg or reply_text):
                    threading.Thread(target=_do_qr, args=(chat_id, arg or reply_text), daemon=True).start()
                elif cmd == "/tts" and (arg or reply_text):
                    threading.Thread(target=_do_tts, args=(chat_id, arg or reply_text), daemon=True).start()
                elif cmd == "/voice":
                    _send_toggle_reply(chat_id, "voice")
                    tg.send_text(chat_id, f"<b>🎙 Giọng đọc TTS:</b> {ui_mod.code(cfg['TTS_VOICE'])}")
                elif cmd == "/tim" and arg:
                    threading.Thread(target=run_yt_search, args=(chat_id, arg), daemon=True).start()
                elif cmd == "/nhac" and arg:
                    dm.enqueue(chat_id, f"ytsearch1:{arg}", mode="mp3")
                elif cmd == "/info":
                    us = extract_urls(text) or extract_urls(reply_text)
                    if us:
                        threading.Thread(target=send_rich_link_card, args=(chat_id, us[0]), daemon=True).start()
                elif cmd in ("/hen", "/henmp3"):
                    sp = arg.split(maxsplit=1)
                    us = extract_urls(arg) or extract_urls(reply_text)
                    dt = tools_mod.parse_schedule_time(sp[0]) if sp else None
                    if dt and us:
                        for u0 in us[:5]:
                            scheduler.add(chat_id, dt, u0, mode="mp3" if cmd == "/henmp3" else "best")
                        tg.send_text(chat_id, f"<b>⏰ Đã hẹn tải {len(us[:5])} link lúc {ui_mod.code(dt.strftime('%H:%M %d/%m'))}!</b>")
                elif cmd == "/lichhen":
                    sc = scheduler.list_for_chat(chat_id)
                    tg.send_text(chat_id, "<b>⏰ LỊCH HẸN TẢI</b>\n" + ui_mod.quote([f"[{x['run_str']}] {x['url'][:45]}" for x in sc] or ["Trống"]))
                elif cmd == "/cat":
                    st, en, u0 = parse_clip_args(text)
                    if u0 and st is not None and en is not None and en > st:
                        dm.enqueue(chat_id, u0, mode="clip", extra={"start": st, "end": en})
                    else:
                        tg.send_text(chat_id, "⚠️ Cú pháp: <code>/cat 0:15 0:45 link</code>")
                elif cmd == "/gif":
                    st, en, u0 = parse_clip_args(text)
                    if u0:
                        dm.enqueue(chat_id, u0, mode="gif", extra={"start": st, "end": en} if (st is not None and en is not None) else {})
                elif cmd == "/sub":
                    us = extract_urls(text) or extract_urls(reply_text)
                    if us:
                        dm.enqueue(chat_id, us[0], mode="sub")
                elif cmd == "/thumb":
                    us = extract_urls(text) or extract_urls(reply_text)
                    if us:
                        dm.enqueue(chat_id, us[0], mode="thumb")
                elif cmd in ("/aria", "/arialuu"):
                    us = extract_urls(text) or extract_urls(reply_text)
                    mm = re.search(r"magnet:\?xt=urn:[^\s]+", text + " " + reply_text, re.I)
                    tgs = us or ([mm.group(0)] if mm else [])
                    for tu in tgs[:3]:
                        dm.enqueue(chat_id, tu, mode="aria_save" if cmd == "/arialuu" else "aria")
                elif cmd == "/spotify":
                    for us in (extract_urls(text) or extract_urls(reply_text))[:3]:
                        dm.enqueue(chat_id, us, mode="spotify")
                elif cmd in ("/bass", "/slowed", "/nightcore", "/8d", "/fx8d", "/nhacchuong"):
                    fx_m = {"/bass": "fx_bass", "/slowed": "fx_slowed", "/nightcore": "fx_nightcore", "/8d": "fx_8d", "/fx8d": "fx_8d", "/nhacchuong": "fx_ringtone"}[cmd]
                    st, en, u0 = parse_clip_args(text)
                    u0 = u0 or (extract_urls(reply_text)[0] if extract_urls(reply_text) else None)
                    ex = {"start": st, "end": en} if (st is not None and en is not None and en > st) else {}
                    if u0:
                        dm.enqueue(chat_id, u0, mode=fx_m, extra=ex)
                    else:
                        med = extract_tg_media(msg, check_reply=True)
                        if med:
                            ex.update({"tg_file_id": med["file_id"], "tg_ext": med["ext"], "title": med["title"]})
                            dm.enqueue(chat_id, "tg://file", mode=fx_m, extra=ex)
                elif cmd in ("/tai", "/v", "/720", "/v720", "/480", "/v480", "/small", "/mp3", "/luu", "/save", "/anh", "/slide", "/pl", "/plmp3"):
                    cmap = {"/tai": "best", "/v": "best", "/720": "720", "/v720": "720", "/480": "480", "/v480": "480", "/small": "small", "/mp3": "mp3", "/luu": "save_best", "/save": "save_best", "/anh": "photo", "/slide": "photo", "/pl": "pl_vid", "/plmp3": "pl_mp3"}
                    for u0 in (extract_urls(text) or extract_urls(reply_text))[:5]:
                        dm.enqueue(chat_id, u0, mode="spotify" if (cmap[cmd] == "mp3" and tools_mod.is_spotify_track_url(u0)) else cmap[cmd])
                else:
                    # 1. URL trong tin nhắn -> Thẻ Preview giàu thông tin (2 tab)
                    urls = extract_urls(text)
                    if urls:
                        for u0 in urls[:5]:
                            threading.Thread(target=send_rich_link_card, args=(chat_id, u0), daemon=True).start()
                        continue
                    # 2. Chi tiêu tự nhiên ('35k cafe', '+2tr lương')
                    exp = life_mod.parse_natural_expense(text)
                    if exp:
                        eid = db.add_expense(chat_id, exp["amount"], kind=exp["kind"], category=exp["category"], note=exp["note"])
                        tg.send_text(
                            chat_id,
                            f"<b>✅ Đã ghi {'THU' if exp['kind']=='thu' else 'CHI'}:</b> {ui_mod.bold(ui_mod.fmt_vnd(exp['amount']))} — {ui_mod.esc(exp['note'])}\n📂 Danh mục: {ui_mod.esc(exp['category'])}",
                            reply_markup={"inline_keyboard": [[{"text": "↩️ Hoàn tác", "callback_data": f"expundo:{eid}"}, {"text": "📊 Thống kê", "callback_data": "ui:expenses"}]]},
                        )
                        continue
                    # 3. Chat AI tự do (Agent) nếu đang bật
                    if cfg.get("AI_CHAT_MODE") and ai_mod.has_ai(cfg) and not text.startswith("/"):
                        def _free_ai(q=text):
                            ok_p, acts, err_p = ai_mod.plan_agent_actions(cfg, q)
                            if ok_p:
                                execute_agent_actions(chat_id, acts)
                            else:
                                tg.send_text(chat_id, f"<b>❌ {ui_mod.esc(err_p)}</b>")
                        threading.Thread(target=_free_ai, daemon=True).start()
        except Exception as e:
            if not stop_flag.is_set():
                print("Lỗi polling:", e)
                time.sleep(5)


if __name__ == "__main__":
    main()
