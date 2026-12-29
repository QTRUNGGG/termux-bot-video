#!/usr/bin/env python3
"""
remote_mod.py — Quản lý Bot song song (systemd + Python đa thư mục),
Speedtest, Safe Shell, Canh Web, RSS YouTube & AutomationEngine cho VPS Linux (Debian 12).
"""

import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

import ui_mod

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
EXCLUDED_SERVICES = {"bot-video.service"}
SYSTEMD_DIR = "/etc/systemd/system"
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))

_BOT_REGISTRY: Dict[str, Dict[str, Any]] = {}
_BOT_REGISTRY_LOCK = threading.Lock()


# ============================ BẢO MẬT HỆ THỐNG ============================

def check_sensitive_access(chat_id: int, cfg: Dict[str, Any]) -> Tuple[bool, str, Optional[dict]]:
    """Mọi lệnh nhạy cảm (Web/Shell/Bot Manager) đều ép đã /lock + là Admin."""
    allowed = cfg.get("ALLOWED_IDS") or set()
    admins = cfg.get("ADMIN_IDS") or set()
    if not allowed:
        msg = (
            "<b>🔒 CẦN KHÓA BOT TRƯỚC KHI DÙNG</b>\n"
            + ui_mod.quote([
                "Lệnh này điều khiển hệ thống / file / tiến trình trên VPS.",
                "Hãy bấm nút bên dưới (hoặc gõ <code>/lock</code>) để chỉ mình bạn có quyền dùng!",
            ])
        )
        return False, msg, {"inline_keyboard": [[{"text": "🔒 Khóa Bot Ngay", "callback_data": "tog:lock"}]]}
    if admins and chat_id not in admins:
        return False, "<b>⛔ Chỉ Admin mới được phép thực hiện thao tác này.</b>", None
    if chat_id not in allowed:
        return False, "<b>⛔ Bạn không có quyền truy cập bot này.</b>", None
    return True, "", None


# ============================ QUẢN LÝ BOT SONG SONG ============================

def _proc_rss_mb(pid: int) -> float:
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:
        pass
    return 0.0


def _detect_python_for_script(script_path: str) -> str:
    """Tìm venv gần nhất cạnh script hoặc thư mục cha; fallback python3 hệ thống."""
    cur = os.path.dirname(os.path.abspath(script_path))
    checked = 0
    while cur and checked < 4:
        for rel in ("venv/bin/python3", ".venv/bin/python3", "venv/bin/python", ".venv/bin/python"):
            cand = os.path.join(cur, rel)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
        checked += 1
    return shutil.which("python3") or sys.executable or "python3"


def _is_excluded_script(name: str) -> bool:
    base = os.path.basename(name)
    return base in EXCLUDED_SCRIPTS or base.endswith("_mod.py") or base.startswith("test_")


def _extract_python_script_from_cmdline(pid: int) -> Optional[str]:
    """Phân tích /proc/<pid>/cmdline để lấy đường dẫn tuyệt đối script .py đang chạy."""
    try:
        raw = open(f"/proc/{pid}/cmdline", "rb").read()
        args = [a.decode("utf-8", "ignore") for a in raw.split(b"\x00") if a]
    except Exception:
        return None
    if not args:
        return None

    exe = os.path.basename(args[0]).lower()
    idx = 1
    if exe == "env" and len(args) > 1:
        exe = os.path.basename(args[1]).lower()
        idx = 2
    if not exe.startswith("python"):
        return None

    skip_next = False
    script_arg = ""
    for a in args[idx:]:
        if skip_next:
            skip_next = False
            continue
        if a in ("-m", "-c"):
            return None
        if a in ("-W", "-X", "-Q"):
            skip_next = True
            continue
        if a.startswith("-"):
            continue
        if a.endswith(".py"):
            script_arg = a
            break
        # Đối số không phải flag đầu tiên không kết thúc bằng .py
        return None

    if not script_arg:
        return None
    if os.path.isabs(script_arg):
        return os.path.abspath(script_arg)
    try:
        cwd = os.readlink(f"/proc/{pid}/cwd")
        return os.path.abspath(os.path.join(cwd, script_arg))
    except Exception:
        return os.path.abspath(script_arg)


