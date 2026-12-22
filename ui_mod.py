#!/usr/bin/env python3
"""
ui_mod.py — Giao diện HTML Mini-App Dashboard, Rich Media Card & Bàn phím v5 GOD-MODE.
Tất cả nội dung người dùng đều đi qua esc() để chống lỗi parse HTML trên Telegram.
"""

import html
import re
from typing import Any, Dict, List, Optional, Tuple


# ============================ HẰNG SỐ NÚT BÀN PHÍM ============================

BTN_MEDIA = "🎬 Tải & Tìm"
BTN_STUDIO = "🎛 Studio & AI"
BTN_LIFE = "💰 Chi tiêu & Note"
BTN_UTILS = "🌐 Tiện ích"
BTN_FILES = "📂 File & Web LAN"
BTN_PHONE = "📱 Điều khiển máy"
BTN_BOTS = "🤖 Quản lý Bot"
BTN_DASH = "📊 Dashboard"

BOT_COMMANDS: List[Dict[str, str]] = [
    {"command": "start", "description": "Mở Mini-App Dashboard & bàn phím v5"},
    {"command": "menu", "description": "Hiện lại bàn phím 8 nút điều khiển"},
    {"command": "tai", "description": "Tải nhanh Video chất lượng tốt nhất"},
    {"command": "mp3", "description": "Tải nhanh Audio MP3 + nhúng ảnh bìa"},
    {"command": "spotify", "description": "Tải nhạc MP3 + bìa gốc từ Spotify"},
    {"command": "tim", "description": "Tìm & chọn Top 5 video YouTube"},
    {"command": "nhac", "description": "Tìm & tải thẳng nhạc MP3 theo tên"},
    {"command": "panel", "description": "Mở Web Control Center + Link 4G"},
    {"command": "vault", "description": "Kho lưu trữ Telegram không giới hạn"},
    {"command": "sentry", "description": "Bật/tắt Mắt Thần Chống Trộm"},
    {"command": "jukebox", "description": "Playlist cá nhân, Lyrics & Mixtape"},
    {"command": "chi", "description": "Ghi chi tiêu (/chi 35k cafe)"},
    {"command": "thoitiet", "description": "Xem thời tiết & bản tin sáng"},
    {"command": "ocr", "description": "Reply ảnh -> bóc chữ Tiếng Việt"},
    {"command": "ai", "description": "Hỏi đáp & Agent tự hành (Gemini/Groq)"},
    {"command": "bots", "description": "Quản lý & xem log các bot khác"},
    {"command": "phone", "description": "Giám sát Pin, RAM, IP & phần cứng"},
    {"command": "status", "description": "Xem trạng thái Siêu Bot v5"},
]

PLAYLIST_HINTS = ("list=", "/playlist", "/sets/", "/album/")
SPOTIFY_RE = re.compile(
    r"https?://(?:open\.spotify\.com/(?:intl-[a-z-]+/)?track/[A-Za-z0-9]+|spotify\.link/[A-Za-z0-9]+)",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")


# ============================ PRIMITIVES HTML ============================

def esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=False)


def bold(val: Any) -> str:
    return f"<b>{esc(val)}</b>"


def code(val: Any) -> str:
    return f"<code>{esc(val)}</code>"


def bar(percent: float, width: int = 10) -> str:
    p = max(0.0, min(100.0, float(percent)))
    filled = int(round(width * p / 100.0))
    return "▰" * filled + "▱" * (width - filled)


def quote(lines: List[str]) -> str:
    body = "\n".join(str(x) for x in lines if x is not None)
    return f"<blockquote>{body}</blockquote>"


def expandable_quote(text: str, max_chars: int = 3200) -> str:
    trimmed = (text or "").strip()
    if len(trimmed) > max_chars:
        trimmed = trimmed[:max_chars] + "\n... (đã thu gọn)"
    return f"<blockquote expandable>{esc(trimmed)}</blockquote>"


def strip_html_tags(text: str) -> str:
    """Chuyển HTML Telegram về chữ thuần khi cần retry fallback."""
    return html.unescape(_TAG_RE.sub("", text or ""))


def fmt_vnd(amount: int) -> str:
    return f"{int(amount):,}".replace(",", ".") + " đ"


def fmt_duration(seconds: Optional[float]) -> str:
    if not seconds or seconds <= 0:
        return ""
    s = int(round(float(seconds)))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _is_playlist(url: str) -> bool:
    low = (url or "").lower()
    return any(h in low for h in PLAYLIST_HINTS)


def _is_spotify(url: str) -> bool:
    return bool(SPOTIFY_RE.search(url or ""))


# ============================ REPLY KEYBOARD ============================

