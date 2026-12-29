#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/QTRUNGGG/termux-bot-video.git}"
APP_DIR="${APP_DIR:-/root/bot-video}"
SERVICE_NAME="bot-video.service"

if [[ "${EUID}" -ne 0 ]]; then
  echo "❌ Vui lòng chạy script này với quyền root (sudo bash install_vps.sh)."
  exit 1
fi

echo "=== [1/6] Kiểm tra & tạo Swap 1 GB (tối ưu VPS 512 MB RAM) ==="
if [[ -z "$(swapon --show --noheadings 2>/dev/null || true)" ]]; then
  AVAIL_MB="$(df -Pm / | awk 'NR==2 {print $4}')"
  if [[ -n "${AVAIL_MB}" && "${AVAIL_MB}" -ge 2500 ]]; then
    if [[ ! -f /swapfile ]]; then
      echo "→ Đang tạo /swapfile (1 GB)..."
      if command -v fallocate >/dev/null 2>&1; then
        fallocate -l 1G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=1024 status=progress
      else
        dd if=/dev/zero of=/swapfile bs=1M count=1024 status=progress
      fi
    fi
    chmod 600 /swapfile
    mkswap /swapfile >/dev/null
    swapon /swapfile
    if ! grep -qE '^/swapfile\s' /etc/fstab; then
      echo "/swapfile none swap sw 0 0" >> /etc/fstab
    fi
    echo "✅ Đã kích hoạt Swap 1 GB."
  else
    echo "⚠️ Dung lượng trống trên / (${AVAIL_MB:-?} MB) < 2500 MB — bỏ qua tạo swap."
  fi
else
  echo "✅ VPS đã có swap đang hoạt động."
fi

echo "=== [2/6] Cài đặt gói hệ thống Debian 12, cloudflared & Deno ==="
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends \
  git curl unzip python3 python3-venv python3-pip \
  ffmpeg aria2 tesseract-ocr tesseract-ocr-vie \
  zbar-tools poppler-utils rclone ca-certificates

if ! command -v cloudflared >/dev/null 2>&1; then
  ARCH="$(dpkg --print-architecture)"
  case "${ARCH}" in
    amd64) CF_BIN="cloudflared-linux-amd64" ;;
    arm64) CF_BIN="cloudflared-linux-arm64" ;;
    *) CF_BIN="" ;;
  esac
  if [[ -n "${CF_BIN}" ]]; then
    echo "→ Đang tải ${CF_BIN}..."
    if curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/${CF_BIN}" -o /usr/local/bin/cloudflared; then
      chmod 755 /usr/local/bin/cloudflared
      echo "✅ Đã cài cloudflared tại /usr/local/bin/cloudflared."
    else
      echo "⚠️ Không tải được cloudflared — Web Tunnel sẽ không khả dụng cho tới khi cài thủ công."
      rm -f /usr/local/bin/cloudflared
    fi
  else
    echo "⚠️ Kiến trúc ${ARCH} chưa tự động ánh xạ cloudflared — bỏ qua."
  fi
else
  echo "✅ cloudflared đã được cài sẵn."
fi

if ! command -v deno >/dev/null 2>&1; then
  ARCH="$(dpkg --print-architecture)"
  case "${ARCH}" in
    amd64) DENO_ZIP="deno-x86_64-unknown-linux-gnu.zip" ;;
    arm64) DENO_ZIP="deno-aarch64-unknown-linux-gnu.zip" ;;
    *) DENO_ZIP="" ;;
  esac
  if [[ -n "${DENO_ZIP}" ]]; then
    echo "→ Đang tải Deno (${DENO_ZIP})..."
    TMP_DENO="$(mktemp -d)"
    if curl -fsSL "https://github.com/denoland/deno/releases/latest/download/${DENO_ZIP}" -o "${TMP_DENO}/deno.zip" \
      && unzip -qo "${TMP_DENO}/deno.zip" deno -d "${TMP_DENO}" \
      && install -m 755 "${TMP_DENO}/deno" /usr/local/bin/deno; then
      echo "✅ Đã cài Deno tại /usr/local/bin/deno ($(/usr/local/bin/deno --version | head -n1))."
    else
      echo "⚠️ Không tải/cài được Deno — yt-dlp có thể gặp HTTP 403 khi tải YouTube."
    fi
    rm -rf "${TMP_DENO}"
  else
    echo "⚠️ Kiến trúc ${ARCH} chưa tự động ánh xạ Deno — bỏ qua."
  fi
else
  echo "✅ Deno đã được cài sẵn ($(deno --version | head -n1))."
fi

echo "=== [3/6] Clone / cập nhật mã nguồn tại ${APP_DIR} ==="
mkdir -p "${APP_DIR}"
if [[ -d "${APP_DIR}/.git" ]]; then
  git -C "${APP_DIR}" fetch origin main
  git -C "${APP_DIR}" reset --hard origin/main
