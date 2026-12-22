#!/usr/bin/env python3
"""
Module mở rộng (tools_mod.py) cho Bot Video Termux v4:
- Tích hợp aria2c (tăng tốc 16 luồng + tải file trực tiếp / magnet)
- Giải mã link Spotify (oEmbed + OpenGraph, không cần API key)
- Phòng thu Audio FX bằng ffmpeg (Bass Boost, Slowed+Reverb, Nightcore, 8D, Nhạc chuông)
- OCR Tiếng Việt + Anh bằng Tesseract (tự tải vie.traineddata nếu thiếu)
- Tạo & Quét mã QR / Barcode (segno / qrencode + zbarimg)
- Đọc văn bản thành giọng nói Tiếng Việt (edge-tts Hoài My/Nam Minh + fallback gTTS)
- Trạm điều khiển & giám sát điện thoại Termux:API (RAM, Pin, Wi-Fi, Clipboard, Loa, Đèn pin, Tìm máy)
- Upload đám mây cá nhân qua rclone (Google Drive / OneDrive...)
- Bộ hẹn giờ tải tự động (/hen, /lichhen)
"""

import html
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

ARIA2_PROG_RE = re.compile(
    r"\((\d{1,3}(?:\.\d+)?)%\)"
    r"(?:.*?DL:([^\s\]]+))?"
    r"(?:.*?ETA:([^\s\]]+))?"
)

SPOTIFY_URL_RE = re.compile(
    r"https?://(?:open\.spotify\.com/(?:intl-[a-z-]+/)?track/[A-Za-z0-9]+|spotify\.link/[A-Za-z0-9]+)",
    re.IGNORECASE,
)

AUDIO_FX_PRESETS: Dict[str, Tuple[str, str]] = {
    "bass": (
        "🔊 Bass Boost",
        "bass=g=11:f=110:w=0.6,alimiter=limit=0.95",
    ),
    "slowed": (
        "🌙 Slowed + Reverb",
        "asetrate=44100*0.86,aresample=44100,aecho=0.8:0.88:55:0.32,alimiter=limit=0.95",
    ),
    "nightcore": (
        "⚡ Nightcore",
        "asetrate=44100*1.22,aresample=44100,alimiter=limit=0.95",
    ),
    "8d": (
        "🎧 Âm thanh vòm 8D",
        "apulsator=hz=0.125,alimiter=limit=0.95",
    ),
    "ringtone": (
        "🔔 Nhạc chuông (Fade)",
        "afade=t=in:st=0:d=1.5,alimiter=limit=0.95",
    ),
}

TTS_VOICES = [
    ("vi-VN-HoaiMyNeural", "Nữ • Hoài My (Microsoft Neural)"),
    ("vi-VN-NamMinhNeural", "Nam • Nam Minh (Microsoft Neural)"),
]

VIE_TESSDATA_URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/vie.traineddata"
ENG_TESSDATA_URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/eng.traineddata"


# ============================ KIỂM TRA TOOL ============================

def _cmd_works(cmd: List[str], timeout: int = 8) -> bool:
    if not shutil.which(cmd[0]):
        return False
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0
    except Exception:
        return False


def has_aria2() -> bool:
    return _cmd_works(["aria2c", "--version"])


def has_tesseract() -> bool:
    return _cmd_works(["tesseract", "--version"])


def has_zbar() -> bool:
    return shutil.which("zbarimg") is not None


def has_edge_tts() -> bool:
    return shutil.which("edge-tts") is not None


def has_gtts() -> bool:
    try:
        import gtts  # noqa: F401
        return True
    except Exception:
        return False


def has_segno() -> bool:
    try:
        import segno  # noqa: F401
        return True
    except Exception:
        return False


def has_rclone() -> bool:
    return _cmd_works(["rclone", "version"])


# ============================ TURBO & ARIA2 ============================

def build_turbo_ytdlp_args(cfg: Dict[str, Any]) -> List[str]:
    """Tăng tốc đa luồng gốc của yt-dlp (--concurrent-fragments 8) để luôn mượt thanh % và không lỗi HLS/TikTok/FB."""
    if not cfg.get("USE_ARIA2", True):
        return []
    return ["--concurrent-fragments", "8"]