def build_main_reply_keyboard() -> dict:
    """Bàn phím 4 ô vuông (8 nút Trạm Điều Khiển) cố định dưới khung chat."""
    return {
        "keyboard": [
            [{"text": BTN_MEDIA}, {"text": BTN_STUDIO}],
            [{"text": BTN_LIFE}, {"text": BTN_UTILS}],
            [{"text": BTN_FILES}, {"text": BTN_PHONE}],
            [{"text": BTN_BOTS}, {"text": BTN_DASH}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
        "input_field_placeholder": "Dán link, gửi ảnh/video/PDF, nhắn '35k cafe'...",
    }


def build_remove_reply_keyboard() -> dict:
    return {"remove_keyboard": True}


# ============================ MINI-APP DASHBOARD (5 TABS) ============================

def _dash_tab_row(active: str) -> List[dict]:
    tabs = [
        ("media", "Media"),
        ("studio", "Studio"),
        ("life", "Đời sống"),
        ("hw", "Máy/Web"),
        ("auto", "Tự động"),
    ]
    return [
        {"text": f"• {lbl} •" if tid == active else lbl, "callback_data": f"dash:{tid}"}
        for tid, lbl in tabs
    ]


def render_dashboard(tab: str, ctx: Dict[str, Any]) -> Tuple[str, dict]:
    """Dashboard 1 tin nhắn nhiều Tab chuyển mượt như Mini-App."""
    t = tab if tab in ("media", "studio", "life", "hw", "auto") else "media"
    locked = bool(ctx.get("locked"))
    ai_lbl = esc(ctx.get("ai_label") or "Chưa cắm key")
    city = esc(ctx.get("city") or "Hà Nội")

    if t == "media":
        text = (
            "<b>🎬 SIÊU BOT TERMUX v5 — TAB MEDIA</b>\n"
            + quote([
                "• Dán link bất kỳ (YT, TikTok, FB, IG, X, Spotify) → thẻ Preview 2 tab",
                f"• {code('/tai')} • {code('/v720')} • {code('/v480')} • {code('/small')} • {code('/mp3')}",
                f"• {code('/spotify &lt;link&gt;')} — tải MP3 kèm bìa gốc",
                f"• {code('/aria &lt;link/magnet&gt;')} — kéo file 16 luồng",
                f"• {code('/tim &lt;từ khóa&gt;')} • {code('/nhac &lt;tên bài&gt;')}",
                f"• {code('/cat 0:15 0:45 link')} • {code('/gif link')} • {code('/sub link')}",
                f"• {code('/jukebox')} • {code('/lyrics &lt;tên&gt;')} • {code('/mixtape')}",
                f"• {code('/vault')} — kho lưu trữ Telegram vô hạn (cắt 45MB + SHA-256)",
            ])
        )
        action_rows = [
            [
                {"text": "🔍 Tìm YouTube", "callback_data": "prompt:tim"},
                {"text": "🎵 Tải nhạc MP3", "callback_data": "prompt:nhac"},
            ],
            [
                {"text": "🎧 Jukebox", "callback_data": "ui:jukebox"},
                {"text": "♾️ Kho Vault", "callback_data": "ui:vault"},
            ],
        ]
    elif t == "studio":
        text = (
            "<b>🎛 SIÊU BOT TERMUX v5 — STUDIO &amp; AI</b>\n"
            + quote([
                "• Gửi thẳng <b>Ảnh / Video / Audio / PDF / DOCX / .txt</b> vào chat → tự bung menu Studio!",
                f"• Âm thanh FX: {code('/bass')} {code('/slowed')} {code('/nightcore')} {code('/fx8d')} {code('/nhacchuong')}",
                f"• Video: {code('/tomp3')} {code('/nen')} {code('/togif')} {code('/speed 1.5')} {code('/xoay 90')} {code('/mute')}",
                f"• Tài liệu: Podcast MP3 • Tách .txt • Nén/Tách PDF • Dịch • {code('/sticker')}",
                f"• OCR &amp; QR: {code('/ocr')} • {code('/qr')} • {code('/quetqr')} • {code('/tts')} • {code('/voice')}",
                f"• AI ({ai_lbl}): {code('/ai &lt;câu&gt;')} • {code('/tomtat')} • {code('/transcribe')} • {code('/setai')}",
            ])
        )
        action_rows = [
            [
                {"text": "📝 OCR/QR (Gửi ảnh)", "callback_data": "prompt:qr"},
                {"text": "🗣 Đọc TTS", "callback_data": "prompt:tts"},
            ],
            [
                {"text": "🤖 Hỏi AI", "callback_data": "prompt:ai"},
                {"text": "🔑 Cài key AI", "callback_data": "ui:aiinfo"},
            ],
        ]
    elif t == "life":
        text = (
            "<b>💰 SIÊU BOT TERMUX v5 — ĐỜI SỐNG &amp; TIỆN ÍCH</b>\n"
            + quote([
                "• Nhắn tự nhiên: <b>35k cafe</b>, <b>-120k xăng</b>, <b>+2tr lương</b> → tự ghi sổ!",
                f"• Chi tiêu: {code('/chi')} • {code('/thu')} • {code('/thongke')}",
                f"• Ghi chú &amp; Nhắc: {code('/note &lt;chữ&gt;')} • {code('/notes')} • {code('/nhacviec 30m ...')}",
                f"• Thông tin ({city}): {code('/thoitiet')} • {code('/setcity')} • {code('/tygia')}",
                f"• Dịch &amp; Tool: {code('/dich en|vi ...')} • {code('/wifi')} • {code('/rutgon')} • {code('/pass')}",
                f"• Theo dõi: {code('/watch &lt;url&gt;')} • {code('/subkenh &lt;yt/rss&gt;')} • {code('/hen 02:00 link')}",
            ])
        )
        action_rows = [
            [
                {"text": "📊 Thống kê chi tiêu", "callback_data": "ui:expenses"},
                {"text": "🌤 Thời tiết", "callback_data": "ui:weather"},
            ],
            [
                {"text": "💱 Tỷ giá / Crypto", "callback_data": "ui:finance"},
                {"text": "📝 Ghi chú", "callback_data": "ui:notes"},
            ],
        ]
    elif t == "hw":
        lock_state = "🔒 Đã khóa (An toàn)" if locked else "⚠️ Chưa /lock (Bị chặn)"
        text = (
            "<b>📱 SIÊU BOT TERMUX v5 — MÁY, WEB &amp; BOT</b>\n"
            + quote([
                f"• Bảo mật phần cứng: <b>{lock_state}</b>",
                f"• Web Control Center + 4G Tunnel: {code('/panel')} • LAN Wi-Fi: {code('/web')}",
                f"• Chống trộm Mắt Thần: {code('/sentry on|off')} (rút sạc/rung → chụp + GPS + mic)",
                f"• Phần cứng: {code('/cam')} • {code('/mic 10')} • {code('/gps')} • {code('/sms')}",
                f"• Remote: {code('/clip')} • {code('/setclip')} • {code('/speak')} • {code('/torch')} • {code('/findphone')}",
                f"• Hệ thống: {code('/bots')} • {code('/speedtest')} • {code('/lan')} • {code('/cmd')} • {code('/macro')}",
            ])
        )
        action_rows = [
            [
                {"text": "🌐 Mở Web Panel (4G)", "callback_data": "ui:panel"},
                {"text": "🛡 Bật/Tắt Sentry", "callback_data": "tog:sentry"},
            ],
            [
                {"text": "🤖 Quản lý Bot", "callback_data": "ui:bots"},
                {"text": "🚀 Speedtest", "callback_data": "ui:speedtest"},
            ],
        ]
    else:
        toggles = ctx.get("toggles") or {}

        def _st(k: str) -> str:
            return "✅" if toggles.get(k) else "⚪"

        text = (
            "<b>⚙️ SIÊU BOT TERMUX v5 — BẢNG CÔNG TẮC TỰ ĐỘNG</b>\n"
            + quote([
                f"• Turbo đa luồng yt-dlp (8x): <b>{'BẬT' if toggles.get('turbo') else 'TẮT'}</b>",
                f"• SponsorBlock cắt quảng cáo YT: <b>{'BẬT' if toggles.get('sponsor') else 'TẮT'}</b>",
                f"• Thẻ Preview ảnh bìa khi dán link: <b>{'BẬT' if toggles.get('preview') else 'TẮT'}</b>",
                f"• Chat AI tự do (Agent): <b>{'BẬT' if toggles.get('ai_chat') else 'TẮT'}</b>",
                f"• Cảnh báo Pin (95% / 15%): <b>{'BẬT' if toggles.get('bat_alert') else 'TẮT'}</b>",
                f"• Tự chuyển tiếp SMS OTP: <b>{'BẬT' if toggles.get('otp_fwd') else 'TẮT'}</b>",
                f"• Bản tin sáng 07:00: <b>{'BẬT' if toggles.get('briefing') else 'TẮT'}</b>",
                f"• Mắt Thần Chống Trộm (Sentry): <b>{'BẬT' if toggles.get('sentry') else 'TẮT'}</b>",
                f"• Khóa truy cập Admin: <b>{'🔒 ĐÃ KHÓA' if locked else '🔓 ĐANG MỞ'}</b>",
            ])
            + "\n<i>👇 Bấm công tắc bên dưới để bật/tắt ngay (tự lưu config):</i>"
        )
        action_rows = [
            [
                {"text": f"{_st('turbo')} Turbo 8x", "callback_data": "tog:turbo"},
                {"text": f"{_st('sponsor')} Sponsor", "callback_data": "tog:sponsor"},
                {"text": f"{_st('preview')} Preview", "callback_data": "tog:preview"},
            ],
            [
                {"text": f"{_st('ai_chat')} AI tự do", "callback_data": "tog:ai_chat"},
                {"text": f"{_st('bat_alert')} Pin 95/15", "callback_data": "tog:bat_alert"},
                {"text": f"{_st('otp_fwd')} OTP SMS", "callback_data": "tog:otp_fwd"},
            ],
            [
                {"text": f"{_st('briefing')} Tin 07:00", "callback_data": "tog:briefing"},
                {"text": f"{_st('sentry')} Sentry", "callback_data": "tog:sentry"},
                {"text": "🔓 Mở khóa" if locked else "🔒 Khóa Bot", "callback_data": "tog:lock"},
            ],
        ]

    rows = action_rows + [_dash_tab_row(t), [{"text": "❌ Đóng", "callback_data": "dismiss:0"}]]
    return text, {"inline_keyboard": rows}


# ============================ HUB PANELS (8 NÚT BÀN PHÍM) ============================

def render_media_hub() -> Tuple[str, dict]:
    text = (
        "<b>🎬 TRẠM TẢI &amp; TÌM KIẾM MEDIA</b>\n"
        + quote([
            "• Dán thẳng link YouTube, TikTok, FB, IG, X, Spotify để mở <b>Thẻ Preview 2 Tab</b>",
            f"• Hoặc gửi file <code>.txt</code> chứa nhiều link để tải hàng loạt!",
            f"• Cắt nhanh: {code('/cat 0:15 0:45 link')} • GIF: {code('/gif link')}",
        ])
    )
    kb = {
        "inline_keyboard": [
            [
                {"text": "🔍 Tìm YouTube", "callback_data": "prompt:tim"},
                {"text": "🎵 Tải nhạc MP3", "callback_data": "prompt:nhac"},
            ],
            [
                {"text": "🎧 Jukebox", "callback_data": "ui:jukebox"},
                {"text": "📝 Lời bài hát", "callback_data": "prompt:lyrics"},
            ],
            [
                {"text": "♾️ Kho Vault", "callback_data": "ui:vault"},
                {"text": "⏰ Lịch hẹn tải", "callback_data": "ui:schedules"},
            ],
            [
                {"text": "🕘 Lịch sử", "callback_data": "ui:history"},
                {"text": "📡 Kênh theo dõi", "callback_data": "ui:channels"},
            ],
        ]
    }
    return text, kb


def render_studio_hub(ai_label: str) -> Tuple[str, dict]:
    text = (
        "<b>🎛 PHÒNG THU STUDIO &amp; SIÊU AI</b>\n"
        + quote([
            "• Quăng thẳng <b>Ảnh / Video / Voice / PDF / DOCX</b> vào khung chat để mở công cụ tự động!",
            f"• Trạng thái AI: <b>{esc(ai_label)}</b>",
            f"• Lệnh nhanh: {code('/sticker')} {code('/speed')} {code('/xoay')} {code('/mute')} {code('/bass')} {code('/slowed')}",
        ])
    )
    kb = {
        "inline_keyboard": [
            [
                {"text": "🤖 Hỏi AI ngay", "callback_data": "prompt:ai"},
                {"text": "🎙 Chép lời (reply)", "callback_data": "ui:aiinfo"},
            ],
            [
                {"text": "🗣 Đọc văn bản TTS", "callback_data": "prompt:tts"},
                {"text": "🔳 Tạo mã QR", "callback_data": "prompt:qr"},
            ],
            [
                {"text": "📄 Gộp ảnh → PDF", "callback_data": "ui:pdfmerge"},
                {"text": "🔄 Đổi giọng TTS", "callback_data": "tog:voice"},
            ],
            [
                {"text": "⚙️ Công tắc AI tự do", "callback_data": "dash:auto"},
                {"text": "🔑 Cài API Key", "callback_data": "ui:aiinfo"},
            ],
        ]
    }
    return text, kb


def render_life_hub(summary_html: str) -> Tuple[str, dict]:
    text = (
        "<b>💰 TRỢ LÝ CÁ NHÂN: CHI TIÊU &amp; GHI CHÚ</b>\n"
        + summary_html
        + "\n<i>💡 Mẹo: nhắn thẳng</i> <code>35k cafe</code> <i>hoặc</i> <code>+2tr lương</code> <i>để bot tự ghi sổ!</i>"
    )
    kb = {
        "inline_keyboard": [
            [
                {"text": "➕ Ghi chi/thu", "callback_data": "prompt:expense"},
                {"text": "📊 Báo cáo 30 ngày", "callback_data": "ui:expenses"},
            ],
            [
                {"text": "📝 Thêm ghi chú", "callback_data": "prompt:note"},
                {"text": "📒 Xem ghi chú", "callback_data": "ui:notes"},
            ],
            [
                {"text": "⏰ Thêm nhắc việc", "callback_data": "prompt:remind"},
                {"text": "🔔 Nhắc đang chờ", "callback_data": "ui:reminders"},
            ],
        ]
    }
    return text, kb


def render_utils_hub(city: str) -> Tuple[str, dict]:
    text = (
        "<b>🌐 TIỆN ÍCH HẰNG NGÀY</b>\n"
        + quote([
            f"• Thành phố mặc định: <b>{esc(city)}</b> ({code('/setcity tên')})",
            f"• Wi-Fi QR: {code('/wifi TenWifi MatKhau')}",
            f"• Canh web: {code('/watch tên url')} • Theo dõi YT: {code('/subkenh url')}",
        ])
    )
    kb = {
        "inline_keyboard": [
            [
                {"text": "🌤 Thời tiết", "callback_data": "ui:weather"},
                {"text": "💱 Tỷ giá / Crypto", "callback_data": "ui:finance"},
            ],
            [
                {"text": "🌐 Dịch văn bản", "callback_data": "prompt:translate"},
                {"text": "🔗 Rút gọn link", "callback_data": "prompt:shorten"},
            ],
            [
                {"text": "🔐 Tạo mật khẩu", "callback_data": "ui:genpass"},
                {"text": "☀️ Bản tin sáng ngay", "callback_data": "ui:briefing"},
            ],
            [
                {"text": "👁 Canh web", "callback_data": "ui:watches"},
                {"text": "📡 Kênh RSS/YT", "callback_data": "ui:channels"},
            ],
        ]
    }
    return text, kb


def render_files_lan_hub(save_dir: str, web_active_url: Optional[str] = None) -> Tuple[str, dict]:
    web_line = f"🟢 Web Server đang chạy: {code(web_active_url)}" if web_active_url else "⚪ Web Server đang tắt"
    text = (
        "<b>📂 QUẢN LÝ FILE, VAULT &amp; WEB CONTROL CENTER</b>\n"
        + quote([
            f"• Thư mục gốc: {code(save_dir)}",
            "• Tự động phân loại: <code>YouTube/ TikTok/ Facebook/ Audio/ Docs/ LAN_Uploads/</code>",
            f"• {web_line}",
        ])
    )
    web_btn = (
        {"text": "🛑 Tắt Web Server", "callback_data": "web:stop"}
        if web_active_url
        else {"text": "🌐 Mở Web Panel (4G)", "callback_data": "ui:panel"}
    )
    kb = {
        "inline_keyboard": [
            [web_btn, {"text": "📶 Web LAN Wi-Fi", "callback_data": "ui:web"}],
            [
                {"text": "📁 Tất cả", "callback_data": "fdir:ALL"},
                {"text": "🎬 YouTube", "callback_data": "fdir:YouTube"},
                {"text": "📱 TikTok", "callback_data": "fdir:TikTok"},
            ],
            [
                {"text": "🎵 Audio", "callback_data": "fdir:Audio"},
                {"text": "📄 Docs", "callback_data": "fdir:Docs"},
                {"text": "☁️ LAN", "callback_data": "fdir:LAN_Uploads"},
            ],
            [
                {"text": "♾️ Kho Telegram Vault", "callback_data": "ui:vault"},
                {"text": "🧹 Dọn rác tạm", "callback_data": "act:clean"},
            ],
        ]
    }
    return text, kb


def render_phone_control_hub(dashboard_html: str, sentry_on: bool, locked: bool) -> Tuple[str, dict]:
    lock_note = "" if locked else "\n⚠️ <i>Cần /lock trước khi dùng Camera, Mic, GPS, SMS, Web, Restart bot.</i>"
    kb = {
        "inline_keyboard": [
            [
                {"text": "📸 Cam trước", "callback_data": "hw:cam_front"},
                {"text": "📷 Cam sau", "callback_data": "hw:cam_back"},
                {"text": "🎤 Mic 10s", "callback_data": "hw:mic"},
            ],
            [
                {"text": "📍 GPS", "callback_data": "hw:gps"},
                {"text": "💬 SMS gần đây", "callback_data": "hw:sms"},
                {"text": "📋 Clipboard", "callback_data": "hw:clip"},
            ],
            [
                {"text": "🔦 Đèn bật", "callback_data": "hw:torch_on"},
                {"text": "🌑 Đèn tắt", "callback_data": "hw:torch_off"},
                {"text": "📳 Tìm máy", "callback_data": "hw:find"},
            ],
            [
                {"text": "🛡 Tắt Sentry" if sentry_on else "🛡 Bật Sentry", "callback_data": "tog:sentry"},
                {"text": "🚀 Speedtest", "callback_data": "ui:speedtest"},
                {"text": "📡 Quét Wi-Fi", "callback_data": "ui:lan"},
            ],
            [
                {"text": "🔒 Khóa Bot" if not locked else "🔄 Làm mới", "callback_data": "tog:lock" if not locked else "ui:phone"},
                {"text": "❌ Đóng", "callback_data": "dismiss:0"},
            ],
        ]
    }
    return dashboard_html + lock_note, kb


def render_status_panel(info: Dict[str, Any]) -> Tuple[str, dict]:
    text = (
        "<b>📊 BẢNG ĐIỀU KHIỂN SIÊU BOT v5 GOD-MODE</b>\n"
        + quote([
            f"⏱ Uptime bot: {code(info['uptime'])}",
            f"⬇️ Tác vụ: {code(str(info['running']) + '/' + str(info['max_conc']))} • Hàng đợi: {code(info['queued'])} • Hẹn giờ: {code(info['sched'])}",
            f"🔋 Pin: {esc(info['battery'])}",
            f"🧠 RAM: {code(info['ram_bar'])} {esc(info['ram_txt'])}",
            f"💾 Bộ nhớ: {code(info['disk_bar'])} {esc(info['disk_txt'])}",
            f"🛠 yt-dlp: {code(info['ytdlp'])} • ffmpeg: {esc(info['ffmpeg'])}",
            f"⚡ Turbo: <b>{esc(info['turbo'])}</b> • 🛡 Sponsor: <b>{esc(info['sponsor'])}</b>",
            f"🛡 Sentry: <b>{esc(info['sentry'])}</b> • 🍪 Cookies: <b>{esc(info['cookies'])}</b>",
            f"🤖 AI: <b>{esc(info['ai'])}</b> • 🔒 Bảo mật: <b>{esc(info['lock'])}</b>",
        ])
    )
    kb = {
        "inline_keyboard": [
            [
                {"text": "🔄 Làm mới", "callback_data": "ui:status"},
                {"text": "🧹 Dọn rác", "callback_data": "act:clean"},
                {"text": "⬆️ Update", "callback_data": "act:update"},
            ],
            [
                {"text": "⚙️ Công tắc tự động", "callback_data": "dash:auto"},
                {"text": "📱 Điện thoại", "callback_data": "ui:phone"},
            ],
            [
                {"text": "🌐 Web Panel", "callback_data": "ui:panel"},
                {"text": "❌ Đóng", "callback_data": "dismiss:0"},
            ],
        ]
    }
    return text, kb


# ============================ RICH MEDIA PREVIEW CARD ============================

def render_link_preview(meta: Optional[Dict[str, Any]], url: str, key: str, tab: str = "dl") -> Tuple[str, dict]:
    """Thẻ Preview giàu thông tin kèm 2 tab nút gọn (Tải nhanh / Studio FX & AI)."""
    if _is_spotify(url):
        title = (meta or {}).get("title") or "Link Spotify Track"
        artist = (meta or {}).get("artist") or ""
        header = f"<b>🟢 {esc(title)}</b>"
        if artist:
            header += f"\n👤 {esc(artist)}"
        text = header + "\n" + quote([
            "• Tự động lấy ảnh bìa gốc Spotify &amp; nhúng ID3 tag",
            f"• Nguồn: {code(url[:55] + ('...' if len(url) > 55 else ''))}",
        ])
        kb = {
            "inline_keyboard": [
                [{"text": "🟢 Tải MP3 Spotify (kèm Bìa HD)", "callback_data": f"spotify:{key}"}],
                [
                    {"text": "🔊 Bass Boost", "callback_data": f"fxmenu_sp_bass:{key}"},
                    {"text": "🌙 Slowed+Reverb", "callback_data": f"fxmenu_sp_slowed:{key}"},
                ],
                [
                    {"text": "🎧 Lưu Jukebox", "callback_data": f"jkadd:{key}"},
                    {"text": "❌ Đóng", "callback_data": f"dismiss:{key}"},
                ],
            ]
        }
        return text, kb

    short_url = url if len(url) <= 64 else url[:61] + "..."
    if meta and meta.get("title"):
        lines = [
            f"👤 <b>Kênh:</b> {esc(str(meta.get('uploader') or 'N/A')[:45])}",
        ]
        meta_bits = []
        if meta.get("duration"):
            meta_bits.append(f"⏱ {fmt_duration(meta['duration'])}")
        if meta.get("view_count"):
            meta_bits.append(f"👁 {int(meta['view_count']):,}".replace(",", "."))
        if meta_bits:
            lines.append(" • ".join(meta_bits))
        if meta.get("sizes"):
            lines.append("📦 " + " • ".join(esc(s) for s in meta["sizes"]))
        text = f"<b>🎬 {esc(str(meta['title'])[:140])}</b>\n" + quote(lines)
    else:
        text = f"<b>📥 Chọn định dạng xử lý</b>\n" + quote([f"🔗 {code(short_url)}"])

    if tab == "fx":
        rows = [
            [
                {"text": "🔊 Bass", "callback_data": f"fx_bass:{key}"},
                {"text": "🌙 Slowed", "callback_data": f"fx_slowed:{key}"},
                {"text": "⚡ Nightcore", "callback_data": f"fx_nightcore:{key}"},
            ],
            [
                {"text": "🎧 8D", "callback_data": f"fx_8d:{key}"},
                {"text": "🔔 Chuông 30s", "callback_data": f"fx_ringtone:{key}"},
                {"text": "🎞 GIF 12s", "callback_data": f"gif:{key}"},
            ],
            [
                {"text": "📝 Phụ đề", "callback_data": f"sub:{key}"},
                {"text": "🖼 Ảnh bìa", "callback_data": f"thumb:{key}"},
                {"text": "🤖 Tóm tắt AI", "callback_data": f"ai_vid:{key}"},
            ],
            [
                {"text": "🚀 Aria2 16x", "callback_data": f"aria:{key}"},
                {"text": "⬅️ Tải nhanh", "callback_data": f"lptab:dl:{key}"},
                {"text": "❌ Đóng", "callback_data": f"dismiss:{key}"},
            ],
        ]
    else:
        rows = [
            [
                {"text": "🎬 Tốt nhất", "callback_data": f"best:{key}"},
                {"text": "📱 720p", "callback_data": f"720:{key}"},
                {"text": "⚡ 480p", "callback_data": f"480:{key}"},
            ],
            [
                {"text": "📦 &lt;50MB".replace("&lt;", "<"), "callback_data": f"small:{key}"},
                {"text": "🎵 MP3", "callback_data": f"mp3:{key}"},
                {"text": "🖼 Ảnh/Slide", "callback_data": f"photo:{key}"},
            ],
            [
                {"text": "💾 Lưu máy", "callback_data": f"save_best:{key}"},
                {"text": "♾️ Cất Vault", "callback_data": f"vault_put:{key}"},
                {"text": "🎛 FX & AI →", "callback_data": f"lptab:fx:{key}"},
            ],
        ]
        if _is_playlist(url):
            rows.append([
                {"text": "📋 Playlist Video", "callback_data": f"pl_vid:{key}"},
                {"text": "📋 Playlist MP3", "callback_data": f"pl_mp3:{key}"},
            ])
        rows.append([
            {"text": "🎧 Lưu Jukebox", "callback_data": f"jkadd:{key}"},
            {"text": "❌ Đóng", "callback_data": f"dismiss:{key}"},
        ])

    return text, {"inline_keyboard": rows}


# ============================ STUDIO KEYBOARDS ============================

def build_doc_studio_keyboard(key: str, is_pdf: bool = False) -> dict:
    rows = [
        [
            {"text": "🎧 Podcast MP3", "callback_data": f"doc_pod:{key}"},
            {"text": "🌐 Dịch VI/EN", "callback_data": f"doc_tr:{key}"},
        ],
        [
            {"text": "🤖 Tóm tắt AI", "callback_data": f"doc_ai:{key}"},
            {"text": "📄 Tách .txt", "callback_data": f"doc_txt:{key}"},
        ],
    ]
    if is_pdf:
        rows.append([
            {"text": "🗜 Nén PDF", "callback_data": f"doc_cmp:{key}"},
            {"text": "✂️ Tách trang", "callback_data": f"doc_spl:{key}"},
        ])
    rows.append([
        {"text": "💾 Lưu vào Docs", "callback_data": f"doc_sav:{key}"},
        {"text": "♾️ Cất Vault", "callback_data": f"doc_vlt:{key}"},
    ])
    rows.append([{"text": "❌ Đóng", "callback_data": f"dismiss:{key}"}])
    return {"inline_keyboard": rows}


def build_tg_image_keyboard(key: str) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "📝 OCR Việt/Anh", "callback_data": f"img_ocr:{key}"},
                {"text": "🔳 Quét QR", "callback_data": f"img_qr:{key}"},
            ],
            [
                {"text": "🎨 Tạo Sticker", "callback_data": f"img_stk:{key}"},
                {"text": "📄 Thêm gộp PDF", "callback_data": f"img_pdf:{key}"},
            ],
            [
                {"text": "🤖 Hỏi AI ảnh", "callback_data": f"img_ai:{key}"},
                {"text": "❌ Đóng", "callback_data": f"dismiss:{key}"},
            ],
        ]
    }


