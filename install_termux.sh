#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

RAW_BASE="https://raw.githubusercontent.com/QTRUNGGG/termux-bot-video/main"
BOT_FILE="$HOME/bot_video.py"
TOOLS_FILE="$HOME/tools_mod.py"
BACKUP_FILE="$HOME/bot_video.py.bak"
CONFIG_FILE="$HOME/bot_video_config.json"
LOG_FILE="$HOME/bot_video.log"

echo "=================================================="
echo "  Cai dat / Nang cap Sieu Bot Termux Studio v4"
echo "=================================================="

# 1. Cai bo cong cu he thong Termux (ffmpeg, aria2, tesseract, zbar, termux-api)
if command -v pkg >/dev/null 2>&1; then
  echo "[1/6] Kiem tra & cai goi cong cu Termux (ffmpeg, aria2, tesseract, zbar, termux-api)..."
  NEED_PKGS=()
  ffmpeg -version >/dev/null 2>&1 || NEED_PKGS+=("ffmpeg")
  command -v aria2c >/dev/null 2>&1 || NEED_PKGS+=("aria2")
  command -v tesseract >/dev/null 2>&1 || NEED_PKGS+=("tesseract")
  command -v zbarimg >/dev/null 2>&1 || NEED_PKGS+=("zbar")
  command -v termux-battery-status >/dev/null 2>&1 || NEED_PKGS+=("termux-api")
  command -v curl >/dev/null 2>&1 || NEED_PKGS+=("curl")

  if [ "${#NEED_PKGS[@]}" -gt 0 ]; then
    echo "  -> Dang cai them: ${NEED_PKGS[*]}"
    pkg install -y "${NEED_PKGS[@]}" || (pkg update -y && pkg install -y "${NEED_PKGS[@]}") || \
      echo "  -> CANH BAO: Mot so goi can chay 'pkg upgrade -y' truoc. Bot van chay binh thuong!"
  else
    echo "  -> Du bo ffmpeg, aria2, tesseract, zbar, termux-api!"
  fi

  # Tai goi nhan dien chu Tieng Viet (vie.traineddata) cho Tesseract neu chua co
  TESS_DIR="${PREFIX:-/data/data/com.termux/files/usr}/share/tessdata"
  if [ -d "$TESS_DIR" ] && [ ! -f "$TESS_DIR/vie.traineddata" ]; then
    echo "  -> Dang tai du lieu OCR Tieng Viet (vie.traineddata)..."
    curl -fsSL "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/vie.traineddata" \
      -o "$TESS_DIR/vie.traineddata" || true
  fi
else
  echo "[1/6] Khong thay lenh pkg (bo qua buoc cai goi Termux)."
fi

# 2. Cap nhat thu vien Python (100% pure-Python + edge-tts tuy chon)
echo "[2/6] Dang cap nhat yt-dlp, gallery-dl, gtts, segno, requests..."
python3 -m pip install -U --quiet requests yt-dlp gallery-dl gtts segno || \
  python3 -m pip install -U requests yt-dlp gtts segno
echo "  -> Dang thu cai them edge-tts (giong doc Microsoft Hoai My / Nam Minh)..."
python3 -m pip install -U --quiet edge-tts >/dev/null 2>&1 || true

# 3. Backup ban cu va dong bo bot_video_config.json
echo "[3/6] Kiem tra & dong bo cau hinh bot_video_config.json..."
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
    "USE_ARIA2": True,
    "SPONSORBLOCK": False,
    "TTS_VOICE": "vi-VN-HoaiMyNeural",
    "RCLONE_REMOTE": "",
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

# 4. Tai tools_mod.py va bot_video.py ban v4
echo "[4/6] Dang tai tools_mod.py & bot_video.py ban v4..."
curl -fsSL "$RAW_BASE/tools_mod.py" -o "${TOOLS_FILE}.new"
curl -fsSL "$RAW_BASE/bot_video.py" -o "${BOT_FILE}.new"
if [ ! -s "${TOOLS_FILE}.new" ] || [ ! -s "${BOT_FILE}.new" ]; then
  echo "LOI: Tai ma nguon v4 that bai!"
  rm -f "${TOOLS_FILE}.new" "${BOT_FILE}.new"
  exit 1
fi
mv "${TOOLS_FILE}.new" "$TOOLS_FILE"
mv "${BOT_FILE}.new" "$BOT_FILE"
chmod +x "$BOT_FILE"

# 5. Dung bot cu va vong lap start_bot.sh cu (chong trung tien trinh 409 Conflict)
echo "[5/6] Dang dung tien trinh bot cu & watchdog cu (neu co)..."
python3 - <<'PYEOF'
import os, signal, time
my_pid = os.getpid()
my_ppid = os.getppid()
killed = []
for pid_str in os.listdir("/proc"):
    if not pid_str.isdigit():
        continue
    pid = int(pid_str)
    if pid in (my_pid, my_ppid):
        continue
    try:
        cmd = open(f"/proc/{pid}/cmdline", "rb").read().decode("utf-8", "ignore").replace("\x00", " ")
        if ("bot_video.py" in cmd or "start_bot.sh" in cmd) and "install_termux" not in cmd:
            os.kill(pid, signal.SIGTERM)
            killed.append(pid)
    except Exception:
        pass
if killed:
    print("  -> Da dung PID:", killed)
    time.sleep(1.5)
PYEOF

# 6. Dong bo script tu khoi dong ~/.termux/boot/start_bot.sh & chay ngam Sieu Bot v4.1
echo "[6/6] Dang cap nhat ~/.termux/boot/start_bot.sh & khoi dong Sieu Bot v4.1..."
mkdir -p "$HOME/.termux/boot"
cat <<'BOOTEOF' > "$HOME/.termux/boot/start_bot.sh"
#!/data/data/com.termux/files/usr/bin/bash
command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock || true

if [ -f "$HOME/bot_video.pid" ]; then
  OLD_PID=$(cat "$HOME/bot_video.pid" 2>/dev/null || true)
  if [ -n "$OLD_PID" ] && [ -d "/proc/$OLD_PID" ]; then
    if tr '\0' ' ' < "/proc/$OLD_PID/cmdline" 2>/dev/null | grep -q "bot_video.py"; then
      exit 0
    fi
  fi
fi

nohup bash -c '
  while true; do
    python3 -u "$HOME/bot_video.py" >> "$HOME/bot_video.log" 2>&1
    sleep 5
  done
' >/dev/null 2>&1 &
BOOTEOF
chmod +x "$HOME/.termux/boot/start_bot.sh"

"$HOME/.termux/boot/start_bot.sh"
sleep 2

echo "--------------------------------------------------"
echo "Log khoi dong ($LOG_FILE):"
tail -n 12 "$LOG_FILE" || true
echo "--------------------------------------------------"
echo "XONG! Mo Telegram bam /start hoac /menu de hien ban phim 4 o vuong v4.1!"
