#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

RAW_BASE="https://raw.githubusercontent.com/QTRUNGGG/termux-bot-video/main"
BOT_FILE="$HOME/bot_video.py"
BACKUP_FILE="$HOME/bot_video.py.bak"
CONFIG_FILE="$HOME/bot_video_config.json"
LOG_FILE="$HOME/bot_video.log"

PY_MODULES=(
  "bot_video.py"
  "ui_mod.py"
  "db_mod.py"
  "tools_mod.py"
  "studio_mod.py"
  "life_mod.py"
  "remote_mod.py"
  "web_mod.py"
  "ai_mod.py"
)

echo "=================================================="
echo "  Cai dat / Nang cap Sieu Bot Termux v5 GOD-MODE"
echo "=================================================="

# 1. Cai bo cong cu he thong Termux
if command -v pkg >/dev/null 2>&1; then
  echo "[1/6] Kiem tra & cai goi cong cu Termux..."
  NEED_CORE=()
  ffmpeg -version >/dev/null 2>&1 || NEED_CORE+=("ffmpeg")
  command -v aria2c >/dev/null 2>&1 || NEED_CORE+=("aria2")
  command -v tesseract >/dev/null 2>&1 || NEED_CORE+=("tesseract")
  command -v zbarimg >/dev/null 2>&1 || NEED_CORE+=("zbar")
  command -v termux-battery-status >/dev/null 2>&1 || NEED_CORE+=("termux-api")
  command -v curl >/dev/null 2>&1 || NEED_CORE+=("curl")

  if [ "${#NEED_CORE[@]}" -gt 0 ]; then
    echo "  -> Dang cai goi cot loi: ${NEED_CORE[*]}"
    pkg install -y "${NEED_CORE[@]}" || (pkg update -y && pkg install -y "${NEED_CORE[@]}") || \
      echo "  -> CANH BAO: Mot so goi cot loi can chay 'pkg upgrade -y' truoc. Bot van chay binh thuong!"
  else
    echo "  -> Du bo goi cot loi (ffmpeg, aria2, tesseract, zbar, termux-api, curl)!"
  fi

  echo "  -> Kiem tra goi mo rong v5 (tuy chon): python-pillow, poppler, cloudflared, rclone, nmap..."
  OPT_PAIRS=(
    "python-pillow:python3 -c 'import PIL'"
    "poppler:command -v pdfinfo"
    "cloudflared:command -v cloudflared"
    "rclone:command -v rclone"
    "nmap:command -v nmap"
  )
  for pair in "${OPT_PAIRS[@]}"; do
    pkg_name="${pair%%:*}"
    check_cmd="${pair#*:}"
    if ! eval "$check_cmd" >/dev/null 2>&1; then
      echo "     + Dang thu cai $pkg_name..."
      pkg install -y "$pkg_name" >/dev/null 2>&1 || true
    fi
  done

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

# 2. Cap nhat thu vien Python
echo "[2/6] Dang cap nhat thu vien Python cot loi (requests, yt-dlp, gallery-dl, gtts, segno)..."
python3 -m pip install -U --quiet requests yt-dlp gallery-dl gtts segno || \
  python3 -m pip install -U requests yt-dlp gtts segno
echo "  -> Dang thu cai goi mo rong v5 (pypdf, python-docx, edge-tts)..."
for pypkg in pypdf python-docx edge-tts; do
  python3 -m pip install -U --quiet "$pypkg" >/dev/null 2>&1 || true
done

# 3. Backup ban cu va dong bo bot_video_config.json (giu nguyen token & key cu)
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
    "LINK_PREVIEW": True,
    "GEMINI_API_KEY": "",
    "GROQ_API_KEY": "",
    "AI_CHAT_MODE": False,
    "CITY": "Hà Nội",
    "BATTERY_ALERT": True,
    "OTP_FORWARD": False,
    "MORNING_BRIEFING": False,
    "SENTRY_MODE": False,
    "WEB_PORT": 8765,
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
    print("  -> Cau hinh v5 OK (da giu nguyen TELE_TOKEN & cac key cu).")
else:
    print("  -> CANH BAO: Chua tim thay TELE_TOKEN! Hay dien vao ~/bot_video_config.json.")
PYEOF

# 4. Tai nguyen tu toan bo 9 module v5 GOD-MODE
echo "[4/6] Dang tai ${#PY_MODULES[@]} module Sieu Bot v5 GOD-MODE..."
cleanup_new() {
  for f in "${PY_MODULES[@]}"; do
    rm -f "$HOME/${f}.new"
  done
}

for f in "${PY_MODULES[@]}"; do
  echo "  -> Tai $f..."
  if ! curl -fsSL "$RAW_BASE/$f" -o "$HOME/${f}.new" || [ ! -s "$HOME/${f}.new" ]; then
    echo "LOI: Tai $f that bai! Huy cap nhat (bot cu khong bi anh huong)."
    cleanup_new
    exit 1
  fi
done

for f in "${PY_MODULES[@]}"; do
  mv "$HOME/${f}.new" "$HOME/$f"
  chmod +x "$HOME/$f"
done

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

# 6. Dong bo script tu khoi dong ~/.termux/boot/start_bot.sh & chay ngam Sieu Bot v5
echo "[6/6] Dang cap nhat ~/.termux/boot/start_bot.sh & khoi dong Sieu Bot v5 GOD-MODE..."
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
tail -n 15 "$LOG_FILE" || true
echo "--------------------------------------------------"
echo "XONG! Mo Telegram bam /start de mo Dashboard v5 GOD-MODE!"
echo "Meo bao mat: Go /lock de khoa quyen truoc khi dung /panel, /cam, /mic, /gps, /bots, /sentry."
echo "Meo AI (tuy chon): /setai gemini <KEY> hoac /setai groq <KEY>"
