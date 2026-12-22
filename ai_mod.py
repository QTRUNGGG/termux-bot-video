#!/usr/bin/env python3
"""
ai_mod.py — Tích hợp AI không cần SDK nặng (chỉ dùng requests).
Hỗ trợ:
- Google Gemini (GEMINI_API_KEY) — text, vision, audio, summarize, agent
- Groq (GROQ_API_KEY) — Llama 3.3 70B, Llama 4 Scout Vision, Whisper Large v3 Turbo
- AI Agent Router: chuyển yêu cầu tiếng Việt tự nhiên thành chuỗi hành động an toàn (allowlist).
"""

import base64
import json
import mimetypes
import os
import re
from typing import Any, Dict, List, Tuple

import requests

ALLOWED_AGENT_ACTIONS = {
    "download_best",
    "download_mp3",
    "download_fx",
    "search_yt",
    "weather",
    "rates",
    "phone_status",
    "remind",
    "expense",
    "note",
    "qr",
    "tts",
    "lyrics",
    "reply_text",
}

ALLOWED_FX_TYPES = {"bass", "slowed", "nightcore", "8d", "ringtone"}

GEMINI_MODELS = ("gemini-2.5-flash", "gemini-2.0-flash")
GROQ_TEXT_MODEL = "llama-3.3-70b-versatile"
GROQ_VISION_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"
GROQ_WHISPER_MODEL = "whisper-large-v3-turbo"


def has_ai(cfg: Dict[str, Any]) -> bool:
    return bool(str(cfg.get("GEMINI_API_KEY") or "").strip() or str(cfg.get("GROQ_API_KEY") or "").strip())


def ai_status_label(cfg: Dict[str, Any]) -> str:
    g = bool(str(cfg.get("GEMINI_API_KEY") or "").strip())
    q = bool(str(cfg.get("GROQ_API_KEY") or "").strip())
    if g and q:
        return "Gemini + Groq"
    if g:
        return "Gemini Flash"
    if q:
        return "Groq (Llama + Whisper)"
    return "Chưa cắm key (/setai)"


def _guess_mime(path: str, fallback: str = "application/octet-stream") -> str:
    mt, _ = mimetypes.guess_type(path)
    return mt or fallback


def _gemini_generate(api_key: str, parts: List[Dict[str, Any]], system_prompt: str = "", timeout: int = 45) -> Tuple[bool, str]:
    payload: Dict[str, Any] = {"contents": [{"parts": parts}]}
    if system_prompt:
        payload["system_instruction"] = {"parts": [{"text": system_prompt}]}

    last_err = ""
    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        try:
            r = requests.post(url, json=payload, timeout=timeout)
            if r.status_code == 404:
                last_err = f"Model {model} không khả dụng"
                continue
            data = r.json() if r.content else {}
            if not r.ok:
                msg = (data.get("error") or {}).get("message") or r.text[:200]
                last_err = f"Gemini lỗi ({r.status_code}): {msg}"
                continue
            cands = data.get("candidates") or []
            if not cands:
                last_err = "Gemini không trả nội dung."
                continue
            out_parts = (cands[0].get("content") or {}).get("parts") or []
            text = "\n".join(str(p.get("text") or "") for p in out_parts).strip()
            if text:
                return True, text
            last_err = "Phản hồi Gemini trống."
        except Exception as e:
            last_err = f"Lỗi kết nối Gemini: {e}"
    return False, last_err or "Không gọi được Gemini."


def _groq_chat(api_key: str, messages: List[Dict[str, Any]], model: str = GROQ_TEXT_MODEL, timeout: int = 45) -> Tuple[bool, str]:
    try:
        r = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": model, "messages": messages, "temperature": 0.4},
            timeout=timeout,
        )
        data = r.json() if r.content else {}
        if not r.ok:
            msg = (data.get("error") or {}).get("message") or r.text[:200]
            return False, f"Groq lỗi ({r.status_code}): {msg}"
        choices = data.get("choices") or []
        if not choices:
            return False, "Groq không trả nội dung."
        txt = str((choices[0].get("message") or {}).get("content") or "").strip()
        return (True, txt) if txt else (False, "Phản hồi Groq trống.")
    except Exception as e:
        return False, f"Lỗi kết nối Groq: {e}"