else
  TMP_CLONE="$(mktemp -d)"
  trap 'rm -rf "${TMP_CLONE}"' EXIT
  git clone --depth 1 "${REPO_URL}" "${TMP_CLONE}/repo"
  # Copy mã nguồn & giữ nguyên file dữ liệu/config cục bộ nếu có
  cp -a "${TMP_CLONE}/repo/.git" "${APP_DIR}/"
  for item in "${TMP_CLONE}/repo/"*; do
    base="$(basename "${item}")"
    if [[ "${base}" == "bot_video_config.json" || "${base}" == "cookies.txt" || "${base}" == "downloads" || "${base}" == bot_data.db* ]]; then
      continue
    fi
    cp -a "${item}" "${APP_DIR}/"
  done
  if [[ -f "${TMP_CLONE}/repo/.gitignore" ]]; then
    cp -a "${TMP_CLONE}/repo/.gitignore" "${APP_DIR}/"
  fi
fi
mkdir -p "${APP_DIR}/downloads"

echo "=== [4/6] Tạo virtualenv & cài Python dependencies ==="
if [[ ! -d "${APP_DIR}/venv" ]]; then
  python3 -m venv "${APP_DIR}/venv"
fi
"${APP_DIR}/venv/bin/pip" install --no-cache-dir -U pip
"${APP_DIR}/venv/bin/pip" install --no-cache-dir -U -r "${APP_DIR}/requirements.txt"

echo "=== [5/6] Đồng bộ & migrate bot_video_config.json (chmod 600) ==="
APP_DIR="${APP_DIR}" "${APP_DIR}/venv/bin/python3" - <<'PY'
import json
import os

app_dir = os.environ["APP_DIR"]
cfg_path = os.path.join(app_dir, "bot_video_config.json")
ex_path = os.path.join(app_dir, "bot_video_config.example.json")

defaults = {}
if os.path.isfile(ex_path):
    with open(ex_path, "r", encoding="utf-8") as f:
        defaults = json.load(f)

cfg = dict(defaults)
if os.path.isfile(cfg_path):
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            old = json.load(f)
        if isinstance(old, dict):
            cfg.update(old)
    except Exception as e:
        print(f"⚠️ Không đọc được config cũ ({e}), tạo lại từ mẫu.")

# Migrate SAVE_DIR cũ của Termux -> downloads
save_dir = str(cfg.get("SAVE_DIR") or "").strip()
if not save_dir or "/sdcard/" in save_dir:
    cfg["SAVE_DIR"] = "downloads"

# Xóa các khóa Termux cũ
for k in ("BATTERY_ALERT", "OTP_FORWARD", "SENTRY_MODE"):
    cfg.pop(k, None)

# Đảm bảo các khóa VPS mới tồn tại
cfg.setdefault("TG_LIMIT_MB", 0)
cfg.setdefault("TELEGRAM_API_BASE", "https://api.telegram.org")
cfg.setdefault("VAULT_CHUNK_MB", 45)
cfg.setdefault("MAX_CONCURRENT", 1)

tmp = cfg_path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
    f.write("\n")
os.replace(tmp, cfg_path)
os.chmod(cfg_path, 0o600)
print(f"✅ Đã đồng bộ {cfg_path} (chmod 600).")
PY

echo "=== [6/6] Cài đặt & kích hoạt systemd service (${SERVICE_NAME}) ==="
cp -f "${APP_DIR}/${SERVICE_NAME}" "/etc/systemd/system/${SERVICE_NAME}"
if [[ "${APP_DIR}" != "/root/bot-video" ]]; then
  sed -i "s|/root/bot-video|${APP_DIR}|g" "/etc/systemd/system/${SERVICE_NAME}"
fi
systemctl daemon-reload
systemctl enable "${SERVICE_NAME}"

HAS_TOKEN="$(APP_DIR="${APP_DIR}" "${APP_DIR}/venv/bin/python3" -c '
import json, os
p = os.path.join(os.environ["APP_DIR"], "bot_video_config.json")
try:
    t = str(json.load(open(p, encoding="utf-8")).get("TELE_TOKEN") or "").strip()
    print("yes" if (t and t != "YOUR_BOT_TOKEN_HERE") else "no")
except Exception:
    print("no")
')"

if [[ "${HAS_TOKEN}" == "yes" ]]; then
  systemctl restart "${SERVICE_NAME}"
  echo "✅ Đã khởi động ${SERVICE_NAME}!"
  echo "📜 Xem log: journalctl -u ${SERVICE_NAME} -f"
else
  echo "ℹ️ Chưa điền TELE_TOKEN trong ${APP_DIR}/bot_video_config.json."
  echo "👉 Hãy sửa file config rồi chạy: systemctl start ${SERVICE_NAME}"
fi