# Giữ tên cũ để tương thích ngược
build_aria2_ytdlp_args = build_turbo_ytdlp_args


def parse_aria2_progress(line: str) -> Optional[Tuple[float, str, str, str]]:
    """Đọc dòng tiến độ của aria2c kiểu: [#1a2b 12MiB/40MiB(30%) CN:16 DL:8.2MiB ETA:3s]."""
    if "%" not in line or ("DL:" not in line and "CN:" not in line):
        return None
    m = ARIA2_PROG_RE.search(line)
    if not m:
        return None
    try:
        pct = float(m.group(1))
    except ValueError:
        return None
    speed = f"{m.group(2)}/s" if m.group(2) and not m.group(2).endswith("/s") else (m.group(2) or "")
    eta = m.group(3) or ""
    size_m = re.search(r"\s([0-9.]+[KMG]i?B/[0-9.]+[KMG]i?B)\(", line)
    total = size_m.group(1) if size_m else ""
    return pct, speed, eta, total


# ============================ SPOTIFY RESOLVER ============================

def is_spotify_track_url(url: str) -> bool:
    return bool(SPOTIFY_URL_RE.search(url or ""))


def resolve_spotify_track(url: str) -> Optional[Dict[str, str]]:
    """Lấy Tên bài hát, Ca sĩ và Ảnh bìa HD từ link Spotify qua oEmbed + OpenGraph (không cần API key)."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
        )
    }
    clean_url = url.strip()
    # Mở rộng link rút gọn spotify.link nếu cần
    if "spotify.link/" in clean_url.lower():
        try:
            r0 = requests.head(clean_url, headers=headers, allow_redirects=True, timeout=12)
            if r0.url:
                clean_url = r0.url
        except Exception:
            pass

    title = ""
    artist = ""
    cover_url = ""

    # 1. Gọi Spotify Public oEmbed API
    try:
        oembed_url = "https://open.spotify.com/oembed?url=" + urllib.parse.quote(clean_url, safe="")
        r = requests.get(oembed_url, headers=headers, timeout=15)
        if r.ok:
            d = r.json() or {}
            title = str(d.get("title") or "").strip()
            cover_url = str(d.get("thumbnail_url") or "").strip()
    except Exception:
        pass

    # 2. Đọc meta trang để lấy tên Nghệ sĩ chuẩn
    try:
        r2 = requests.get(clean_url, headers=headers, timeout=15)
        if r2.ok:
            page = r2.text
            # Thường có dạng: <title>Lạc Trôi - song and lyrics by Sơn Tùng M-TP | Spotify</title>
            m_title = re.search(r"<title>([^<]+)</title>", page, re.I)
            if m_title:
                raw_t = html.unescape(m_title.group(1)).replace("| Spotify", "").strip()
                m_by = re.search(r"^(.*?)\s+-\s+(?:song(?:\s+and\s+lyrics)?|track|single)\s+by\s+(.+)$", raw_t, re.I)
                if m_by:
                    if not title:
                        title = m_by.group(1).strip()
                    artist = m_by.group(2).strip()
            if not artist:
                m_desc = re.search(
                    r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']',
                    page, re.I,
                )
                if m_desc:
                    # Dạng: "Sơn Tùng M-TP · Lạc Trôi · Song · 2017"
                    parts = [p.strip() for p in html.unescape(m_desc.group(1)).split("·") if p.strip()]
                    if parts:
                        artist = parts[0]
            if not cover_url:
                m_img = re.search(
                    r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
                    page, re.I,
                )
                if m_img:
                    cover_url = html.unescape(m_img.group(1)).strip()
    except Exception:
        pass

    if not title:
        return None

    query = f"{title} {artist} Official Audio".strip() if artist else f"{title} Official Audio"
    return {
        "title": title,
        "artist": artist,
        "cover_url": cover_url,
        "query": query,
    }


# ============================ RCLONE CLOUD ============================

def upload_rclone_cloud(file_path: str, remote_dest: str) -> Tuple[Optional[str], Optional[str]]:
    """Upload file lên đám mây cá nhân (Google Drive / OneDrive) qua rclone và trả về link chia sẻ."""
    remote_dest = (remote_dest or "").strip()
    if not remote_dest or remote_dest.lower() == "off" or not has_rclone():
        return None, None
    if ":" not in remote_dest:
        remote_dest = remote_dest + ":BotVideo"

    fname = os.path.basename(file_path)
    target_dir = remote_dest.rstrip("/")
    target_file = f"{target_dir}/{fname}"
    try:
        r = subprocess.run(
            ["rclone", "copy", file_path, target_dir],
            capture_output=True, text=True, timeout=600,
        )
        if r.returncode != 0:
            return None, None
        r_link = subprocess.run(
            ["rclone", "link", target_file],
            capture_output=True, text=True, timeout=45,
        )
        link = (r_link.stdout or "").strip().splitlines()
        if link and link[-1].startswith(("http://", "https://")):
            return link[-1].strip(), f"Rclone Cloud ({target_dir})"
        return f"Đã lưu lên Cloud: {target_file}", f"Rclone ({target_dir})"
    except Exception:
        return None, None


# ============================ OCR TIẾNG VIỆT (TESSERACT) ============================

def _ensure_tessdata(cache_dir: str) -> Tuple[Optional[str], str]:
    """Đảm bảo có dữ liệu nhận diện tiếng Việt (vie) cho Tesseract."""
    prefix = os.environ.get("PREFIX", "/data/data/com.termux/files/usr")
    sys_tess = os.path.join(prefix, "share", "tessdata")
    if os.path.exists(os.path.join(sys_tess, "vie.traineddata")):
        return None, "vie+eng" if os.path.exists(os.path.join(sys_tess, "eng.traineddata")) else "vie"

    local_tess = os.path.join(cache_dir, "_tessdata")
    os.makedirs(local_tess, exist_ok=True)
    vie_local = os.path.join(local_tess, "vie.traineddata")
    eng_local = os.path.join(local_tess, "eng.traineddata")

    # Copy eng.traineddata có sẵn sang thư mục local nếu cần dùng --tessdata-dir
    if not os.path.exists(eng_local):
        sys_eng = os.path.join(sys_tess, "eng.traineddata")
        if os.path.exists(sys_eng):
            try:
                shutil.copyfile(sys_eng, eng_local)
            except OSError:
                pass
        else:
            try:
                r_e = requests.get(ENG_TESSDATA_URL, timeout=30)
                if r_e.ok and len(r_e.content) > 100_000:
                    with open(eng_local, "wb") as f:
                        f.write(r_e.content)
            except Exception:
                pass

    if not os.path.exists(vie_local):
        try:
            r_v = requests.get(VIE_TESSDATA_URL, timeout=30)
            if r_v.ok and len(r_v.content) > 100_000:
                with open(vie_local, "wb") as f:
                    f.write(r_v.content)
        except Exception:
            pass

    if os.path.exists(vie_local):
        lang = "vie+eng" if os.path.exists(eng_local) else "vie"
        return local_tess, lang
    if os.path.exists(os.path.join(sys_tess, "eng.traineddata")):
        return None, "eng"
    return None, "eng"


def run_ocr_image(image_path: str, cache_dir: str) -> Tuple[bool, str]:
    """Nhận diện chữ Tiếng Việt + Tiếng Anh từ ảnh bằng Tesseract."""
    if not has_tesseract():
        return (
            False,
            "❌ Máy chưa cài Tesseract OCR.\n"
            "💡 Chạy trên Termux: pkg install -y tesseract",
        )
    tess_dir, lang = _ensure_tessdata(cache_dir)
    cmd = ["tesseract", image_path, "stdout", "-l", lang]
    if tess_dir:
        cmd.extend(["--tessdata-dir", tess_dir])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            return False, f"❌ Lỗi OCR: {(r.stderr or r.stdout)[-250:]}"
        txt = (r.stdout or "").strip()
        if not txt:
            return False, "ℹ️ Không phát hiện được chữ nào trong ảnh này."
        return True, txt
    except Exception as e:
        return False, f"❌ Lỗi chạy Tesseract: {e}"


# ============================ QR CODE STUDIO ============================

def generate_qr_image(content: str, out_png: str) -> Tuple[bool, str]:
    """Tạo ảnh mã QR PNG sắc nét bằng segno (pure Python) hoặc qrencode."""
    text = (content or "").strip()
    if not text:
        return False, "Thiếu nội dung tạo QR."

    if has_segno():
        try:
            import segno
            qr = segno.make(text, micro=False)
            qr.save(out_png, kind="png", scale=10, border=3)
            if os.path.exists(out_png):
                return True, ""
        except Exception as e:
            return False, f"Lỗi segno: {e}"

    if shutil.which("qrencode"):
        try:
            r = subprocess.run(
                ["qrencode", "-s", "10", "-m", "3", "-o", out_png, text],
                capture_output=True, text=True, timeout=15,
            )
            if r.returncode == 0 and os.path.exists(out_png):
                return True, ""
            return False, (r.stderr or "Lỗi qrencode")[:200]
        except Exception as e:
            return False, str(e)

    return False, "Chưa cài thư viện tạo QR. Chạy trên Termux: pip install segno"


def decode_qr_image(image_path: str) -> Tuple[bool, str]:
    """Quét và giải mã QR Code / Barcode từ ảnh bằng zbarimg."""
    if not has_zbar():
        return (
            False,
            "❌ Máy chưa cài công cụ đọc mã QR (zbar).\n"
            "💡 Chạy trên Termux: pkg install -y zbar",
        )
    try:
        r = subprocess.run(
            ["zbarimg", "--quiet", image_path],
            capture_output=True, text=True, timeout=20,
        )
        out = (r.stdout or "").strip()
        if not out:
            return False, "ℹ️ Không tìm thấy mã QR hoặc Barcode nào trong ảnh."
        return True, out
    except Exception as e:
        return False, f"❌ Lỗi đọc mã QR: {e}"


# ============================ TEXT-TO-SPEECH (TTS) ============================

def synthesize_tts_mp3(text: str, out_mp3: str, voice: str = "vi-VN-HoaiMyNeural") -> Tuple[bool, str]:
    """Chuyển văn bản thành giọng đọc MP3 (ưu tiên edge-tts Neural, fallback sang gTTS)."""
    clean = (text or "").strip()
    if not clean:
        return False, "Không có văn bản để đọc."
    if len(clean) > 3000:
        clean = clean[:3000]

    # 1. Ưu tiên Microsoft Neural Voice qua edge-tts
    if has_edge_tts():
        try:
            r = subprocess.run(
                ["edge-tts", "--voice", voice, "--text", clean, "--write-media", out_mp3],
                capture_output=True, text=True, timeout=60,
            )
            if r.returncode == 0 and os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 0:
                return True, f"Microsoft Neural ({voice})"
        except Exception:
            pass

    # 2. Dự phòng gTTS (100% pure Python)
    if has_gtts():
        try:
            from gtts import gTTS
            tts = gTTS(text=clean, lang="vi")
            tts.save(out_mp3)
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 0:
                return True, "Google TTS (vi)"
        except Exception as e:
            return False, f"Lỗi gTTS: {e}"

    # 3. Dự phòng cuối: gọi trực tiếp endpoint Google Translate TTS theo đoạn <= 180 ký tự
    try:
        chunks = _split_tts_chunks(clean, max_chars=180)
        with open(out_mp3, "wb") as f:
            for ch in chunks:
                u = (
                    "https://translate.google.com/translate_tts?ie=UTF-8&client=tw-ob&tl=vi&q="
                    + urllib.parse.quote(ch)
                )
                resp = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
                if resp.ok and resp.content:
                    f.write(resp.content)
        if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 0:
            return True, "Google Translate TTS (vi)"
    except Exception as e:
        return False, f"Lỗi tạo giọng nói: {e}"

    return False, "Không tạo được file giọng nói (hãy cài: pip install gtts)."


def _split_tts_chunks(text: str, max_chars: int = 180) -> List[str]:
    words = text.split()
    chunks: List[str] = []
    cur = ""
    for w in words:
        if len(cur) + len(w) + 1 <= max_chars:
            cur = f"{cur} {w}".strip()
        else:
            if cur:
                chunks.append(cur)
            cur = w[:max_chars]
    if cur:
        chunks.append(cur)
    return chunks


# ============================ TERMUX HARDWARE & REMOTE ============================

def _get_ram_info() -> str:
    try:
        mem: Dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    mem[parts[0].rstrip(":")] = int(parts[1])
        total_kb = mem.get("MemTotal", 0)
        avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
        if total_kb > 0:
            used_gb = (total_kb - avail_kb) / (1024 * 1024)
            total_gb = total_kb / (1024 * 1024)
            pct = int(round((total_kb - avail_kb) * 100.0 / total_kb))
            return f"{used_gb:.1f} / {total_gb:.1f} GB ({pct}%)"
    except Exception:
        pass
    return "N/A"


def _get_sys_uptime() -> str:
    try:
        with open("/proc/uptime", "r", encoding="utf-8") as f:
            sec = int(float(f.read().split()[0]))
        d, rem = divmod(sec, 86400)
        h, rem = divmod(rem, 3600)
        m, _ = divmod(rem, 60)
        return f"{d}d {h}h {m}m" if d else f"{h}h {m}m"
    except Exception:
        return "N/A"


def _get_local_ip_and_wifi() -> str:
    ssid = ""
    ip_addr = ""
    if shutil.which("termux-wifi-connectioninfo"):
        try:
            r = subprocess.run(["termux-wifi-connectioninfo"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                d = json.loads(r.stdout or "{}")
                ssid = str(d.get("ssid") or "").strip()
                if ssid == "<unknown ssid>":
                    ssid = ""
                ip_addr = str(d.get("ip") or "").strip()
        except Exception:
            pass
    if not ip_addr or ip_addr == "0.0.0.0":
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(1.0)
            s.connect(("8.8.8.8", 80))
            ip_addr = s.getsockname()[0]
            s.close()
        except Exception:
            ip_addr = "N/A"
    return f"{ssid} ({ip_addr})" if ssid else ip_addr


def build_phone_dashboard(cfg: Dict[str, Any], battery_fn: Callable[[], str],
                          ffmpeg_diag_fn: Callable[[], str]) -> str:
    """Bảng theo dõi phần cứng điện thoại & toàn bộ bộ công cụ tích hợp."""
    try:
        du = shutil.disk_usage(os.path.expanduser("~"))
        disk_str = f"{du.free / (1024**3):.1f} / {du.total / (1024**3):.1f} GB trống"
    except OSError:
        disk_str = "N/A"

    tools_state = [
        f"• ffmpeg: {ffmpeg_diag_fn()}",
        f"• aria2c (16 luồng): {'✅ Bật' if (has_aria2() and cfg.get('USE_ARIA2', True)) else ('⏸ Đang tắt (/turbo)' if has_aria2() else '❌ Chưa cài')}",
        f"• SponsorBlock: {'✅ Bật' if cfg.get('SPONSORBLOCK', False) else '⏸ Tắt (/sponsor)'}",
        f"• Tesseract OCR: {'✅ Có' if has_tesseract() else '❌ Chưa cài'}",
        f"• QR (Tạo/Quét): {'✅' if has_segno() else '❌'} / {'✅' if has_zbar() else '❌'}",
        f"• Giọng đọc TTS: {'✅ edge-tts Neural' if has_edge_tts() else ('✅ gTTS' if has_gtts() else '✅ Google TTS')}",
        f"• Rclone Cloud: {('✅ ' + str(cfg.get('RCLONE_REMOTE'))) if (has_rclone() and cfg.get('RCLONE_REMOTE')) else ('⚪ Chưa gán (/setcloud)' if has_rclone() else '❌ Chưa cài')}",
        f"• Termux:API: {'✅ Có' if shutil.which('termux-battery-status') else '❌ Chưa cài'}",
    ]

    return (
        "📱 TRẠM GIÁM SÁT ĐIỆN THOẠI & TOOLBOX v4\n\n"
        f"🔋 Pin: {battery_fn()}\n"
        f"🧠 RAM: {_get_ram_info()}\n"
        f"💾 Bộ nhớ: {disk_str}\n"
        f"🌐 Mạng / IP: {_get_local_ip_and_wifi()}\n"
        f"⏱ Uptime máy: {_get_sys_uptime()}\n\n"
        "🧰 Trạng thái đồ chơi tích hợp:\n"
        + "\n".join(tools_state)
    )


def termux_get_clipboard() -> Tuple[bool, str]:
    if not shutil.which("termux-clipboard-get"):
        return False, "❌ Cần cài app Termux:API + chạy: pkg install -y termux-api"
    try:
        r = subprocess.run(["termux-clipboard-get"], capture_output=True, text=True, timeout=6)
        if r.returncode != 0:
            return False, f"❌ Lỗi đọc clipboard: {(r.stderr or '')[:150]}"
        txt = r.stdout or ""
        return (True, txt) if txt.strip() else (False, "ℹ️ Clipboard trên điện thoại đang trống.")
    except Exception as e:
        return False, f"❌ Lỗi Termux:API (kiểm tra quyền app Termux:API): {e}"


def termux_set_clipboard(text: str) -> Tuple[bool, str]:
    if not shutil.which("termux-clipboard-set"):
        return False, "❌ Cần cài app Termux:API + chạy: pkg install -y termux-api"
    try:
        r = subprocess.run(["termux-clipboard-set"], input=text, capture_output=True, text=True, timeout=6)
        return (True, "✅ Đã chép vào clipboard điện thoại!") if r.returncode == 0 else (False, "❌ Lỗi ghi clipboard.")
    except Exception as e:
        return False, f"❌ Lỗi Termux:API: {e}"


def termux_speak_loud(text: str) -> Tuple[bool, str]:
    if not shutil.which("termux-tts-speak"):
        return False, "❌ Cần cài app Termux:API + chạy: pkg install -y termux-api"
    try:
        subprocess.Popen(["termux-tts-speak", "-l", "vi", text[:500]])
        return True, "🔊 Đang phát giọng nói ra loa điện thoại!"
    except Exception as e:
        return False, f"❌ Lỗi phát loa: {e}"


def termux_toggle_torch(state: str) -> Tuple[bool, str]:
    if not shutil.which("termux-torch"):
        return False, "❌ Cần cài app Termux:API + chạy: pkg install -y termux-api"
    st = "on" if state.lower() not in ("off", "0", "tat", "tắt") else "off"
    try:
        r = subprocess.run(["termux-torch", st], capture_output=True, text=True, timeout=6)
        if r.returncode == 0:
            return True, f"🔦 Đã {'BẬT' if st == 'on' else 'TẮT'} đèn pin điện thoại."
        return False, f"❌ Lỗi bật đèn pin: {(r.stderr or '')[:150]}"
    except Exception as e:
        return False, f"❌ Lỗi Termux:API: {e}"


def termux_find_phone() -> Tuple[bool, str]:
    if not shutil.which("termux-vibrate"):
        return False, "❌ Cần cài app Termux:API + chạy: pkg install -y termux-api"
    try:
        def _ring():
            for _ in range(3):
                subprocess.run(["termux-vibrate", "-d", "1200", "-f"], capture_output=True, timeout=5)
                time.sleep(0.4)
            if shutil.which("termux-tts-speak"):
                subprocess.run(["termux-tts-speak", "-l", "vi", "Điện thoại của bạn đang ở đây!"], capture_output=True, timeout=10)

        threading.Thread(target=_ring, daemon=True).start()
        return True, "📳 Đang rung máy 3 nhịp + phát tiếng gọi tìm điện thoại!"
    except Exception as e:
        return False, f"❌ Lỗi gọi máy: {e}"


# ============================ HẸN GIỜ TẢI (/hen) ============================

def parse_schedule_time(token: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """
    Hỗ trợ:
    - Khoảng tương đối: 30m, 45p, 2h, 90s
    - Giờ cố định trong ngày (hoặc ngày mai nếu đã qua): 02:00, 23:30
    """
    s = (token or "").strip().lower()
    if not s:
        return None
    base = now or datetime.now()

    m_rel = re.match(r"^(\d+)([smhp])$", s)
    if m_rel:
        val = int(m_rel.group(1))
        unit = m_rel.group(2)
        if val <= 0 or val > 7 * 24 * 60:
            return None
        if unit == "s":
            return base + timedelta(seconds=val)
        if unit in ("m", "p"):
            return base + timedelta(minutes=val)
        if unit == "h":
            return base + timedelta(hours=val)

    m_abs = re.match(r"^(\d{1,2}):(\d{2})$", s)
    if m_abs:
        hh, mm = int(m_abs.group(1)), int(m_abs.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            target = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if target <= base:
                target += timedelta(days=1)
            return target
    return None


class DownloadScheduler:
    """Bộ hẹn giờ tải tự động chạy nền (hỗ trợ lưu SQLite BotDB hoặc file JSON)."""

    def __init__(self, enqueue_cb: Callable[[int, str, str], Any],
                 notify_cb: Callable[[int, str], Any],
                 store_path: Optional[str] = None,
                 db: Any = None):
        self._enqueue_cb = enqueue_cb
        self._notify_cb = notify_cb
        self._store_path = store_path
        self._db = db
        self._items: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._seq = 0
        self._stop = threading.Event()
        if self._db is None:
            self._load()
        self._thread = threading.Thread(target=self._loop, name="scheduler", daemon=True)
        self._thread.start()

    def _load(self) -> None:
        if not self._store_path or not os.path.exists(self._store_path):
            return
        try:
            with open(self._store_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                for it in data:
                    if isinstance(it, dict) and it.get("id") and it.get("url") and it.get("chat_id"):
                        sid = str(it["id"])
                        self._items[sid] = it
                        m = re.match(r"^s(\d+)$", sid)
                        if m:
                            self._seq = max(self._seq, int(m.group(1)))
        except Exception:
            pass

    def _save_locked(self) -> None:
        if not self._store_path:
            return
        try:
            tmp = self._store_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(list(self._items.values()), f, ensure_ascii=False, indent=2)
                f.write("\n")
                f.flush()
            os.replace(tmp, self._store_path)
            try:
                os.chmod(self._store_path, 0o600)
            except OSError:
                pass
        except Exception:
            pass

    def add(self, chat_id: int, run_at: datetime, url: str, mode: str = "best") -> str:
        run_str = run_at.strftime("%H:%M %d/%m")
        if self._db is not None:
            return self._db.add_schedule(chat_id, run_at.timestamp(), run_str, url, mode=mode)
        with self._lock:
            self._seq += 1
            sid = f"s{self._seq}"
            self._items[sid] = {
                "id": sid,
                "chat_id": int(chat_id),
                "run_ts": run_at.timestamp(),
                "run_str": run_str,
                "url": url,
                "mode": mode,
            }
            self._save_locked()
            return sid

    def remove(self, sid: str, chat_id: Optional[int] = None) -> bool:
        if self._db is not None:
            return self._db.remove_schedule(sid, chat_id=chat_id)
        with self._lock:
            it = self._items.get(sid)
            if not it:
                return False
            if chat_id is not None and it["chat_id"] != int(chat_id):
                return False
            self._items.pop(sid, None)
            self._save_locked()
            return True

    def list_for_chat(self, chat_id: int) -> List[Dict[str, Any]]:
        if self._db is not None:
            return self._db.list_schedules(chat_id)
        with self._lock:
            items = [dict(v) for v in self._items.values() if v["chat_id"] == int(chat_id)]
        items.sort(key=lambda x: x["run_ts"])
        return items

    def count_all(self) -> int:
        if self._db is not None:
            return self._db.count_schedules()
        with self._lock:
            return len(self._items)

    def shutdown(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            now_ts = time.time()
            due: List[Dict[str, Any]] = []
            if self._db is not None:
                due = self._db.pop_due_schedules(now_ts)
            else:
                with self._lock:
                    changed = False
                    for sid, it in list(self._items.items()):
                        if it["run_ts"] <= now_ts:
                            due.append(it)
                            self._items.pop(sid, None)
                            changed = True
                    if changed:
                        self._save_locked()
            for it in due:
                try:
                    self._notify_cb(it["chat_id"], f"⏰ Đến giờ hẹn ({it['run_str']})! Bắt đầu tải:\n{it['url']}")
                    self._enqueue_cb(it["chat_id"], it["url"], it["mode"])
                except Exception:
                    pass
            self._stop.wait(3.0)