def ask_text(cfg: Dict[str, Any], prompt: str, system_prompt: str = "") -> Tuple[bool, str]:
    gem_key = str(cfg.get("GEMINI_API_KEY") or "").strip()
    groq_key = str(cfg.get("GROQ_API_KEY") or "").strip()
    if not gem_key and not groq_key:
        return False, "Chưa cấu hình AI API Key. Dùng /setai gemini <KEY> hoặc /setai groq <KEY>."

    sys_p = system_prompt or "Bạn là trợ lý AI tiếng Việt ngắn gọn, thông minh, trả lời rõ ràng và hữu ích."
    if gem_key:
        ok, res = _gemini_generate(gem_key, [{"text": prompt}], system_prompt=sys_p)
        if ok or not groq_key:
            return ok, res

    msgs: List[Dict[str, Any]] = [{"role": "system", "content": sys_p}, {"role": "user", "content": prompt}]
    return _groq_chat(groq_key, msgs, model=GROQ_TEXT_MODEL)


def ask_vision(cfg: Dict[str, Any], image_path: str, prompt: str) -> Tuple[bool, str]:
    gem_key = str(cfg.get("GEMINI_API_KEY") or "").strip()
    groq_key = str(cfg.get("GROQ_API_KEY") or "").strip()
    if not gem_key and not groq_key:
        return False, "Chưa cấu hình AI API Key. Dùng /setai gemini <KEY> hoặc /setai groq <KEY>."
    if not os.path.exists(image_path):
        return False, "Không tìm thấy file ảnh."

    with open(image_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    mime = _guess_mime(image_path, "image/jpeg")
    q = prompt.strip() or "Hãy mô tả chi tiết và trích xuất thông tin chính trong bức ảnh này bằng tiếng Việt."

    if gem_key:
        parts = [{"text": q}, {"inline_data": {"mime_type": mime, "data": b64}}]
        ok, res = _gemini_generate(gem_key, parts, system_prompt="Trả lời ngắn gọn, chính xác bằng tiếng Việt.")
        if ok or not groq_key:
            return ok, res

    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": q},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            ],
        }
    ]
    return _groq_chat(groq_key, messages, model=GROQ_VISION_MODEL, timeout=60)


def transcribe_audio(cfg: Dict[str, Any], audio_path: str) -> Tuple[bool, str]:
    groq_key = str(cfg.get("GROQ_API_KEY") or "").strip()
    gem_key = str(cfg.get("GEMINI_API_KEY") or "").strip()
    if not groq_key and not gem_key:
        return False, "Chưa cấu hình AI API Key. Dùng /setai groq <KEY> (khuyên dùng cho Whisper) hoặc /setai gemini <KEY>."
    if not os.path.exists(audio_path):
        return False, "Không tìm thấy file âm thanh."

    # Ưu tiên Groq Whisper Large v3 Turbo (rất nhanh & chuẩn tiếng Việt)
    if groq_key:
        try:
            with open(audio_path, "rb") as f:
                r = requests.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {groq_key}"},
                    data={"model": GROQ_WHISPER_MODEL, "language": "vi"},
                    files={"file": (os.path.basename(audio_path), f)},
                    timeout=90,
                )
            data = r.json() if r.content else {}
            if r.ok and data.get("text"):
                return True, str(data["text"]).strip()
            if not gem_key:
                return False, f"Groq Whisper lỗi: {str(data)[:200]}"
        except Exception as e:
            if not gem_key:
                return False, f"Lỗi gọi Groq Whisper: {e}"

    # Fallback Gemini audio inline
    size_mb = os.path.getsize(audio_path) / (1024 * 1024)
    if size_mb > 15:
        return False, "File âm thanh quá lớn (>15 MB) để gửi inline cho Gemini."
    with open(audio_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    mime = _guess_mime(audio_path, "audio/mpeg")
    parts = [
        {"text": "Hãy chép lời (transcribe) chính xác toàn bộ nội dung âm thanh này bằng đúng ngôn ngữ được nói."},
        {"inline_data": {"mime_type": mime, "data": b64}},
    ]
    return _gemini_generate(gem_key, parts, timeout=90)


def summarize_content(cfg: Dict[str, Any], title: str, content: str) -> Tuple[bool, str]:
    trimmed = (content or "").strip()[:28000]
    if not trimmed:
        return False, "Không có nội dung để tóm tắt."
    prompt = (
        f"Tiêu đề: {title or 'Tài liệu'}\n\n"
        "Hãy tóm tắt nội dung sau bằng tiếng Việt theo cấu trúc:\n"
        "• Ý chính (3–6 gạch đầu dòng ngắn gọn, dễ nhớ)\n"
        "• Con số / mốc quan trọng (nếu có)\n"
        "• Kết luận 1 câu\n\n"
        f"NỘI DUNG:\n{trimmed}"
    )
    return ask_text(cfg, prompt)


def validate_agent_plan(raw_json_str: str) -> List[Dict[str, Any]]:
    """Lọc & xác thực nghiêm ngặt danh sách hành động JSON từ AI Agent theo allowlist."""
    txt = (raw_json_str or "").strip()
    # Bóc khối ```json ... ``` nếu LLM bọc markdown
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, re.I)
    if m:
        txt = m.group(1).strip()
    # Tìm mảng JSON hoặc object chứa "actions"
    data = None
    try:
        data = json.loads(txt)
    except Exception:
        m_arr = re.search(r"(\[[\s\S]*\])", txt)
        if m_arr:
            try:
                data = json.loads(m_arr.group(1))
            except Exception:
                return []
    if isinstance(data, dict) and isinstance(data.get("actions"), list):
        raw_list = data["actions"]
    elif isinstance(data, list):
        raw_list = data
    else:
        return []

    safe_actions: List[Dict[str, Any]] = []
    for item in raw_list[:5]:
        if not isinstance(item, dict):
            continue
        act = str(item.get("action") or "").strip().lower()
        if act not in ALLOWED_AGENT_ACTIONS:
            continue
        clean: Dict[str, Any] = {"action": act}
        for field in ("query", "url", "text", "fx", "city", "time", "note", "amount", "kind"):
            if field in item and item[field] is not None:
                clean[field] = item[field]
        if act == "download_fx":
            fx = str(clean.get("fx") or "slowed").lower()
            clean["fx"] = fx if fx in ALLOWED_FX_TYPES else "slowed"
        safe_actions.append(clean)
    return safe_actions


