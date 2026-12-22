#!/usr/bin/env python3
"""
remote_mod.py — Trạm Phần Cứng Termux:API, Mắt Thần Chống Trộm (Sentry),
Quản Lý Bot Python, Speedtest, Quét Mạng LAN, Safe Shell, Canh Web, RSS YouTube & AutomationEngine.
"""

import hashlib
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

import ui_mod

OTP_KEYWORD_RE = re.compile(
    r"(otp|mã xác|ma xac|verification|verify|mã đăng nhập|mã bảo mật|biến động số dư|passcode|2fa|\bsodu\b|\bgd:\s*[+-])",
    re.IGNORECASE,
)
OTP_CODE_RE = re.compile(r"\b\d{4,8}\b")

DANGEROUS_CMD_PATTERNS = (
    "rm -rf /", "rm -rf ~", "rm -rf *", "mkfs", "dd if=", ":(){", "shutdown", "reboot",
    "bot_video_config.json", "tele_token", "gemini_api_key", "groq_api_key",
    "cookies.txt", "/opt/antigravity/tokens", "chmod -r 777 /",
)

DANGEROUS_CMD_REGEXES = (
    re.compile(r"\|\s*(sh|bash|zsh|dash|ksh|python3?|perl|ruby|node)\b", re.IGNORECASE),
    re.compile(r"\brm\s+-[a-z]*r[a-z]*f\s+(/|~|\*)", re.IGNORECASE),
)

EXCLUDED_SCRIPTS = {"bot_video.py"}


# ============================ BẢO MẬT PHẦN CỨNG ============================

def check_sensitive_access(chat_id: int, cfg: Dict[str, Any]) -> Tuple[bool, str, Optional[dict]]:
    """Mọi lệnh nhạy cảm (Camera/Mic/GPS/SMS/Web/Shell/Bot Manager) đều ép đã /lock + là Admin."""
    allowed = cfg.get("ALLOWED_IDS") or set()
    admins = cfg.get("ADMIN_IDS") or set()
    if not allowed:
        msg = (
            "<b>🔒 CẦN KHÓA BOT TRƯỚC KHI DÙNG</b>\n"
            + ui_mod.quote([
                "Lệnh này điều khiển phần cứng / file / tiến trình của máy.",
                "Hãy bấm nút bên dưới (hoặc gõ <code>/lock</code>) để chỉ mình bạn có quyền dùng!",
            ])
        )
        return False, msg, {"inline_keyboard": [[{"text": "🔒 Khóa Bot Ngay", "callback_data": "tog:lock"}]]}
    if admins and chat_id not in admins:
        return False, "<b>⛔ Chỉ Admin mới được phép thực hiện thao tác này.</b>", None
    if chat_id not in allowed:
        return False, "<b>⛔ Bạn không có quyền truy cập bot này.</b>", None
    return True, "", None


# ============================ PHẦN CỨNG TERMUX:API ============================

def take_camera_photo(out_jpg: str, camera: str = "front") -> Tuple[bool, str]:
    if not shutil.which("termux-camera-photo"):
        return False, "Chưa cài Termux:API (app + lệnh: pkg install -y termux-api)."
    pref = "1" if camera == "front" else "0"
    alt = "0" if pref == "1" else "1"
    for cid in (pref, alt):
        try:
            if os.path.exists(out_jpg):
                os.remove(out_jpg)
            r = subprocess.run(["termux-camera-photo", "-c", cid, out_jpg], capture_output=True, text=True, timeout=20)
            if r.returncode == 0 and os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 1000:
                return True, ""
        except Exception:
            pass
    return False, "Không chụp được ảnh (kiểm tra quyền Camera cho app Termux:API)."


