#!/usr/bin/env python3
"""
studio_mod.py — Xử lý Tài liệu (PDF/DOCX), Podcast MP3, Sticker WebP/WebM,
Biến đổi Video (speed/rotate/mute), Dịch thuật, Lyrics/Mixtape Jukebox,
Kho Lưu Trữ Telegram Vô Hạn (Vault chunk 45MB + SHA-256), và Phân loại thư mục thông minh.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests


# ============================ PHÂN LOẠI THƯ MỤC ============================

def categorize_save_folder(base_dir: str, url: str = "", is_audio: bool = False,
                           is_doc: bool = False, is_lan: bool = False) -> str:
    """Phân loại gọn file tải về theo nền tảng / loại file."""
    if is_lan:
        sub = "LAN_Uploads"
    elif is_doc:
        sub = "Docs"
    elif is_audio:
        sub = "Audio"
    else:
        low = (url or "").lower()
        if any(k in low for k in ("youtube.com", "youtu.be", "ytsearch")):
            sub = "YouTube"
        elif "tiktok.com" in low:
            sub = "TikTok"
        elif any(k in low for k in ("facebook.com", "fb.watch", "fb.com")):
            sub = "Facebook"
        elif "instagram.com" in low:
            sub = "Instagram"
        else:
            sub = "Other"
    return os.path.join(base_dir, sub)


# ============================ TRÍCH CHỮ TÀI LIỆU ============================

def extract_text_from_pdf(pdf_path: str) -> Tuple[bool, str]:
    if not os.path.exists(pdf_path):
        return False, "Không tìm thấy file PDF."

    # 1. pypdf (pure Python)
    try:
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        pages = []
        for idx, page in enumerate(reader.pages, 1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"--- Trang {idx} ---\n{txt}")
        if pages:
            return True, "\n\n".join(pages)
    except Exception:
        pass

    # 2. Fallback poppler pdftotext
    if shutil.which("pdftotext"):
        try:
            r = subprocess.run(["pdftotext", "-layout", pdf_path, "-"], capture_output=True, text=True, timeout=60)
            if r.returncode == 0 and (r.stdout or "").strip():
                return True, r.stdout.strip()
        except Exception:
            pass

    return False, "Không trích được chữ từ PDF (có thể là PDF ảnh scan — thử gửi ảnh hoặc cài: pip install pypdf)."


def extract_text_from_docx(docx_path: str) -> Tuple[bool, str]:
    if not os.path.exists(docx_path):
        return False, "Không tìm thấy file DOCX."

    # 1. python-docx nếu có
    try:
        import docx
        doc = docx.Document(docx_path)
        paras = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
        for tbl in doc.tables:
            for row in tbl.rows:
                vals = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                if vals:
                    paras.append(" | ".join(vals))
        if paras:
            return True, "\n".join(paras)
    except Exception:
        pass

    # 2. Pure-stdlib zipfile + XML fallback (luôn chạy được trên mọi máy Python 3!)
    try:
        with zipfile.ZipFile(docx_path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        lines: List[str] = []
        for p in root.iter(f"{{{ns['w']}}}p"):
            texts = [t.text for t in p.iter(f"{{{ns['w']}}}t") if t.text]
            joined = "".join(texts).strip()
            if joined:
                lines.append(joined)
        if lines:
            return True, "\n".join(lines)
        return False, "File DOCX trống (không có văn bản)."
    except Exception as e:
        return False, f"Lỗi đọc file DOCX: {e}"


def extract_document_text(file_path: str) -> Tuple[bool, str]:
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".pdf":
        return extract_text_from_pdf(file_path)
    if ext == ".docx":
        return extract_text_from_docx(file_path)
    if ext in (".txt", ".md", ".csv", ".srt", ".vtt"):
        try:
            txt = open(file_path, "r", encoding="utf-8", errors="ignore").read().strip()
            return (True, txt) if txt else (False, "File văn bản trống.")
        except Exception as e:
            return False, f"Lỗi đọc file: {e}"
    return False, f"Chưa hỗ trợ trích xuất định dạng {ext}."


# ============================ PODCAST MP3 ============================

def _split_podcast_chunks(text: str, max_chars: int = 1800) -> List[str]:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if len(clean) > 15000:
        clean = clean[:15000]
    chunks: List[str] = []
    while clean:
        if len(clean) <= max_chars:
            chunks.append(clean)
            break
        cut = clean.rfind(". ", 0, max_chars)
        if cut < max_chars // 2:
            cut = clean.rfind(" ", 0, max_chars)
        if cut <= 0:
            cut = max_chars
        chunks.append(clean[:cut + 1].strip())
        clean = clean[cut + 1:].strip()
    return chunks


def text_to_podcast_mp3(text: str, out_mp3: str, voice: str, work_dir: str,
                        tts_fn: Callable[[str, str, str], Tuple[bool, str]]) -> Tuple[bool, str]:
    """Chuyển tài liệu dài (tối đa 15.000 ký tự) thành 1 file Podcast MP3 mượt."""
    chunks = _split_podcast_chunks(text, max_chars=1800)
    if not chunks:
        return False, "Không có nội dung để đọc Podcast."

    seg_paths: List[str] = []
    engine_label = ""
    for idx, ch in enumerate(chunks, 1):
        seg_fp = os.path.join(work_dir, f"pod_seg_{idx:02d}.mp3")
        ok, info = tts_fn(ch, seg_fp, voice)
        if ok and os.path.exists(seg_fp) and os.path.getsize(seg_fp) > 0:
            seg_paths.append(seg_fp)
            engine_label = info

    if not seg_paths:
        return False, "Không tạo được đoạn audio nào cho Podcast."
    if len(seg_paths) == 1:
        shutil.copyfile(seg_paths[0], out_mp3)
        return True, f"{engine_label} (1 phần)"

    # Nối mượt bằng ffmpeg concat
    if shutil.which("ffmpeg"):
        list_fp = os.path.join(work_dir, "pod_list.txt")
        with open(list_fp, "w", encoding="utf-8") as f:
            for sp in seg_paths:
                esc_p = sp.replace("'", "'\\''")
                f.write(f"file '{esc_p}'\n")
        try:
            r = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", list_fp, "-c", "copy", out_mp3],
                capture_output=True, text=True, timeout=180,
            )
            if r.returncode == 0 and os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 0:
                return True, f"{engine_label} ({len(seg_paths)} phần)"
        except Exception:
            pass

    # Fallback nối byte MP3 thô
    with open(out_mp3, "wb") as out_f:
        for sp in seg_paths:
            with open(sp, "rb") as in_f:
                out_f.write(in_f.read())
    return True, f"{engine_label} ({len(seg_paths)} phần)"


# ============================ CÔNG CỤ PDF ============================

def parse_page_ranges(range_spec: str, max_pages: int) -> List[int]:
    """Chuyển chuỗi như '1-3,5,8-10' sang danh sách index 0-based hợp lệ."""
    if max_pages <= 0:
        return []
    result: List[int] = []
    seen = set()
    for part in re.split(r"[,;\s]+", (range_spec or "").strip()):
        if not part:
            continue
        m_rng = re.match(r"^(\d+)-(\d+)$", part)
        if m_rng:
            a, b = int(m_rng.group(1)), int(m_rng.group(2))
            if a > b:
                a, b = b, a
            for p in range(max(1, a), min(max_pages, b) + 1):
                if p - 1 not in seen:
                    seen.add(p - 1)
                    result.append(p - 1)
        elif part.isdigit():
            p = int(part)
            if 1 <= p <= max_pages and (p - 1) not in seen:
                seen.add(p - 1)
                result.append(p - 1)
    return result


def merge_images_to_pdf(img_paths: List[str], out_pdf: str) -> Tuple[bool, str]:
    if not img_paths:
        return False, "Chưa có ảnh nào để gộp PDF."
    try:
        from PIL import Image
        rgb_imgs = []
        for p in img_paths:
            im = Image.open(p).convert("RGB")
            rgb_imgs.append(im)
        first, rest = rgb_imgs[0], rgb_imgs[1:]
        first.save(out_pdf, save_all=True, append_images=rest)
        for im in rgb_imgs:
            im.close()
        return True, ""
    except ImportError:
        return False, "Thiếu Pillow. Chạy trên VPS: pip install Pillow"
    except Exception as e:
        return False, f"Lỗi gộp PDF: {e}"


def split_pdf_pages(in_pdf: str, range_spec: str, out_pdf: str) -> Tuple[bool, str]:
    try:
        from pypdf import PdfReader, PdfWriter
        reader = PdfReader(in_pdf)
        idxs = parse_page_ranges(range_spec, len(reader.pages))
        if not idxs:
            return False, f"Khoảng trang không hợp lệ (file có {len(reader.pages)} trang). Ví dụ: 1-5 hoặc 1,3,7"
        writer = PdfWriter()
        for i in idxs:
            writer.add_page(reader.pages[i])
        with open(out_pdf, "wb") as f:
            writer.write(f)
        return True, f"Đã tách {len(idxs)} trang ({len(reader.pages)} trang gốc)."
    except ImportError:
        return False, "Thiếu thư viện pypdf. Chạy: pip install pypdf"
    except Exception as e:
        return False, f"Lỗi tách PDF: {e}"


def compress_pdf(in_pdf: str, out_pdf: str) -> Tuple[bool, str]:
    try:
        from pypdf import PdfReader, PdfWriter
        reader = PdfReader(in_pdf)
        writer = PdfWriter()
        for page in reader.pages:
            page.compress_content_streams()
            writer.add_page(page)
        writer.add_metadata(reader.metadata or {})
        with open(out_pdf, "wb") as f:
            writer.write(f)
        return True, ""
    except ImportError:
        return False, "Thiếu thư viện pypdf. Chạy: pip install pypdf"
    except Exception as e:
        return False, f"Lỗi nén PDF: {e}"


# ============================ STICKER MAKER ============================

def image_to_sticker_webp(in_img: str, out_webp: str) -> Tuple[bool, str]:
    try:
        from PIL import Image
        im = Image.open(in_img).convert("RGBA")
        im.thumbnail((512, 512))
        im.save(out_webp, "WEBP", quality=88)
        im.close()
        return True, ""
    except Exception:
        pass

    if shutil.which("ffmpeg"):
        try:
            r = subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error", "-i", in_img,
                    "-vf", "scale='min(512,iw)':'min(512,ih)':force_original_aspect_ratio=decrease",
                    "-c:v", "libwebp", "-lossless", "0", "-q:v", "80", out_webp,
                ],
                capture_output=True, text=True, timeout=30,
            )
            if r.returncode == 0 and os.path.exists(out_webp):
                return True, ""
        except Exception:
            pass
    return False, "Cần Pillow hoặc ffmpeg để tạo Sticker (pip install Pillow)."


def video_to_sticker_webm(in_vid: str, out_webm: str) -> Tuple[bool, str]:
    if not shutil.which("ffmpeg"):
        return False, "Cần cài ffmpeg để tạo Sticker động."
    try:
        r = subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error", "-t", "3", "-i", in_vid, "-an",
                "-vf", "scale='min(512,iw)':'min(512,ih)':force_original_aspect_ratio=decrease,fps=30",
                "-c:v", "libvpx-vp9", "-threads", "1", "-b:v", "280k", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0",
                out_webm,
            ],
            capture_output=True, text=True, timeout=90,
        )
        if r.returncode == 0 and os.path.exists(out_webm):
            return True, ""
        return False, (r.stderr or "Lỗi chuyển WebM")[:200]
    except Exception as e:
        return False, str(e)


# ============================ BIẾN ĐỔI VIDEO ============================

def _build_atempo_chain(speed: float) -> str:
    s = max(0.25, min(4.0, float(speed)))
    parts = []
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:.3f}")
    return ",".join(parts)


def transform_video(in_path: str, out_path: str, op: str, param: str = "") -> Tuple[bool, str]:
    if not shutil.which("ffmpeg"):
        return False, "Cần cài ffmpeg."
    try:
        if op == "mute":
            cmd = ["ffmpeg", "-y", "-v", "error", "-i", in_path, "-an", "-c:v", "copy", out_path]
        elif op == "rotate":
            deg = str(param or "90").strip()
            if deg == "180":
                vf = "transpose=1,transpose=1"
            elif deg == "270":
                vf = "transpose=2"
            else:
                vf = "transpose=1"
            cmd = [
                "ffmpeg", "-y", "-v", "error", "-i", in_path,
                "-vf", vf, "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "24",
                "-c:a", "copy", "-movflags", "+faststart", out_path,
            ]
        elif op == "speed":
            try:
                spd = float(param or "1.5")
            except ValueError:
                spd = 1.5
            spd = max(0.5, min(2.0, spd))
            vf = f"setpts=PTS/{spd:.3f}"
            af = _build_atempo_chain(spd)
            cmd = [
                "ffmpeg", "-y", "-v", "error", "-i", in_path,
                "-filter:v", vf, "-filter:a", af,
                "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "25",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out_path,
            ]
        else:
            return False, f"Phép biến đổi không hợp lệ: {op}"

        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if r.returncode == 0 and os.path.exists(out_path):
            return True, ""
        # Nếu video không có audio track khi chỉnh speed -> retry chỉ filter video
        if op == "speed":
            cmd_no_a = [
                "ffmpeg", "-y", "-v", "error", "-i", in_path,
                "-an", "-filter:v", f"setpts=PTS/{max(0.5, min(2.0, float(param or 1.5))):.3f}",
                "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "25", "-movflags", "+faststart", out_path,
            ]
            r2 = subprocess.run(cmd_no_a, capture_output=True, text=True, timeout=300)
            if r2.returncode == 0 and os.path.exists(out_path):
                return True, ""
        return False, (r.stderr or "Lỗi ffmpeg")[:220]
    except Exception as e:
        return False, str(e)


# ============================ DỊCH THUẬT & LYRICS ============================

def translate_text(text: str, target_lang: str = "vi") -> Tuple[bool, str]:
    clean = (text or "").strip()
    if not clean:
        return False, "Không có văn bản để dịch."
    tl = re.sub(r"[^a-zA-Z-]", "", target_lang or "vi") or "vi"
    chunks = _split_podcast_chunks(clean, max_chars=1400)
    out_parts: List[str] = []
    for ch in chunks[:10]:
        try:
            url = (
                "https://translate.googleapis.com/translate_a/single"
                f"?client=gtx&sl=auto&tl={tl}&dt=t&q=" + urllib.parse.quote(ch)
            )
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            if not r.ok:
                return False, f"Lỗi dịch ({r.status_code})."
            data = r.json()
            segs = data[0] if isinstance(data, list) and data else []
            translated = "".join(str(s[0]) for s in segs if isinstance(s, list) and s and s[0])
            if translated:
                out_parts.append(translated)
        except Exception as e:
            return False, f"Lỗi dịch thuật: {e}"
    final = "\n".join(out_parts).strip()
    return (True, final) if final else (False, "Không dịch được nội dung.")


def fetch_lyrics(query: str) -> Tuple[bool, Dict[str, Any]]:
    """Kéo lời bài hát miễn phí qua LRCLib API (không cần key)."""
    q = (query or "").strip()
    if not q:
        return False, {"error": "Thiếu tên bài hát."}
    try:
        r = requests.get(
            "https://lrclib.net/api/search",
            params={"q": q},
            headers={"User-Agent": "VPSBotVideo/5.0"},
            timeout=15,
        )
        if not r.ok:
            return False, {"error": f"LRCLib trả mã {r.status_code}."}
        items = r.json() if r.content else []
        if not isinstance(items, list) or not items:
            return False, {"error": f"Không tìm thấy lời bài hát cho: {q}"}
        for it in items:
            plain = str(it.get("plainLyrics") or "").strip()
            synced = str(it.get("syncedLyrics") or "").strip()
            if plain or synced:
                lyrics_txt = plain or re.sub(r"^\[\d+:\d+(?:\.\d+)?\]\s*", "", synced, flags=re.M)
                return True, {
                    "title": str(it.get("trackName") or q),
                    "artist": str(it.get("artistName") or ""),
                    "album": str(it.get("albumName") or ""),
                    "lyrics": lyrics_txt,
                }
        return False, {"error": "Bài hát chưa có lời văn bản trên LRCLib."}
    except Exception as e:
        return False, {"error": f"Lỗi tìm lời bài hát: {e}"}


def build_mixtape(audio_paths: List[str], out_mp3: str) -> Tuple[bool, str]:
    """Ghép nhiều file nhạc thành 1 bản Mixtape nối mượt (crossfade 3 giây)."""
    valid = [p for p in audio_paths if p and os.path.exists(p)]
    if len(valid) < 2:
        return False, "Cần ít nhất 2 bài hát để ghép Mixtape."
    if not shutil.which("ffmpeg"):
        return False, "Cần cài ffmpeg để ghép Mixtape."

    # Ưu tiên crossfade nếu <= 6 bài (nhẹ cho CPU VPS)
    if len(valid) <= 6:
        inputs: List[str] = []
        for p in valid:
            inputs.extend(["-i", p])
        filters: List[str] = []
        prev = "[0:a]"
        for i in range(1, len(valid)):
            out_lbl = f"[cf{i}]" if i < len(valid) - 1 else "[aout]"
            filters.append(f"{prev}[{i}:a]acrossfade=d=3:c1=tri:c2=tri{out_lbl}")
            prev = out_lbl
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            *inputs,
            "-filter_complex", ";".join(filters),
            "-map", "[aout]",
            "-acodec", "libmp3lame", "-q:a", "2",
            out_mp3,
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=360)
            if r.returncode == 0 and os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 0:
                return True, f"Crossfade mượt ({len(valid)} bài)"
        except Exception:
            pass

    # Fallback concat chuẩn
    list_fp = out_mp3 + ".txt"
    with open(list_fp, "w", encoding="utf-8") as f:
        for p in valid:
            f.write(f"file '{p.replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'\n")
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", list_fp, "-acodec", "libmp3lame", "-q:a", "2", out_mp3],
            capture_output=True, text=True, timeout=300,
        )
        if r.returncode == 0 and os.path.exists(out_mp3):
            return True, f"Ghép nối ({len(valid)} bài)"
        return False, (r.stderr or "Lỗi ghép Mixtape")[:200]
    finally:
        try:
            os.remove(list_fp)
        except OSError:
            pass


# ============================ KHO TELEGRAM VAULT ============================

def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(blk)
    return h.hexdigest()


def split_file_for_vault(src_path: str, work_dir: str, chunk_mb: float = 45.0) -> Tuple[str, int, List[str]]:
    """Cắt file bất kỳ thành từng mảnh <= chunk_mb và trả về (sha256, total_bytes, chunk_paths)."""
    os.makedirs(work_dir, exist_ok=True)
    chunk_bytes = max(1, int(chunk_mb * 1024 * 1024))
    total_bytes = os.path.getsize(src_path)
    full_hash = hashlib.sha256()
    chunk_paths: List[str] = []
    base = os.path.basename(src_path)
    idx = 0

    with open(src_path, "rb") as src:
        while True:
            buf_remaining = chunk_bytes
            part_path = os.path.join(work_dir, f"{base}.part{idx:03d}")
            wrote_any = False
            with open(part_path, "wb") as dst:
                while buf_remaining > 0:
                    data = src.read(min(1024 * 1024, buf_remaining))
                    if not data:
                        break
                    dst.write(data)
                    full_hash.update(data)
                    buf_remaining -= len(data)
                    wrote_any = True
            if not wrote_any:
                try:
                    os.remove(part_path)
                except OSError:
                    pass
                break
            chunk_paths.append(part_path)
            idx += 1

    return full_hash.hexdigest(), total_bytes, chunk_paths


def reassemble_vault_file(chunk_paths: List[str], dest_path: str, expected_sha256: str) -> Tuple[bool, str]:
    """Ghép lại các mảnh Vault và xác thực mã băm SHA-256."""
    parent = os.path.dirname(os.path.abspath(dest_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = dest_path + ".tmp"
    h = hashlib.sha256()
    try:
        with open(tmp, "wb") as out_f:
            for cp in chunk_paths:
                if not os.path.exists(cp):
                    return False, f"Thiếu mảnh: {os.path.basename(cp)}"
                with open(cp, "rb") as in_f:
                    for blk in iter(lambda: in_f.read(1024 * 1024), b""):
                        out_f.write(blk)
                        h.update(blk)
        actual = h.hexdigest()
        if expected_sha256 and actual.lower() != expected_sha256.lower():
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False, f"Sai checksum SHA-256! File có thể bị lỗi khi tải."
        os.replace(tmp, dest_path)
        return True, actual
    except Exception as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False, f"Lỗi ghép file Vault: {e}"