def plan_agent_actions(cfg: Dict[str, Any], user_text: str) -> Tuple[bool, List[Dict[str, Any]], str]:
    """Chuyển yêu cầu tiếng Việt tự nhiên thành kế hoạch chuỗi hành động JSON an toàn."""
    sys_prompt = (
        "Bạn là bộ điều phối AI Agent cho bot Telegram trên Termux. "
        "Chỉ trả về DUY NHẤT 1 mảng JSON các hành động từ danh sách cho phép:\n"
        "- {\"action\":\"download_best\",\"url\":\"...\"}\n"
        "- {\"action\":\"download_mp3\",\"query\":\"tên bài hoặc url\"}\n"
        "- {\"action\":\"download_fx\",\"query\":\"tên bài hoặc url\",\"fx\":\"bass|slowed|nightcore|8d|ringtone\"}\n"
        "- {\"action\":\"search_yt\",\"query\":\"...\"}\n"
        "- {\"action\":\"weather\",\"city\":\"...\"}\n"
        "- {\"action\":\"rates\"}\n"
        "- {\"action\":\"phone_status\"}\n"
        "- {\"action\":\"remind\",\"time\":\"30m hoặc HH:MM\",\"text\":\"...\"}\n"
        "- {\"action\":\"expense\",\"amount\":35000,\"kind\":\"chi|thu\",\"note\":\"...\"}\n"
        "- {\"action\":\"note\",\"text\":\"...\"}\n"
        "- {\"action\":\"qr\",\"text\":\"...\"}\n"
        "- {\"action\":\"tts\",\"text\":\"...\"}\n"
        "- {\"action\":\"lyrics\",\"query\":\"...\"}\n"
        "- {\"action\":\"reply_text\",\"text\":\"câu trả lời trực tiếp bằng tiếng Việt\"}\n"
        "Nếu là câu hỏi/trò chuyện bình thường, trả về 1 phần tử reply_text."
    )
    ok, raw = ask_text(cfg, user_text, system_prompt=sys_prompt)
    if not ok:
        return False, [], raw
    actions = validate_agent_plan(raw)
    if not actions:
        return True, [{"action": "reply_text", "text": raw}], ""
    return True, actions, ""
