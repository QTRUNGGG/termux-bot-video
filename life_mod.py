#!/usr/bin/env python3
"""
life_mod.py — Trợ lý cá nhân & Tiện ích hằng ngày cho Termux Super-Bot v5:
- Sổ chi tiêu thông minh tiếng Việt (nhắn '35k cafe', '-120k đổ xăng', '+2tr lương')
- Thời tiết (Open-Meteo miễn phí, không cần key)
- Tỷ giá USD/VND, Vàng XAU, Crypto BTC/ETH/TON/SOL
- Bản tin sáng tổng hợp 07:00
- Rút gọn link, tạo mật khẩu mạnh, chuỗi QR Wi-Fi
"""

import re
import secrets
import string
import urllib.parse
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import requests

import ui_mod

EXPENSE_PREFIX_RE = re.compile(
    r"^\s*([+-])?\s*(\d+(?:[.,]\d+)?)\s*(k|nghin|nghìn|ngan|ngàn|tr|trieu|triệu|m|d|đ|vnd)?\s+(.+?)\s*$",
    re.IGNORECASE,
)

CATEGORY_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    ("☕ Ăn uống", ("cafe", "cà phê", "coffee", "trà sữa", "tra sua", "ăn", "an ", "cơm", "com", "phở", "bún", "mì", "nước", "bia", "nhậu", "bánh", "lunch", "food", "grabfood", "shopeefood")),
    ("⛽ Di chuyển", ("xăng", "xang", "grab", "be ", "xe", "bus", "buýt", "gửi xe", "gui xe", "ship", "vé", "taxi", "rửa xe")),
    ("📚 Học tập", ("sách", "sach", "học", "hoc", "in ấn", "photo", "bút", "vở", "khóa học", "tài liệu", "thi")),
    ("🧾 Hóa đơn", ("điện", "dien", "nước", "nuoc", "mạng", "mang", "wifi", "4g", "5g", "đt", "thuê nhà", "nhà", "phòng", "tiền trọ", "tro")),
    ("🛒 Mua sắm", ("mua", "áo", "quần", "giày", "shopee", "lazada", "tiktok shop", "tạp hóa", "siêu thị", "thuốc")),
    ("🎮 Giải trí", ("game", "nạp", "phim", "netflix", "spotify", "karaoke", "bida", "du lịch", "chơi")),
]

WMO_VI = {
    0: "☀️ Trời quang",
    1: "🌤 Ít mây",
    2: "⛅ Có mây rải rác",
    3: "☁️ Nhiều mây",
    45: "🌫 Sương mù",
    48: "🌫 Sương mù dày",
    51: "🌦 Mưa phùn nhẹ",
    53: "🌦 Mưa phùn vừa",
    55: "🌧 Mưa phùn dày",
    61: "🌧 Mưa nhỏ",
    63: "🌧 Mưa vừa",
    65: "⛈ Mưa to",
    80: "🌦 Mưa rào nhẹ",
    81: "🌧 Mưa rào vừa",
    82: "⛈ Mưa rào rất to",
    95: "⛈ Có dông",
    96: "⛈ Dông kèm mưa đá",
    99: "⛈ Dông mạnh",
}


def auto_categorize(note: str, kind: str = "chi") -> str:
    if kind == "thu":
        return "💵 Thu nhập"
    low = " " + (note or "").lower().strip() + " "
    for cat, kws in CATEGORY_RULES:
        if any(kw in low for kw in kws):
            return cat
    return "📦 Khác"


def parse_natural_expense(text: str) -> Optional[Dict[str, Any]]:
    """
    Nhận diện chi tiêu tự nhiên ngắn gọn kiểu:
      '35k cafe', '-120k đổ xăng', '+2tr lương', '1.5m tiền nhà', '50000 ăn trưa'
    Loại bỏ URL, lệnh '/', câu quá dài, hoặc chuỗi không có đơn vị/ghi chú hợp lệ.
    """
    raw = (text or "").strip()
    if not raw or raw.startswith("/") or "http://" in raw.lower() or "https://" in raw.lower():
        return None
    if len(raw) > 80 or len(raw.split()) > 8:
        return None

    m = EXPENSE_PREFIX_RE.match(raw)
    if not m:
        return None
    sign, num_s, unit, note = m.group(1), m.group(2), (m.group(3) or "").lower(), m.group(4).strip()
    if not note or note[0].isdigit() or note.lower() in ("h", "p", "m", "s", "phút", "giờ", "giây"):
        return None

    # Nếu không có đơn vị và không có dấu +/- thì yêu cầu >= 1000 để tránh nhận nhầm câu kiểu "2 con mèo"
    val = float(num_s.replace(",", "."))
    if unit in ("k", "nghin", "nghìn", "ngan", "ngàn"):
        amount = int(round(val * 1000))
    elif unit in ("tr", "trieu", "triệu", "m"):
        amount = int(round(val * 1_000_000))
    elif unit in ("d", "đ", "vnd"):
        amount = int(round(val))
    else:
        if not sign and val < 1000:
            return None
        amount = int(round(val))

    if amount <= 0 or amount > 10_000_000_000:
        return None

    kind = "thu" if sign == "+" else "chi"
    category = auto_categorize(note, kind=kind)
    return {"amount": amount, "kind": kind, "category": category, "note": note}