def _discover_systemd_services(systemd_dir: str = SYSTEMD_DIR) -> Tuple[List[Dict[str, Any]], set]:
    """Quét custom .service trong /etc/systemd/system/ (bỏ bot-video.service, template, symlink hệ thống)."""
    services: List[Dict[str, Any]] = []
    managed_pids: set = set()
    if not os.path.isdir(systemd_dir):
        return services, managed_pids
    has_systemctl = shutil.which("systemctl") is not None

    try:
        entries = sorted(os.listdir(systemd_dir))
    except OSError:
        return services, managed_pids

    for unit in entries:
        if not unit.endswith(".service"):
            continue
        if unit in EXCLUDED_SERVICES or "@" in unit:
            continue
        full = os.path.join(systemd_dir, unit)
        if os.path.islink(full):
            real = os.path.realpath(full)
            if (
                real == "/dev/null"
                or real.startswith("/lib/systemd/system")
                or real.startswith("/usr/lib/systemd/system")
            ):
                continue
        if not os.path.isfile(full):
            continue

        active_state = "unknown"
        main_pid = 0
        mem_current_bytes = 0
        if has_systemctl:
            try:
                r = subprocess.run(
                    ["systemctl", "show", unit, "--property=ActiveState,MainPID,MemoryCurrent"],
                    capture_output=True, text=True, timeout=6,
                )
                if r.returncode == 0:
                    for line in (r.stdout or "").splitlines():
                        if "=" not in line:
                            continue
                        k, v = line.split("=", 1)
                        v = v.strip()
                        if k == "ActiveState":
                            active_state = v or "unknown"
                        elif k == "MainPID" and v.isdigit():
                            main_pid = int(v)
                        elif k == "MemoryCurrent" and v.isdigit():
                            val = int(v)
                            if 0 < val < 10**15:
                                mem_current_bytes = val
            except Exception:
                pass

        rss_mb = _proc_rss_mb(main_pid) if main_pid > 0 else 0.0
        if rss_mb == 0.0 and mem_current_bytes > 0:
            rss_mb = round(mem_current_bytes / (1024.0 * 1024.0), 1)
        if main_pid > 0:
            managed_pids.add(main_pid)

        services.append({
            "name": unit,
            "kind": "systemd",
            "path": full,
            "running": active_state == "active",
            "state": active_state,
            "pid": main_pid,
            "rss_mb": rss_mb,
            "log_path": f"journalctl:{unit}",
        })

    return services, managed_pids


def _pid_in_systemd_units(pid: int, unit_names: set) -> bool:
    if not unit_names:
        return False
    try:
        with open(f"/proc/{pid}/cgroup", "r", encoding="utf-8", errors="ignore") as f:
            cg = f.read()
    except OSError:
        return False
    for unit in unit_names:
        if f"/{unit}" in cg:
            return True
    return False