def build_tg_media_keyboard(key: str, is_video: bool) -> dict:
    if is_video:
        rows = [
            [
                {"text": "🎵 MP3", "callback_data": f"m_tomp3:{key}"},
                {"text": "📉 Nén", "callback_data": f"m_nen:{key}"},
                {"text": "🎞 GIF", "callback_data": f"m_gif:{key}"},
            ],
            [
                {"text": "🎨 Sticker 3s", "callback_data": f"m_stk:{key}"},
                {"text": "⏩ 1.5x", "callback_data": f"m_spd:{key}"},
                {"text": "🔄 Xoay 90°", "callback_data": f"m_rot:{key}"},
            ],
            [
                {"text": "🔇 Tắt tiếng", "callback_data": f"m_mute:{key}"},
                {"text": "♾️ Vault", "callback_data": f"m_vlt:{key}"},
            ],
        ]
    else:
        rows = [
            [
                {"text": "🎵 MP3", "callback_data": f"m_tomp3:{key}"},
                {"text": "🎙 Chép lời AI", "callback_data": f"m_stt:{key}"},
            ],
            [
                {"text": "🔔 Chuông 30s", "callback_data": f"m_ring:{key}"},
                {"text": "♾️ Cất Vault", "callback_data": f"m_vlt:{key}"},
            ],
        ]
    rows.append([
        {"text": "🔊 Bass", "callback_data": f"m_bass:{key}"},
        {"text": "🌙 Slowed", "callback_data": f"m_slowed:{key}"},
        {"text": "⚡ Nightcore", "callback_data": f"m_nc:{key}"},
        {"text": "🎧 8D", "callback_data": f"m_8d:{key}"},
    ])
    rows.append([{"text": "❌ Đóng", "callback_data": f"dismiss:{key}"}])
    return {"inline_keyboard": rows}


