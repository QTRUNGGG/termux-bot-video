#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

RAW_BASE="https://raw.githubusercontent.com/QTRUNGGG/termux-bot-video/main"
BOT_FILE="$HOME/bot_video.py"
BACKUP_FILE="$HOME/bot_video.py.bak"
CONFIG_FILE="$HOME/bot_video_config.json"
LOG_FILE="$HOME/bot_video.log"

echo "============================================"
echo "  Cai dat / Nang cap Bot Video Termux v2"
echo "============================================"

# 1. Cai ffmpeg va curl neu chua co hoac bi loi thu vien
if command -v pkg >/dev/null 2>&1; then
  if ! ffmpeg -version >/dev/null 2>&1; then
    echo "[1/5] Dang cai / sua ffmpeg..."
    pkg install -y ffmpeg || (pkg update -y && pkg install -y ffmpeg) || echo "  -> CANH BAO: Khong tu cai duoc ffmpeg (bot van chay duoc che do du phong m4a/mp4; chay 'pkg upgrade -y && pkg install -y ffmpeg' de dung du MP3/1080p)."
  else
    echo "[1/5] ffmpeg hoat dong binh thuong."
  fi
  if ! command -v curl >/dev/null 2>&1; then
    pkg install -y curl || true
  fi
else
  echo "[1/5] Khong thay lenh pkg (bo qua buoc cai ffmpeg)."
fi

# 2. Cap nhat thu vien Python can thiet
echo "[2/5] Dang cap nhat requests, yt-dlp, gallery-dl..."
python3 -m pip install -U --quiet requests yt-dlp gallery-dl || python3 -m pip install -U requests yt-dlp

# 3. Backup ban cu va trich xuat TELE_TOKEN sang bot_video_config.json
echo "[3/5] Kiem tra & tao cau hinh bot_video_config.json..."
if [ -f "$BOT_FILE" ] && [ ! -f "$BACKUP_FILE" ]; then
  cp "$BOT_FILE" "$BACKUP_FILE"
  echo "  -> Da backup ban cu vao $BACKUP_FILE"
fi

python3 - "$BOT_FILE" "$BACKUP_FILE" "$CONFIG_FILE" <<'PYEOF'
import json, os, re, sys

bot_file, bak_file, cfg_file = sys.argv[1], sys.argv[2], sys.argv[3]

cfg = {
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

if os.path.exists(cfg_file):
    try:
        with open(cfg_file, "r", encoding="utf-8") as f:
            old = json.load(f)
        if isinstance(old, dict):
            cfg.update(old)
    except Exception:
        pass

if not cfg.get("TELE_TOKEN") or cfg.get("TELE_TOKEN") == "YOUR_BOT_TOKEN_HERE":
    for src in (bot_file, bak_file):
        if os.path.exists(src):
            try:
                txt = open(src, "r", encoding="utf-8", errors="ignore").read()
                m = re.search(r'TELE_TOKEN\s*=\s*["\']([^"\']+)["\']', txt)
                if m and ":" in m.group(1):
                    cfg["TELE_TOKEN"] = m.group(1).strip()
                    print(f"  -> Da tu dong lay TELE_TOKEN tu {os.path.basename(src)}")
                    break
            except Exception:
                pass

tmp = cfg_file + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
    f.write("\n")
os.replace(tmp, cfg_file)
try:
    os.chmod(cfg_file, 0o600)
except OSError:
    pass

if cfg["TELE_TOKEN"]:
    print("  -> Cau hinh OK (da co TELE_TOKEN).")
else:
    print("  -> CANH BAO: Chua tim thay TELE_TOKEN! Hay dien vao ~/bot_video_config.json.")
PYEOF

# 4. Tai ban bot_video.py moi
echo "[4/5] Dang tai bot_video.py ban v2..."
curl -fsSL "$RAW_BASE/bot_video.py" -o "${BOT_FILE}.new"
if [ ! -s "${BOT_FILE}.new" ]; then
  echo "LOI: Tai bot_video.py that bai!"
  rm -f "${BOT_FILE}.new"
  exit 1
fi
mv "${BOT_FILE}.new" "$BOT_FILE"
chmod +x "$BOT_FILE"

# 5. Dung bot cu va khoi dong lai bot moi
echo "[5/5] Dang khoi dong lai bot chay ngam..."
python3 - <<'PYEOF'
import os, signal, time
my_pid = os.getpid()
killed = []
for pid_str in os.listdir("/proc"):
    if not pid_str.isdigit():
        continue
    pid = int(pid_str)
    if pid == my_pid:
        continue
    try:
        cmd = open(f"/proc/{pid}/cmdline", "rb").read().decode("utf-8", "ignore").replace("\x00", " ")
        if "python" in cmd and "bot_video.py" in cmd:
            os.kill(pid, signal.SIGTERM)
            killed.append(pid)
    except Exception:
        pass
if killed:
    print("  -> Da dung tien trinh bot cu:", killed)
    time.sleep(1.5)
PYEOF

command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock || true
nohup python3 -u "$BOT_FILE" > "$LOG_FILE" 2>&1 &
sleep 2

echo "--------------------------------------------"
echo "Log khoi dong ($LOG_FILE):"
tail -n 10 "$LOG_FILE" || true
echo "--------------------------------------------"
echo "XONG! Hay mo Telegram va gui /status hoac /myid cho bot de kiem tra."