def record_microphone(out_m4a: str, seconds: int = 10) -> Tuple[bool, str]:
    if not shutil.which("termux-microphone-record"):
        return False, "Chưa cài Termux:API (app + lệnh: pkg install -y termux-api)."
    sec = max(3, min(60, int(seconds or 10)))
    try:
        subprocess.run(["termux-microphone-record", "-q"], capture_output=True, timeout=5)
        if os.path.exists(out_m4a):
            os.remove(out_m4a)
        r = subprocess.run(
            ["termux-microphone-record", "-f", out_m4a, "-l", str(sec)],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode != 0:
            return False, (r.stderr or "Lỗi bắt đầu ghi âm")[:200]
        time.sleep(sec + 1.5)
        subprocess.run(["termux-microphone-record", "-q"], capture_output=True, timeout=8)
        if os.path.exists(out_m4a) and os.path.getsize(out_m4a) > 500:
            return True, ""
        return False, "File ghi âm trống (kiểm tra quyền Micro cho app Termux:API)."
    except Exception as e:
        return False, str(e)


def get_gps_location() -> Tuple[bool, Any]:
    if not shutil.which("termux-location"):
        return False, "Chưa cài Termux:API (app + lệnh: pkg install -y termux-api)."
    for provider in ("network", "gps"):
        try:
            r = subprocess.run(
                ["termux-location", "-p", provider, "-r", "once"],
                capture_output=True, text=True, timeout=18,
            )
            if r.returncode == 0 and (r.stdout or "").strip():
                d = json.loads(r.stdout)
                if "latitude" in d and "longitude" in d:
                    return True, d
        except Exception:
            pass
    return False, "Không lấy được GPS (hãy bật Vị trí và cấp quyền cho app Termux:API)."


def get_recent_sms(limit: int = 8) -> Tuple[bool, Any]:
    if not shutil.which("termux-sms-list"):
        return False, "Chưa cài Termux:API (app + lệnh: pkg install -y termux-api)."
    try:
        r = subprocess.run(["termux-sms-list", "-l", str(max(1, min(30, int(limit))))], capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            return False, (r.stderr or "Lỗi đọc SMS")[:200]
        data = json.loads(r.stdout or "[]")
        return True, data if isinstance(data, list) else []
    except Exception as e:
        return False, f"Lỗi đọc SMS (kiểm tra quyền SMS cho Termux:API): {e}"


def is_otp_sms(body: str, sender: str = "") -> bool:
    txt = f"{sender or ''} {body or ''}"
    return bool(OTP_KEYWORD_RE.search(txt) and OTP_CODE_RE.search(body or ""))


def trigger_alarm_siren() -> Tuple[bool, str]:
    """Bật báo động chống trộm max loa + rung liên tục."""
    def _siren():
        if shutil.which("termux-volume"):
            try:
                subprocess.run(["termux-volume", "music", "15"], capture_output=True, timeout=5)
            except Exception:
                pass
        for _ in range(4):
            if shutil.which("termux-vibrate"):
                try:
                    subprocess.run(["termux-vibrate", "-d", "900", "-f"], capture_output=True, timeout=5)
                except Exception:
                    pass
            if shutil.which("termux-tts-speak"):
                try:
                    subprocess.run(
                        ["termux-tts-speak", "-l", "vi", "Cảnh báo! Phát hiện có người chạm vào điện thoại!"],
                        capture_output=True, timeout=8,
                    )
                except Exception:
                    pass
            time.sleep(0.3)

    threading.Thread(target=_siren, daemon=True).start()
    return True, "🚨 Đã hú còi báo động max loa + rung 4 nhịp!"


def read_battery_dict() -> Dict[str, Any]:
    if not shutil.which("termux-battery-status"):
        return {}
    try:
        r = subprocess.run(["termux-battery-status"], capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            return json.loads(r.stdout or "{}")
    except Exception:
        pass
    return {}


def read_accel_magnitude() -> Optional[float]:
    if not shutil.which("termux-sensor"):
        return None
    try:
        r = subprocess.run(
            ["termux-sensor", "-s", "accelerometer", "-n", "1"],
            capture_output=True, text=True, timeout=4,
        )
        if r.returncode == 0 and r.stdout:
            d = json.loads(r.stdout)
            for val in d.values():
                if isinstance(val, dict) and isinstance(val.get("values"), list) and len(val["values"]) >= 3:
                    x, y, z = float(val["values"][0]), float(val["values"][1]), float(val["values"][2])
                    return math.sqrt(x * x + y * y + z * z)
    except Exception:
        pass
    return None


# ============================ QUẢN LÝ BOT PYTHON ============================

def _proc_rss_mb(pid: int) -> float:
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:
        pass
    return 0.0


def discover_python_bots(home_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """Tự quét các file .py chính trong ~ (bỏ qua *_mod.py, bot_video.py, test_*.py) và ghép với PID đang chạy."""
    base = home_dir or os.path.expanduser("~")
    scripts = set()
    try:
        for fn in os.listdir(base):
            full = os.path.join(base, fn)
            if not os.path.isfile(full) or not fn.endswith(".py"):
                continue
            if fn in EXCLUDED_SCRIPTS or fn.endswith("_mod.py") or fn.startswith("test_"):
                continue
            scripts.add(fn)
    except OSError:
        pass

    running_map: Dict[str, Tuple[int, float]] = {}
    try:
        for p_str in os.listdir("/proc"):
            if not p_str.isdigit():
                continue
            pid = int(p_str)
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    cmd = f.read().decode("utf-8", "ignore").replace("\x00", " ")
                if "python" not in cmd:
                    continue
                for fn in re.findall(r"([A-Za-z0-9_.-]+\.py)", cmd):
                    if fn in EXCLUDED_SCRIPTS or fn.endswith("_mod.py") or fn.startswith("test_"):
                        continue
                    scripts.add(fn)
                    running_map[fn] = (pid, _proc_rss_mb(pid))
            except Exception:
                continue
    except OSError:
        pass

    bots = []
    for name in sorted(scripts):
        pid, rss = running_map.get(name, (0, 0.0))
        bots.append({
            "name": name,
            "path": os.path.join(base, name),
            "running": pid > 0,
            "pid": pid,
            "rss_mb": rss,
            "log_path": os.path.join(base, os.path.splitext(name)[0] + ".log"),
        })
    return bots


def start_managed_bot(script_name: str, home_dir: Optional[str] = None) -> Tuple[bool, str]:
    base = home_dir or os.path.expanduser("~")
    safe_name = os.path.basename(script_name)
    if not safe_name.endswith(".py") or safe_name in EXCLUDED_SCRIPTS:
        return False, "Tên script không hợp lệ."
    path = os.path.join(base, safe_name)
    if not os.path.exists(path):
        return False, f"Không tìm thấy {path}."
    log_path = os.path.join(base, os.path.splitext(safe_name)[0] + ".log")
    try:
        lf = open(log_path, "ab")
        proc = subprocess.Popen(
            ["python3", "-u", path],
            cwd=base,
            stdout=lf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        time.sleep(0.8)
        if proc.poll() is not None:
            return False, f"{safe_name} thoát ngay khi bật (mã {proc.returncode}). Xem log để kiểm tra."
        return True, f"▶️ Đã bật {safe_name} (PID {proc.pid})."
    except Exception as e:
        return False, f"Lỗi bật {safe_name}: {e}"


def stop_managed_bot(script_name: str, home_dir: Optional[str] = None) -> Tuple[bool, str]:
    safe_name = os.path.basename(script_name)
    if safe_name in EXCLUDED_SCRIPTS:
        return False, "Không thể dừng bot chính từ chính nó."
    killed = []
    for p_str in os.listdir("/proc"):
        if not p_str.isdigit():
            continue
        pid = int(p_str)
        try:
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().decode("utf-8", "ignore").replace("\x00", " ")
            if "python" in cmd and safe_name in cmd:
                os.kill(pid, signal.SIGTERM)
                killed.append(pid)
        except Exception:
            pass
    if killed:
        time.sleep(0.8)
        return True, f"⏹ Đã dừng {safe_name} (PID {killed})."
    return False, f"{safe_name} hiện không chạy."


def restart_managed_bot(script_name: str, home_dir: Optional[str] = None) -> Tuple[bool, str]:
    stop_managed_bot(script_name, home_dir=home_dir)
    return start_managed_bot(script_name, home_dir=home_dir)


def read_bot_log_tail(script_name: str, lines: int = 20, home_dir: Optional[str] = None) -> str:
    base = home_dir or os.path.expanduser("~")
    safe_name = os.path.basename(script_name)
    log_path = os.path.join(base, os.path.splitext(safe_name)[0] + ".log")
    if not os.path.exists(log_path):
        return f"Chưa có file log: {os.path.basename(log_path)}"
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.readlines()
        tail = "".join(content[-lines:]).strip()
        return tail or "(file log trống)"
    except Exception as e:
        return f"Lỗi đọc log: {e}"


# ============================ MẠNG & SAFE SHELL ============================

def run_cloudflare_speedtest() -> str:
    """Đo Ping + tốc độ tải 10MB từ Cloudflare (không cần cài speedtest-cli)."""
    try:
        t0 = time.time()
        rp = requests.get("https://speed.cloudflare.com/__down?bytes=1", timeout=8)
        rp.raise_for_status()
        ping_ms = (time.time() - t0) * 1000.0

        size_bytes = 10 * 1024 * 1024
        t1 = time.time()
        r = requests.get(f"https://speed.cloudflare.com/__down?bytes={size_bytes}", stream=True, timeout=25)
        r.raise_for_status()
        got = 0
        for chunk in r.iter_content(chunk_size=131072):
            got += len(chunk)
        elapsed = max(0.05, time.time() - t1)
        mbps = (got * 8.0) / (elapsed * 1_000_000.0)
        mbs = got / (elapsed * 1024 * 1024)
        return (
            "<b>🚀 KẾT QUẢ SPEEDTEST (CLOUDFLARE)</b>\n"
            + ui_mod.quote([
                f"📶 Ping RTT: {ui_mod.code(f'{ping_ms:.0f} ms')}",
                f"⬇️ Download: {ui_mod.bold(f'{mbps:.1f} Mbps')} ({mbs:.2f} MB/s)",
                f"📦 Dữ liệu đo: {got / (1024 * 1024):.1f} MB trong {elapsed:.2f}s",
            ])
        )
    except Exception as e:
        return f"<b>❌ Lỗi đo tốc độ mạng:</b> {ui_mod.esc(e)}"


def _get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.0)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


def scan_wifi_lan() -> str:
    """Quét thiết bị đang nối cùng Wi-Fi qua nmap (nếu có) và /proc/net/arp."""
    my_ip = _get_local_ip()
    found: List[Tuple[str, str]] = []

    if my_ip and shutil.which("nmap"):
        subnet = ".".join(my_ip.split(".")[:3]) + ".0/24"
        try:
            r = subprocess.run(["nmap", "-sn", subnet], capture_output=True, text=True, timeout=25)
            cur_ip = ""
            cur_host = ""
            for line in (r.stdout or "").splitlines():
                m = re.search(r"Nmap scan report for (?:([^\s]+) \()?(\d+\.\d+\.\d+\.\d+)\)?", line)
                if m:
                    if cur_ip:
                        found.append((cur_ip, cur_host or "Thiết bị LAN"))
                    cur_host, cur_ip = m.group(1) or "", m.group(2)
                elif "MAC Address:" in line and cur_ip:
                    mac_info = line.split("MAC Address:", 1)[1].strip()
                    found.append((cur_ip, mac_info[:40]))
                    cur_ip = ""
            if cur_ip:
                found.append((cur_ip, cur_host or "Thiết bị LAN"))
        except Exception:
            pass

    if not found and os.path.exists("/proc/net/arp"):
        try:
            with open("/proc/net/arp", "r", encoding="utf-8") as f:
                for line in f.readlines()[1:]:
                    parts = line.split()
                    if len(parts) >= 4 and parts[3] != "00:00:00:00:00:00":
                        found.append((parts[0], parts[3]))
        except OSError:
            pass

    if not found:
        return (
            "<b>📡 QUÉT MẠNG WI-FI LAN</b>\n"
            + ui_mod.quote([
                f"🌐 IP máy bạn: {ui_mod.code(my_ip or 'N/A')}",
                "ℹ️ Android mới hạn chế đọc bảng ARP; cài thêm <code>pkg install nmap</code> để quét sâu hơn.",
            ])
        )
    lines = [f"🌐 IP máy bạn: {ui_mod.code(my_ip or 'N/A')}", f"📱 Tìm thấy <b>{len(found)}</b> thiết bị:"]
    for ip, info in found[:20]:
        tag = " (máy này)" if ip == my_ip else ""
        lines.append(f"• {ui_mod.code(ip)}{tag} — {ui_mod.esc(info)}")
    return "<b>📡 THIẾT BỊ TRONG MẠNG WI-FI</b>\n" + ui_mod.quote(lines)


def is_safe_shell_command(command: str) -> Tuple[bool, str]:
    cmd = (command or "").strip()
    if not cmd:
        return False, "Lệnh trống."
    low = cmd.lower()
    for pat in DANGEROUS_CMD_PATTERNS:
        if pat in low:
            return False, f"Bị chặn vì chứa mẫu nguy hiểm / nhạy cảm: {pat}"
    for rx in DANGEROUS_CMD_REGEXES:
        if rx.search(cmd):
            return False, "Bị chặn vì chứa mẫu thực thi nguy hiểm (pipe vào shell / xóa đệ quy)."
    return True, ""


def run_safe_shell(command: str, cwd: Optional[str] = None, timeout: int = 20) -> Tuple[bool, str]:
    ok, reason = is_safe_shell_command(command)
    if not ok:
        return False, reason
    try:
        r = subprocess.run(
            ["bash", "-lc", command],
            cwd=cwd or os.path.expanduser("~"),
            capture_output=True, text=True, timeout=timeout,
        )
        out = ((r.stdout or "") + ("\n" + r.stderr if r.stderr else "")).strip()
        if not out:
            out = f"(Hoàn tất, exit code {r.returncode})"
        return (r.returncode == 0), out[:3500]
    except subprocess.TimeoutExpired:
        return False, f"Quá thời gian chạy ({timeout}s)."
    except Exception as e:
        return False, str(e)


# ============================ CANH WEB & RSS/YOUTUBE ============================

def fetch_page_fingerprint(url: str) -> Tuple[bool, str, str]:
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (Android 14) Chrome/131.0"}, timeout=15)
        r.raise_for_status()
        txt = re.sub(r"<script[\s\S]*?</script>", " ", r.text, flags=re.I)
        txt = re.sub(r"<style[\s\S]*?</style>", " ", txt, flags=re.I)
        txt = re.sub(r"<[^>]+>", " ", txt)
        txt = re.sub(r"\s+", " ", txt).strip()
        digest = hashlib.sha256(txt.encode("utf-8", errors="ignore")).hexdigest()
        return True, digest, txt[:220]
    except Exception as e:
        return False, "", str(e)


def resolve_rss_feed_url(url: str) -> Tuple[bool, str, str]:
    """Đổi URL kênh YouTube (@handle, /channel/UC...) sang feed XML RSS; hoặc giữ nguyên link RSS/Atom."""
    u = (url or "").strip()
    if any(x in u.lower() for x in (".xml", "/rss", "/feed", "feeds/videos.xml")):
        return True, u, u.split("/")[-1][:40] or "RSS Feed"
    m_ch = re.search(r"youtube\.com/channel/(UC[A-Za-z0-9_-]{20,})", u, re.I)
    if m_ch:
        cid = m_ch.group(1)
        return True, f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", cid
    if "youtube.com/" in u.lower():
        try:
            r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            m_id = re.search(r'"channelId"\s*:\s*"(UC[A-Za-z0-9_-]{20,})"', r.text)
            if not m_id:
                m_id = re.search(r'externalId"\s*:\s*"(UC[A-Za-z0-9_-]{20,})"', r.text)
            m_title = re.search(r"<title>([^<]+)</title>", r.text, re.I)
            if m_id:
                cid = m_id.group(1)
                name = (m_title.group(1).replace("- YouTube", "").strip() if m_title else cid)[:50]
                return True, f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", name
        except Exception as e:
            return False, "", f"Không đọc được kênh YouTube: {e}"
    return True, u, u[:40]


def parse_rss_latest_entry(xml_text: str) -> Optional[Dict[str, str]]:
    """Đọc mục mới nhất từ RSS (<item>) hoặc Atom (<entry>) bằng stdlib XML."""
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return None

    # Atom (YouTube feeds)
    for elem in root.iter():
        if elem.tag.endswith("entry"):
            entry_id = ""
            title = ""
            link = ""
            for child in elem:
                tag = child.tag.split("}")[-1]
                if tag == "id" and child.text:
                    entry_id = child.text.strip()
                elif tag == "title" and child.text:
                    title = child.text.strip()
                elif tag == "link" and child.attrib.get("href"):
                    link = child.attrib["href"].strip()
            if entry_id or link:
                return {"id": entry_id or link, "title": title or "Bài mới", "url": link}

    # RSS 2.0
    for elem in root.iter():
        if elem.tag.endswith("item"):
            entry_id = ""
            title = ""
            link = ""
            for child in elem:
                tag = child.tag.split("}")[-1]
                if tag == "guid" and child.text:
                    entry_id = child.text.strip()
                elif tag == "title" and child.text:
                    title = child.text.strip()
                elif tag == "link" and child.text:
                    link = child.text.strip()
            if entry_id or link:
                return {"id": entry_id or link, "title": title or "Bài mới", "url": link}
    return None


def fetch_latest_rss_entry(feed_url: str) -> Optional[Dict[str, str]]:
    try:
        r = requests.get(feed_url, headers={"User-Agent": "TermuxBotVideo/5.0"}, timeout=15)
        if r.ok and r.text:
            return parse_rss_latest_entry(r.text)
    except Exception:
        pass
    return None


# ============================ AUTOMATION ENGINE ============================

class AutomationEngine:
    """
    Vòng lặp nền duy nhất điều phối toàn bộ tự động hóa nhẹ nhàng cho Termux:
      - Nhắc việc (10s)
      - Mắt Thần Chống Trộm Sentry (5s khi bật)
      - Cảnh báo Pin 95%/15% (3p khi bật)
      - Chuyển tiếp SMS OTP (30s khi bật)
      - Bản tin sáng 07:00 (khi bật)
      - Canh web thay đổi (15p)
      - Theo dõi kênh YouTube/RSS (30p)
    """

    def __init__(self, cfg: Dict[str, Any], db: Any, tg: Any,
                 briefing_fn: Callable[[int], str],
                 tmp_dir: str):
        self.cfg = cfg
        self.db = db
        self.tg = tg
        self.briefing_fn = briefing_fn
        self.tmp_dir = tmp_dir
        self._stop = threading.Event()
        self._last_bat_check = 0.0
        self._bat_high_sent = False
        self._bat_low_sent = False
        self._last_sms_check = 0.0
        self._seen_sms_keys: set = set()
        self._sms_initialized = False
        self._last_briefing_date = ""
        self._last_watch_check = time.time()
        self._last_chan_check = time.time()
        self._sentry_last_charging: Optional[bool] = None
        self._sentry_last_accel: Optional[float] = None
        self._sentry_cooldown_until = 0.0
        self._thread = threading.Thread(target=self._loop, name="automation", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._stop.set()

    def _primary_admin(self) -> Optional[int]:
        admins = sorted(self.cfg.get("ADMIN_IDS") or self.cfg.get("ALLOWED_IDS") or [])
        return admins[0] if admins else None

    def _loop(self) -> None:
        while not self._stop.is_set():
            now = time.time()
            try:
                self._tick_reminders(now)
                self._tick_sentry(now)
                if now - self._last_bat_check >= 180:
                    self._last_bat_check = now
                    self._tick_battery()
                if now - self._last_sms_check >= 30:
                    self._last_sms_check = now
                    self._tick_sms_otp()
                self._tick_briefing()
                if now - self._last_watch_check >= 900:
                    self._last_watch_check = now
                    self._tick_watches()
                if now - self._last_chan_check >= 1800:
                    self._last_chan_check = now
                    self._tick_channels()
            except Exception:
                pass
            self._stop.wait(5.0)

    def _tick_reminders(self, now: float) -> None:
        due = self.db.pop_due_reminders(now)
        for r in due:
            rid = r["id"]
            msg = (
                f"<b>🔔 NHẮC VIỆC ({ui_mod.esc(r['run_str'])})</b>\n"
                + ui_mod.quote([ui_mod.esc(r["content"])])
            )
            kb = {
                "inline_keyboard": [[
                    {"text": "✅ Xong", "callback_data": f"remdone:{rid}"},
                    {"text": "⏰ Hoãn 15p", "callback_data": f"remsnooze:{rid}"},
                ]]
            }
            self.tg.send_text(r["chat_id"], msg, reply_markup=kb)

    def _tick_battery(self) -> None:
        if not self.cfg.get("BATTERY_ALERT", True):
            return
        admin = self._primary_admin()
        if not admin:
            return
        d = read_battery_dict()
        pct = d.get("percentage")
        status = str(d.get("status") or "").upper()
        if pct is None:
            return
        pct = int(pct)
        if status == "CHARGING" and pct >= 95 and not self._bat_high_sent:
            self._bat_high_sent = True
            self.tg.send_text(admin, f"<b>🔋 Pin đã sạc {pct}%!</b> Bạn có thể rút sạc để bảo vệ pin.")
        elif pct <= 88:
            self._bat_high_sent = False

        if status != "CHARGING" and pct <= 15 and not self._bat_low_sent:
            self._bat_low_sent = True
            self.tg.send_text(admin, f"<b>🪫 Cảnh báo pin yếu: {pct}%!</b> Hãy cắm sạc sớm nhé.")
        elif pct >= 25 or status == "CHARGING":
            self._bat_low_sent = False

    def _tick_sms_otp(self) -> None:
        if not self.cfg.get("OTP_FORWARD", False):
            return
        admin = self._primary_admin()
        if not admin or not (self.cfg.get("ALLOWED_IDS") or set()):
            return
        ok, msgs = get_recent_sms(limit=6)
        if not ok or not isinstance(msgs, list):
            return
        if not self._sms_initialized:
            for m in msgs:
                key = f"{m.get('_id', '')}_{m.get('received', '')}"
                self._seen_sms_keys.add(key)
            self._sms_initialized = True
            return
        for m in reversed(msgs):
            key = f"{m.get('_id', '')}_{m.get('received', '')}"
            if key in self._seen_sms_keys:
                continue
            self._seen_sms_keys.add(key)
            body = str(m.get("body") or "")
            sender = str(m.get("number") or m.get("sender") or "Unknown")
            if is_otp_sms(body, sender):
                self.tg.send_text(
                    admin,
                    f"<b>📩 SMS OTP TỪ {ui_mod.esc(sender)}</b>\n"
                    + ui_mod.quote([ui_mod.esc(body)]),
                )

    def _tick_briefing(self) -> None:
        if not self.cfg.get("MORNING_BRIEFING", False):
            return
        admin = self._primary_admin()
        if not admin:
            return
        now_dt = datetime.now()
        today = now_dt.strftime("%Y-%m-%d")
        if now_dt.hour == 7 and now_dt.minute == 0 and self._last_briefing_date != today:
            self._last_briefing_date = today
            threading.Thread(
                target=lambda: self.tg.send_text(admin, self.briefing_fn(admin)),
                daemon=True,
            ).start()

    def _tick_watches(self) -> None:
        for w in self.db.list_watches():
            ok, digest, snippet = fetch_page_fingerprint(w["url"])
            if not ok:
                continue
            if w["last_hash"] and digest != w["last_hash"]:
                self.tg.send_text(
                    w["chat_id"],
                    f"<b>👁 PHÁT HIỆN THAY ĐỔI: {ui_mod.esc(w['name'])}</b>\n"
                    + ui_mod.quote([
                        f"🔗 {ui_mod.esc(w['url'])}",
                        f"📝 {ui_mod.esc(snippet[:200])}",
                    ]),
                )
            self.db.update_watch_state(w["id"], digest, snippet)

    def _tick_channels(self) -> None:
        for ch in self.db.list_channels():
            entry = fetch_latest_rss_entry(ch["feed_url"])
            if not entry:
                continue
            if ch["last_entry_id"] and entry["id"] != ch["last_entry_id"]:
                url = entry["url"]
                kb = {
                    "inline_keyboard": [[
                        {"text": "🎬 Tải Video", "callback_data": f"chdl:best:{url}" if len(url.encode("utf-8")) <= 50 else "ui:media"},
                        {"text": "🔗 Mở link", "url": url},
                    ]]
                } if url.startswith("http") else None
                self.tg.send_text(
                    ch["chat_id"],
                    f"<b>📡 BÀI MỚI TỪ {ui_mod.esc(ch['name'])}</b>\n"
                    + ui_mod.quote([
                        ui_mod.bold(entry["title"]),
                        f"🔗 {ui_mod.esc(url)}",
                    ]),
                    reply_markup=kb,
                )
            self.db.update_channel_entry(ch["id"], entry["id"])

    def _tick_sentry(self, now: float) -> None:
        if not self.cfg.get("SENTRY_MODE", False):
            self._sentry_last_charging = None
            self._sentry_last_accel = None
            return
        admin = self._primary_admin()
        if not admin or not (self.cfg.get("ALLOWED_IDS") or set()):
            return
        if now < self._sentry_cooldown_until:
            return

        reasons: List[str] = []
        bat = read_battery_dict()
        if bat:
            charging = str(bat.get("status") or "").upper() == "CHARGING" or str(bat.get("plugged") or "").upper() not in ("", "UNPLUGGED")
            if self._sentry_last_charging is True and not charging:
                reasons.append("Rút dây sạc đột ngột")
            self._sentry_last_charging = charging

        mag = read_accel_magnitude()
        if mag is not None:
            if self._sentry_last_accel is not None and abs(mag - self._sentry_last_accel) > 2.2:
                reasons.append(f"Rung lắc / di chuyển ({abs(mag - self._sentry_last_accel):.1f} m/s²)")
            self._sentry_last_accel = mag

        if reasons:
            self._sentry_cooldown_until = now + 90
            threading.Thread(
                target=self._fire_sentry_alert,
                args=(admin, " • ".join(reasons)),
                daemon=True,
            ).start()

    def _fire_sentry_alert(self, admin: int, reason: str) -> None:
        kb = {
            "inline_keyboard": [
                [
                    {"text": "🚨 Hú còi max loa", "callback_data": "sentry:siren"},
                    {"text": "📸 Chụp thêm", "callback_data": "sentry:cam"},
                ],
                [{"text": "🛑 Tắt Sentry", "callback_data": "sentry:off"}],
            ]
        }
        self.tg.send_text(
            admin,
            f"<b>🛡 CẢNH BÁO CHỐNG TRỘM (SENTRY)!</b>\n"
            + ui_mod.quote([
                f"⚠️ Phát hiện: <b>{ui_mod.esc(reason)}</b>",
                f"⏱ Lúc: {ui_mod.code(datetime.now().strftime('%H:%M:%S %d/%m'))}",
                "Đang tự động chụp camera trước + lấy GPS + ghi âm 10s...",
            ]),
            reply_markup=kb,
        )
        ts = int(time.time())
        jpg = os.path.join(self.tmp_dir, f"sentry_{ts}.jpg")
        ok_cam, _ = take_camera_photo(jpg, camera="front")
        if ok_cam:
            self.tg.send_photo(admin, jpg, caption="📸 Ảnh camera trước lúc phát hiện xâm nhập", reply_markup=kb)
            try:
                os.remove(jpg)
            except OSError:
                pass
        ok_gps, gps = get_gps_location()
        if ok_gps and isinstance(gps, dict):
            self.tg.send_location(admin, gps["latitude"], gps["longitude"])
        m4a = os.path.join(self.tmp_dir, f"sentry_{ts}.m4a")
        ok_mic, _ = record_microphone(m4a, seconds=10)
        if ok_mic:
            self.tg.send_audio(admin, m4a, caption="🎤 Âm thanh môi trường (10s)")
            try:
                os.remove(m4a)
            except OSError:
                pass