def render_bots_panel(bots: List[Dict[str, Any]], locked: bool) -> Tuple[str, dict]:
    if not locked:
        return (
            "<b>🔒 QUẢN LÝ BOT ĐANG BỊ KHÓA BẢO MẬT</b>\n"
            + quote([
                "Vì tính năng này có quyền Bật / Tắt / Xem log tiến trình Python trên máy, bạn cần <b>/lock</b> bot trước.",
            ]),
            {"inline_keyboard": [[{"text": "🔒 Khóa Bot Ngay", "callback_data": "tog:lock"}]]},
        )
    if not bots:
        return (
            "<b>🤖 QUẢN LÝ BOT PYTHON (~)</b>\n"
            + quote(["Không tìm thấy script <code>.py</code> phụ nào trong thư mục gốc <code>~</code>."]),
            {"inline_keyboard": [[{"text": "🔄 Làm mới", "callback_data": "ui:bots"}]]},
        )
    lines = []
    rows = []
    for idx, b in enumerate(bots[:8], 1):
        name = b["name"]
        if b["running"]:
            lines.append(
                f"🟢 {bold(name)} — PID {code(b['pid'])} • RAM {code(str(b['rss_mb']) + 'MB')}"
            )
            rows.append([
                {"text": f"📜 Log {name[:14]}", "callback_data": f"botctl:log:{name}"},
                {"text": "🔄 Restart", "callback_data": f"botctl:restart:{name}"},
                {"text": "⏹ Dừng", "callback_data": f"botctl:stop:{name}"},
            ])
        else:
            lines.append(f"⚪ {bold(name)} — Đã dừng")
            rows.append([
                {"text": f"📜 Log {name[:14]}", "callback_data": f"botctl:log:{name}"},
                {"text": f"▶️ Bật {name[:14]}", "callback_data": f"botctl:start:{name}"},
            ])
    rows.append([
        {"text": "🔄 Làm mới", "callback_data": "ui:bots"},
        {"text": "❌ Đóng", "callback_data": "dismiss:0"},
    ])
    text = "<b>🤖 QUẢN LÝ BOT PYTHON TRÊN TERMUX</b>\n" + quote(lines)
    return text, {"inline_keyboard": rows}