def discover_python_bots(home_dir: Optional[str] = None,
                         root_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Gộp custom systemd services + tiến trình Python phụ ở mọi thư mục + script .py lẻ trong ~ và ROOT_DIR.
    Lưu bảng tra cứu nội bộ có lock để chống path traversal khi bật/tắt/xem log.
    """
    services, systemd_pids = _discover_systemd_services()
    systemd_units = set(EXCLUDED_SERVICES) | {s["name"] for s in services}
    script_paths: Dict[str, Tuple[int, float]] = {}  # abs_path -> (pid, rss_mb)
    my_pid = os.getpid()

    # 1. Quét script .py lẻ trong ~ và ROOT_DIR
    scan_dirs = [home_dir or os.path.expanduser("~")]
    rd = root_dir if root_dir is not None else ROOT_DIR
    if rd and os.path.abspath(rd) != os.path.abspath(scan_dirs[0]):
        scan_dirs.append(rd)

    for base in scan_dirs:
        if not os.path.isdir(base):
            continue
        try:
            for fn in os.listdir(base):
                full = os.path.abspath(os.path.join(base, fn))
                if not os.path.isfile(full) or not fn.endswith(".py"):
                    continue
                if _is_excluded_script(fn):
                    continue
                script_paths.setdefault(full, (0, 0.0))
        except OSError:
            pass

    # 2. Quét /proc/*/cmdline tìm tiến trình Python phụ ở mọi thư mục
    try:
        for p_str in os.listdir("/proc"):
            if not p_str.isdigit():
                continue
            pid = int(p_str)
            if pid == my_pid or pid in systemd_pids:
                continue
            if _pid_in_systemd_units(pid, systemd_units):
                continue
            abs_script = _extract_python_script_from_cmdline(pid)
            if not abs_script or _is_excluded_script(abs_script):
                continue
            script_paths[abs_script] = (pid, _proc_rss_mb(pid))
    except OSError:
        pass

    # Đếm basename để chỉ disambiguate khi trùng tên
    base_counts: Dict[str, int] = {}
    for sp in script_paths:
        bn = os.path.basename(sp)
        base_counts[bn] = base_counts.get(bn, 0) + 1

    py_bots: List[Dict[str, Any]] = []
    for sp in sorted(script_paths):
        pid, rss = script_paths[sp]
        bn = os.path.basename(sp)
        if base_counts.get(bn, 0) > 1:
            parent_bn = os.path.basename(os.path.dirname(sp)) or "root"
            disp_name = f"{parent_bn}/{bn}"
        else:
            disp_name = bn
        py_bin = _detect_python_for_script(sp)
        log_path = os.path.join(os.path.dirname(sp), os.path.splitext(bn)[0] + ".log")
        py_bots.append({
            "name": disp_name,
            "kind": "python",
            "path": sp,
            "python": py_bin,
            "running": pid > 0,
            "pid": pid,
            "rss_mb": rss,
            "log_path": log_path,
        })

    combined = services + py_bots
    with _BOT_REGISTRY_LOCK:
        _BOT_REGISTRY.clear()
        for item in combined:
            name = item["name"]
            if len(f"botctl:restart:{name}".encode("utf-8")) <= 64:
                cb_key = name
            else:
                cb_key = f"id_{hashlib.sha1(name.encode('utf-8')).hexdigest()[:10]}"
            item["cb_key"] = cb_key
            _BOT_REGISTRY[name] = dict(item)
            if cb_key != name:
                _BOT_REGISTRY[cb_key] = dict(item)
    return combined


def _resolve_bot_entry(name: str, home_dir: Optional[str] = None) -> Optional[Dict[str, Any]]:
    raw = (name or "").strip()
    if not raw or "\x00" in raw or ".." in raw.split("/"):
        return None
    if raw in EXCLUDED_SCRIPTS or raw in EXCLUDED_SERVICES:
        return None

    with _BOT_REGISTRY_LOCK:
        entry = _BOT_REGISTRY.get(raw)
        if entry:
            return dict(entry)

    # Refresh registry (hỗ trợ trường hợp gọi trực tiếp hoặc mới tạo script/service)
    discover_python_bots(home_dir=home_dir)
    with _BOT_REGISTRY_LOCK:
        entry = _BOT_REGISTRY.get(raw)
        if entry:
            return dict(entry)
    return None


def start_managed_bot(name: str, home_dir: Optional[str] = None) -> Tuple[bool, str]:
    entry = _resolve_bot_entry(name, home_dir=home_dir)
    if not entry:
        return False, f"Không tìm thấy bot/service hợp lệ: {name}."

    if entry["kind"] == "systemd":
        unit = entry["name"]
        if not shutil.which("systemctl"):
            return False, "Máy không có systemctl."
        try:
            r = subprocess.run(["systemctl", "start", unit], capture_output=True, text=True, timeout=20)
            if r.returncode == 0:
                return True, f"▶️ Đã bật service {unit}."
            return False, f"Lỗi bật {unit}: {(r.stderr or r.stdout or '')[:200]}"
        except Exception as e:
            return False, f"Lỗi bật {unit}: {e}"

    path = entry["path"]
    safe_name = entry["name"]
    if not path.endswith(".py") or _is_excluded_script(path):
        return False, "Tên script không hợp lệ."
    if not os.path.isfile(path):
        return False, f"Không tìm thấy {path}."

    py_bin = entry.get("python") or _detect_python_for_script(path)
    cwd = os.path.dirname(path) or (home_dir or os.path.expanduser("~"))
    log_path = entry["log_path"]
    try:
        with open(log_path, "ab") as lf:
            proc = subprocess.Popen(
                [py_bin, "-u", path],
                cwd=cwd,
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


def stop_managed_bot(name: str, home_dir: Optional[str] = None) -> Tuple[bool, str]:
    entry = _resolve_bot_entry(name, home_dir=home_dir)
    if not entry:
        return False, f"Không tìm thấy bot/service hợp lệ: {name}."

    if entry["kind"] == "systemd":
        unit = entry["name"]
        if not shutil.which("systemctl"):
            return False, "Máy không có systemctl."
        try:
            r = subprocess.run(["systemctl", "stop", unit], capture_output=True, text=True, timeout=20)
            if r.returncode == 0:
                return True, f"⏹ Đã dừng service {unit}."
            return False, f"Lỗi dừng {unit}: {(r.stderr or r.stdout or '')[:200]}"
        except Exception as e:
            return False, f"Lỗi dừng {unit}: {e}"

    target_path = os.path.abspath(entry["path"])
    safe_name = entry["name"]
    if _is_excluded_script(target_path):
        return False, "Không thể dừng bot chính từ chính nó."
    killed = []
    my_pid = os.getpid()
    for p_str in os.listdir("/proc"):
        if not p_str.isdigit():
            continue
        pid = int(p_str)
        if pid == my_pid:
            continue
        abs_script = _extract_python_script_from_cmdline(pid)
        if abs_script and os.path.abspath(abs_script) == target_path:
            try:
                os.kill(pid, signal.SIGTERM)
                killed.append(pid)
            except Exception:
                pass
    if killed:
        time.sleep(0.8)
        return True, f"⏹ Đã dừng {safe_name} (PID {killed})."
    return False, f"{safe_name} hiện không chạy."


def restart_managed_bot(name: str, home_dir: Optional[str] = None) -> Tuple[bool, str]:
    entry = _resolve_bot_entry(name, home_dir=home_dir)
    if not entry:
        return False, f"Không tìm thấy bot/service hợp lệ: {name}."
    if entry["kind"] == "systemd":
        unit = entry["name"]
        if not shutil.which("systemctl"):
            return False, "Máy không có systemctl."
        try:
            r = subprocess.run(["systemctl", "restart", unit], capture_output=True, text=True, timeout=25)
            if r.returncode == 0:
                return True, f"🔄 Đã restart service {unit}."
            return False, f"Lỗi restart {unit}: {(r.stderr or r.stdout or '')[:200]}"
        except Exception as e:
            return False, f"Lỗi restart {unit}: {e}"
    stop_managed_bot(name, home_dir=home_dir)
    return start_managed_bot(name, home_dir=home_dir)


def read_bot_log_tail(name: str, lines: int = 20, home_dir: Optional[str] = None) -> str:
    entry = _resolve_bot_entry(name, home_dir=home_dir)
    if not entry:
        return f"Không tìm thấy bot/service hợp lệ: {name}"

    if entry["kind"] == "systemd":
        unit = entry["name"]
        if not shutil.which("journalctl"):
            return "Máy không có journalctl để đọc log systemd."
        try:
            r = subprocess.run(
                ["journalctl", "-u", unit, "-n", str(max(1, min(200, int(lines)))), "--no-pager"],
                capture_output=True, text=True, timeout=10,
            )
            out = (r.stdout or r.stderr or "").strip()
            return out or "(journalctl không có log)"
        except Exception as e:
            return f"Lỗi đọc journalctl {unit}: {e}"

    log_path = entry["log_path"]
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
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0"}, timeout=15)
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
        r = requests.get(feed_url, headers={"User-Agent": "VPSBotVideo/5.0"}, timeout=15)
        if r.ok and r.text:
            return parse_rss_latest_entry(r.text)
    except Exception:
        pass
    return None


# ============================ AUTOMATION ENGINE ============================

class AutomationEngine:
    """
    Vòng lặp nền duy nhất điều phối toàn bộ tự động hóa nhẹ nhàng trên VPS:
      - Nhắc việc (5s)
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
        self._last_briefing_date = ""
        self._last_watch_check = time.time()
        self._last_chan_check = time.time()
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