def render_expense_summary_html(db: Any, chat_id: int, days: int = 30) -> str:
    s = db.expense_summary(chat_id, days=days)
    recent = db.recent_expenses(chat_id, limit=5)
    lines = [
        f"📅 <b>{days} ngày qua</b> ({s['count']} giao dịch)",
        f"💸 Tổng chi: {ui_mod.bold(ui_mod.fmt_vnd(s['total_chi']))}",
        f"💵 Tổng thu: {ui_mod.bold(ui_mod.fmt_vnd(s['total_thu']))}",
        f"💰 Cân đối: {ui_mod.code(ui_mod.fmt_vnd(s['balance']))}",
    ]
    if s["categories"] and s["total_chi"] > 0:
        lines.append("")
        for cat, amt in s["categories"][:6]:
            pct = amt * 100.0 / s["total_chi"]
            lines.append(f"{ui_mod.esc(cat)}: {ui_mod.code(ui_mod.bar(pct, 8))} {pct:.0f}% ({ui_mod.fmt_vnd(amt)})")
    if recent:
        lines.append("\n<b>Gần nhất:</b>")
        for r in recent[:4]:
            sign = "+" if r["kind"] == "thu" else "-"
            dt = datetime.fromtimestamp(r["ts"]).strftime("%d/%m")
            lines.append(f"• {dt} {sign}{ui_mod.fmt_vnd(r['amount'])} — {ui_mod.esc(r['note'])}")
    return ui_mod.quote(lines)


# ============================ THỜI TIẾT & TÀI CHÍNH ============================

def fetch_weather_html(city: str = "Hà Nội") -> str:
    q = (city or "Hà Nội").strip()
    try:
        rg = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": q, "count": 1, "language": "vi", "format": "json"},
            timeout=12,
        )
        results = (rg.json() or {}).get("results") or []
        if not results:
            return f"<b>❌ Không tìm thấy địa điểm:</b> {ui_mod.esc(q)}"
        loc = results[0]
        lat, lon = loc["latitude"], loc["longitude"]
        disp = loc.get("name") or q
        country = loc.get("country") or ""

        rw = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "Asia/Ho_Chi_Minh",
                "forecast_days": 2,
            },
            timeout=12,
        )
        wd = rw.json() or {}
        cur = wd.get("current") or {}
        daily = wd.get("daily") or {}
        wcode = int(cur.get("weather_code", 0))
        wlabel = WMO_VI.get(wcode, "🌤 Thời tiết ổn định")
        tmax = (daily.get("temperature_2m_max") or ["?"])[0]
        tmin = (daily.get("temperature_2m_min") or ["?"])[0]
        rain_p = (daily.get("precipitation_probability_max") or ["?"])[0]

        return (
            f"<b>🌤 THỜI TIẾT: {ui_mod.esc(disp)} {('(' + ui_mod.esc(country) + ')') if country else ''}</b>\n"
            + ui_mod.quote([
                f"{wlabel}",
                f"🌡 Hiện tại: {ui_mod.bold(str(cur.get('temperature_2m', '?')) + '°C')} (cảm giác {cur.get('apparent_temperature', '?')}°C)",
                f"📈 Biên độ hôm nay: {ui_mod.code(f'{tmin}°C → {tmax}°C')}",
                f"☔ Khả năng mưa: {ui_mod.bold(str(rain_p) + '%')} • 💧 Ẩm: {cur.get('relative_humidity_2m', '?')}%",
                f"💨 Gió: {cur.get('wind_speed_10m', '?')} km/h",
            ])
        )
    except Exception as e:
        return f"<b>❌ Lỗi lấy thời tiết:</b> {ui_mod.esc(e)}"


def fetch_finance_html() -> str:
    lines: List[str] = []
    usd_vnd = 0.0

    # 1. Tỷ giá USD -> VND
    try:
        r_fx = requests.get("https://open.er-api.com/v6/latest/USD", timeout=10)
        rates = (r_fx.json() or {}).get("rates") or {}
        usd_vnd = float(rates.get("VND") or 0)
        eur_vnd = usd_vnd / float(rates.get("EUR") or 1) if rates.get("EUR") else 0
        jpy_vnd = usd_vnd / float(rates.get("JPY") or 1) if rates.get("JPY") else 0
        if usd_vnd > 0:
            lines.append(f"🇺🇸 1 USD = {ui_mod.code(ui_mod.fmt_vnd(int(round(usd_vnd))))}")
        if eur_vnd > 0:
            lines.append(f"🇪🇺 1 EUR = {ui_mod.code(ui_mod.fmt_vnd(int(round(eur_vnd))))}")
        if jpy_vnd > 0:
            lines.append(f"🇯🇵 1 JPY = {ui_mod.code(f'{jpy_vnd:.0f} đ')}")
    except Exception:
        lines.append("💵 Tỷ giá: tạm thời không lấy được")

    # 2. Vàng thế giới (XAU/USD -> quy đổi lượng VND tham khảo)
    try:
        r_g = requests.get("https://api.gold-api.com/price/XAU", timeout=8)
        g_usd = float((r_g.json() or {}).get("price") or 0)
        if g_usd > 0:
            g_str = f"🥇 Vàng thế giới (XAU): {ui_mod.code(f'${g_usd:,.1f}/oz')}"
            if usd_vnd > 0:
                luong_vnd = g_usd * 1.20565 * usd_vnd
                g_str += f" (~{ui_mod.fmt_vnd(int(round(luong_vnd)))}/lượng)"
            lines.append(g_str)
    except Exception:
        pass

    # 3. Crypto (CoinGecko)
    try:
        r_c = requests.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={"ids": "bitcoin,ethereum,the-open-network,solana", "vs_currencies": "usd", "include_24hr_change": "true"},
            timeout=10,
        )
        cd = r_c.json() or {}
        labels = [("bitcoin", "BTC"), ("ethereum", "ETH"), ("the-open-network", "TON"), ("solana", "SOL")]
        c_lines = []
        for cid, sym in labels:
            if cid in cd:
                p = float(cd[cid].get("usd") or 0)
                chg = float(cd[cid].get("usd_24h_change") or 0)
                arrow = "🟢" if chg >= 0 else "🔴"
                c_lines.append(f"{arrow} <b>{sym}:</b> ${p:,.2f} ({chg:+.1f}%)")
        if c_lines:
            lines.append("")
            lines.extend(c_lines)
    except Exception:
        lines.append("₿ Crypto: tạm thời không lấy được")

    return "<b>💱 TỶ GIÁ, VÀNG &amp; CRYPTO</b>\n" + ui_mod.quote(lines)


def build_morning_briefing_html(cfg: Dict[str, Any], db: Any, chat_id: int) -> str:
    city = str(cfg.get("CITY") or "Hà Nội")
    weather = fetch_weather_html(city)
    finance = fetch_finance_html()
    today_rems = db.today_reminders(chat_id) if db else []
    exp = db.expense_summary(chat_id, days=1) if db else {"total_chi": 0}
    w_cnt = len(db.list_watches(chat_id)) if db else 0
    c_cnt = len(db.list_channels(chat_id)) if db else 0

    rem_lines = [f"• {ui_mod.code(r['run_str'])} — {ui_mod.esc(r['content'])}" for r in today_rems[:5]]
    if not rem_lines:
        rem_lines = ["• Hôm nay chưa có lịch nhắc nào."]

    header = f"<b>☀️ BẢN TIN SÁNG {datetime.now().strftime('%d/%m/%Y')}</b>\n\n"
    footer = (
        "\n\n<b>📋 VIỆC HÔM NAY &amp; GIÁM SÁT</b>\n"
        + ui_mod.quote(
            rem_lines + [
                f"💸 Chi tiêu 24h qua: {ui_mod.bold(ui_mod.fmt_vnd(exp['total_chi']))}",
                f"👁 Đang canh: {w_cnt} web • 📡 {c_cnt} kênh RSS/YT",
            ]
        )
    )
    return header + weather + "\n\n" + finance + footer


# ============================ TIỆN ÍCH NHANH ============================

def shorten_url(url: str) -> Tuple[bool, str]:
    clean = (url or "").strip()
    if not clean.startswith(("http://", "https://")):
        return False, "Link phải bắt đầu bằng http:// hoặc https://"
    try:
        r = requests.get("https://is.gd/create.php", params={"format": "simple", "url": clean}, timeout=10)
        txt = (r.text or "").strip()
        if r.ok and txt.startswith("http"):
            return True, txt
    except Exception:
        pass
    try:
        r2 = requests.get("https://tinyurl.com/api-create.php", params={"url": clean}, timeout=10)
        txt2 = (r2.text or "").strip()
        if r2.ok and txt2.startswith("http"):
            return True, txt2
    except Exception:
        pass
    return False, "Không rút gọn được link lúc này."


def generate_strong_password(length: int = 16) -> str:
    n = max(8, min(64, int(length or 16)))
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*-_"
    chars = [
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.digits),
        secrets.choice("!@#$%^&*-_"),
    ]
    chars.extend(secrets.choice(alphabet) for _ in range(n - 4))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def build_wifi_qr_text(ssid: str, password: str = "", auth: str = "WPA") -> str:
    def _esc(s: str) -> str:
        return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace(":", "\\:")

    a = "nopass" if not password else (auth.upper() if auth.upper() in ("WPA", "WEP") else "WPA")
    return f"WIFI:T:{a};S:{_esc(ssid)};P:{_esc(password)};;"
