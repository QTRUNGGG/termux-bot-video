#!/usr/bin/env python3
"""
web_mod.py — Web Control Center (Dark Glassmorphism) + Cloudflare Tunnel cho VPS Linux v5.
- Stdlib ThreadingHTTPServer (không cần cài Flask/FastAPI).
- Bảo mật bằng mã PIN 4 số ngẫu nhiên + HMAC session cookie.
- Streaming multipart/raw upload theo chunk 64 KB thẳng ra đĩa (tối ưu RAM 512 MB).
- Tự động tắt sau 30 phút không có truy cập.
- Tích hợp cloudflared quick tunnel để truy cập từ xa an toàn.
"""

import hashlib
import hmac
import http.cookies
import http.server
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Tuple

TUNNEL_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)

PANEL_HTML = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>VPS Super-Bot v5 — Control Center</title>
<style>
  :root{--bg:#0b1020;--card:rgba(22,30,54,0.78);--border:rgba(148,163,184,0.18);--acc:#38bdf8;--acc2:#818cf8;--ok:#34d399;--err:#f87171;--txt:#e2e8f0;--mut:#94a3b8}
  *{box-sizing:border-box}
  body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:radial-gradient(circle at 10% 10%,#1e293b 0%,#0b1020 45%,#060913 100%);color:var(--txt);min-height:100vh;padding:16px}
  .wrap{max-width:980px;margin:0 auto}
  .glass{background:var(--card);backdrop-filter:blur(14px);border:1px solid var(--border);border-radius:16px;padding:16px;margin-bottom:14px;box-shadow:0 8px 30px rgba(0,0,0,0.35)}
  h1{margin:0 0 6px;font-size:1.35rem;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
  h2{margin:0 0 10px;font-size:1.05rem;color:#f1f5f9}
  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px}
  .stat{background:rgba(15,23,42,0.7);border:1px solid var(--border);border-radius:12px;padding:10px 12px}
  .stat .k{font-size:0.75rem;color:var(--mut)}
  .stat .v{font-size:1.05rem;font-weight:700;margin-top:2px;color:#fff}
  .tabs{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
  button,.btn{background:linear-gradient(135deg,var(--acc),var(--acc2));color:#fff;border:0;border-radius:10px;padding:9px 14px;font-weight:600;cursor:pointer;font-size:0.88rem;transition:opacity .15s}
  button:hover,.btn:hover{opacity:.9}
  button.sec{background:rgba(51,65,85,0.8)}
  button.red{background:rgba(239,68,68,0.85)}
  button.tab.act{box-shadow:0 0 0 2px #fff inset}
  input,select{background:rgba(15,23,42,0.85);color:#fff;border:1px solid var(--border);border-radius:10px;padding:9px 12px;font-size:0.9rem;width:100%}
  .row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
  .row > input{flex:1;min-width:180px}
  .drop{border:2px dashed rgba(56,189,248,0.45);border-radius:12px;padding:18px;text-align:center;color:var(--mut);margin-bottom:10px;cursor:pointer}
  .drop.ov{border-color:var(--ok);color:#fff;background:rgba(52,211,153,0.08)}
  .item{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:9px 10px;border-bottom:1px solid var(--border);flex-wrap:wrap}
  .item:last-child{border-bottom:0}
  .name{word-break:break-all;font-size:0.9rem}
  .mut{color:var(--mut);font-size:0.8rem}
  .bar-bg{height:8px;background:rgba(148,163,184,0.2);border-radius:99px;overflow:hidden;margin-top:4px}
  .bar-fg{height:100%;background:linear-gradient(90deg,var(--acc),var(--ok))}
  pre{background:#020617;border:1px solid var(--border);border-radius:10px;padding:10px;overflow:auto;max-height:280px;font-size:0.78rem;white-space:pre-wrap}
  video,audio{width:100%;margin-top:8px;border-radius:10px}
  .hide{display:none}
  .badge{font-size:0.75rem;padding:2px 8px;border-radius:99px;background:rgba(52,211,153,0.2);color:var(--ok)}
</style>
</head>
<body>
<div class="wrap">
  <div id="loginBox" class="glass" style="max-width:360px;margin:12vh auto;text-align:center">
    <h2>🔒 VPS Super-Bot v5</h2>
    <p class="mut">Nhập mã PIN 4 số hiển thị trên Telegram</p>
    <div class="row" style="margin-top:12px">
      <input id="pinInp" type="password" inputmode="numeric" maxlength="6" placeholder="••••">
      <button onclick="doLogin()">Mở khóa</button>
    </div>
    <p id="loginErr" style="color:var(--err);font-size:.85rem"></p>
  </div>

  <div id="app" class="hide">
    <div class="glass">
      <h1><span>🚀 VPS Control Center <span class="badge">v5 LINUX</span></span><button class="sec" onclick="refreshAll()">🔄 Làm mới</button></h1>
      <div class="grid" id="statsGrid"></div>
    </div>

    <div class="tabs">
      <button class="tab act" onclick="showTab('dl',this)">🎬 Tải nhanh</button>
      <button class="tab sec" onclick="showTab('files',this)">📂 File &amp; Upload</button>
      <button class="tab sec" onclick="showTab('exp',this)">💰 Chi tiêu</button>
      <button class="tab sec" onclick="showTab('bots',this)">🤖 Bot &amp; Log</button>
    </div>

    <div id="t_dl" class="glass">
      <h2>🎬 Gửi link tải trực tiếp về bot</h2>
      <div class="row">
        <input id="dlUrl" placeholder="Dán link YouTube, TikTok, FB, IG, Spotify...">
        <select id="dlMode" style="max-width:160px">
          <option value="best">Video tốt nhất</option>
          <option value="720">Video 720p</option>
          <option value="480">Video 480p</option>
          <option value="mp3">Audio MP3</option>
          <option value="save_best">Lưu vào VPS</option>
        </select>
        <button onclick="sendDownload()">Tải ngay</button>
      </div>
      <p id="dlMsg" class="mut" style="margin-top:10px"></p>
    </div>

    <div id="t_files" class="glass hide">
      <h2>📂 Quản lý thư mục downloads/ &amp; Upload streaming</h2>
      <div class="row" style="margin-bottom:10px">
        <input id="subDir" placeholder="Thư mục con trong downloads/ (vd: YouTube, LAN_Uploads)" onchange="loadFiles()">
        <button class="sec" onclick="loadFiles()">Mở</button>
      </div>
      <div class="drop" id="dropZone" onclick="document.getElementById('fInp').click()">
        Kéo thả file vào đây hoặc chạm để tải lên VPS (vào downloads/LAN_Uploads)
        <input id="fInp" type="file" multiple class="hide" onchange="uploadFiles(this.files)">
      </div>
      <div id="upMsg" class="mut"></div>
      <div id="playerBox"></div>
      <div id="fileList"></div>
    </div>

    <div id="t_exp" class="glass hide">
      <h2>💰 Thống kê chi tiêu 30 ngày</h2>
      <div id="expBox"></div>
    </div>

    <div id="t_bots" class="glass hide">
      <h2>🤖 Quản lý tiến trình Python &amp; systemd trên VPS</h2>
      <div id="botList"></div>
      <div id="logBox" class="hide" style="margin-top:12px">
        <h2 id="logTitle">Log</h2>
        <pre id="logPre"></pre>
      </div>
    </div>
  </div>
</div>

<script>
const $=id=>document.getElementById(id);
function showTab(name,btn){
  ['dl','files','exp','bots'].forEach(t=>$('t_'+t).classList.toggle('hide',t!==name));
  document.querySelectorAll('.tab').forEach(b=>{b.classList.remove('act');b.classList.add('sec')});
  btn.classList.add('act');btn.classList.remove('sec');
  if(name==='files')loadFiles();
  if(name==='exp')loadExp();
  if(name==='bots')loadBots();
}
async function api(url,opts){
  const r=await fetch(url,opts);
  if(r.status===401){$('app').classList.add('hide');$('loginBox').classList.remove('hide');throw new Error('401');}
  return r;
}
async function doLogin(){
  const pin=$('pinInp').value.trim();
  const r=await fetch('/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({pin})});
  if(r.ok){$('loginErr').textContent='';$('loginBox').classList.add('hide');$('app').classList.remove('hide');refreshAll();}
  else{$('loginErr').textContent='Sai mã PIN!';}
}
async function refreshAll(){
  const r=await api('/api/status');const d=await r.json();
  $('statsGrid').innerHTML=`
    <div class="stat"><div class="k">CPU / Load</div><div class="v">${d.cpu_load||'N/A'}</div></div>
    <div class="stat"><div class="k">RAM</div><div class="v">${d.ram||'N/A'}</div></div>
    <div class="stat"><div class="k">Ổ đĩa (/) trống</div><div class="v">${d.disk||'N/A'}</div></div>
    <div class="stat"><div class="k">Đang tải / Chờ</div><div class="v">${d.running} / ${d.queued}</div></div>
    <div class="stat"><div class="k">Uptime VPS</div><div class="v">${d.uptime||'N/A'}</div></div>`;
}
async function sendDownload(){
  const url=$('dlUrl').value.trim(),mode=$('dlMode').value;
  if(!url)return;
  const r=await api('/api/download',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url,mode})});
  const d=await r.json();
  $('dlMsg').textContent=d.ok?'✅ '+d.message:'❌ '+d.message;
  if(d.ok)$('dlUrl').value='';
  refreshAll();
}
async function loadFiles(){
  const sub=$('subDir').value.trim();
  const r=await api('/api/files?sub='+encodeURIComponent(sub));
  const d=await r.json();
  if(!d.ok){$('fileList').innerHTML='<p class="mut">'+d.message+'</p>';return;}
  let h='';
  (d.dirs||[]).forEach(dn=>{
    const nxt=sub?sub+'/'+dn:dn;
    h+=`<div class="item"><span class="name">📁 ${dn}</span><button class="sec" onclick="$('subDir').value='${nxt.replace(/'/g,"\\'")}';loadFiles()">Mở</button></div>`;
  });
  (d.files||[]).forEach(f=>{
    const enc=encodeURIComponent(f.rel);
    const isVid=/\.(mp4|webm|mkv|mov)$/i.test(f.name);
    const isAud=/\.(mp3|m4a|ogg|opus|wav)$/i.test(f.name);
    h+=`<div class="item"><span class="name">📄 ${f.name} <span class="mut">(${f.size_mb.toFixed(1)} MB)</span></span><div class="row">
      ${isVid?`<button class="sec" onclick="playMedia('video','${enc}')">▶</button>`:''}
      ${isAud?`<button class="sec" onclick="playMedia('audio','${enc}')">▶</button>`:''}
      <a class="btn" href="/api/file?rel=${enc}" download>Tải</a>
      <button class="red" onclick="delFile('${enc}')">Xóa</button>
    </div></div>`;
  });
  $('fileList').innerHTML=h||'<p class="mut">Thư mục trống.</p>';
}
function playMedia(type,enc){
  const u=`/api/file?rel=${enc}&inline=1`;
  $('playerBox').innerHTML=type==='video'?`<video controls autoplay src="${u}"></video>`:`<audio controls autoplay src="${u}"></audio>`;
}
async function delFile(enc){
  if(!confirm('Xóa file này?'))return;
  await api(`/api/file?rel=${enc}`,{method:'DELETE'});
  loadFiles();
}
async function uploadFiles(files){
  if(!files||!files.length)return;
  $('upMsg').textContent='Đang tải lên '+files.length+' file...';
  const fd=new FormData();
  for(const f of files)fd.append('file',f);
  const r=await api('/api/upload',{method:'POST',body:fd});
  const d=await r.json();
  $('upMsg').textContent=d.ok?'✅ Đã lưu '+d.count+' file vào downloads/LAN_Uploads':'❌ '+(d.message||'Lỗi upload');
  loadFiles();
}
const dz=$('dropZone');
dz.addEventListener('dragover',e=>{e.preventDefault();dz.classList.add('ov')});
dz.addEventListener('dragleave',()=>dz.classList.remove('ov'));
dz.addEventListener('drop',e=>{e.preventDefault();dz.classList.remove('ov');uploadFiles(e.dataTransfer.files)});
async function loadExp(){
  const r=await api('/api/expenses');const d=await r.json();
  const fmt=n=>Number(n||0).toLocaleString('vi-VN')+' đ';
  let h=`<div class="grid" style="margin-bottom:12px">
    <div class="stat"><div class="k">Tổng chi (30 ngày)</div><div class="v" style="color:var(--err)">${fmt(d.total_chi)}</div></div>
    <div class="stat"><div class="k">Tổng thu</div><div class="v" style="color:var(--ok)">${fmt(d.total_thu)}</div></div>
    <div class="stat"><div class="k">Cân đối</div><div class="v">${fmt(d.balance)}</div></div></div>`;
  (d.categories||[]).forEach(([c,a])=>{
    const pct=d.total_chi>0?Math.round(a*100/d.total_chi):0;
    h+=`<div style="margin-bottom:8px"><div class="row" style="justify-content:space-between"><span>${c}</span><span class="mut">${fmt(a)} (${pct}%)</span></div><div class="bar-bg"><div class="bar-fg" style="width:${pct}%"></div></div></div>`;
  });
  $('expBox').innerHTML=h;
}
async function loadBots(){
  const r=await api('/api/bots');const d=await r.json();
  let h='';
  (d.bots||[]).forEach(b=>{
    const ico=b.kind==='systemd'?'⚙️':'🐍';
    h+=`<div class="item"><span class="name">${b.running?'🟢':'⚪'} ${ico} <b>${b.name}</b> <span class="mut">${b.running?'PID '+b.pid+' • '+b.rss_mb+'MB':'Đã dừng'}</span></span><div class="row">
      <button class="sec" onclick="viewLog('${b.name}')">Log</button>
      ${b.running?`<button class="sec" onclick="botAct('${b.name}','restart')">Restart</button><button class="red" onclick="botAct('${b.name}','stop')">Dừng</button>`:`<button onclick="botAct('${b.name}','start')">Bật</button>`}
    </div></div>`;
  });
  $('botList').innerHTML=h||'<p class="mut">Không có bot phụ hay systemd service nào.</p>';
}
async function botAct(name,action){
  await api('/api/bots/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,action})});
  setTimeout(loadBots,800);
}
async function viewLog(name){
  const r=await api('/api/bots/log?name='+encodeURIComponent(name));const d=await r.json();
  $('logTitle').textContent='📜 Log: '+name;
  $('logPre').textContent=d.log||'';
  $('logBox').classList.remove('hide');
}
api('/api/status').then(()=>{ $('loginBox').classList.add('hide');$('app').classList.remove('hide');refreshAll(); }).catch(()=>{});
</script>
</body>
</html>
"""


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.0)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _safe_join(base_dir: str, rel_path: str) -> Optional[str]:
    base_abs = os.path.abspath(base_dir)
    target = os.path.abspath(os.path.join(base_abs, (rel_path or "").lstrip("/\\")))
    if target == base_abs or target.startswith(base_abs + os.sep):
        return target
    return None


def _stream_multipart_upload(rfile, content_length: int, boundary: bytes, dest_dir: str) -> int:
    """Đọc multipart/form-data theo chunk 64 KB và ghi thẳng xuống đĩa (không nạp toàn bộ vào RAM)."""
    if content_length <= 0 or not boundary:
        return 0
    chunk_size = 65536
    first_delim = b"--" + boundary
    delimiter = b"\r\n--" + boundary
    remaining = content_length
    buf = bytearray()
    count = 0

    def _read_more() -> bool:
        nonlocal remaining
        if remaining <= 0:
            return False
        to_read = min(chunk_size, remaining)
        data = rfile.read(to_read)
        if not data:
            remaining = 0
            return False
        remaining -= len(data)
        buf.extend(data)
        return True

    # Tìm boundary mở đầu
    while True:
        pos = buf.find(first_delim)
        if pos != -1:
            after = pos + len(first_delim)
            while len(buf) < after + 2 and _read_more():
                pass
            if buf[after:after + 2] == b"--":
                return 0
            if buf[after:after + 2] == b"\r\n":
                del buf[:after + 2]
            else:
                del buf[:after]
            break
        if len(buf) > len(first_delim) + 4:
            del buf[:len(buf) - len(first_delim) - 4]
        if not _read_more():
            return 0

    # Đọc từng part theo stream
    while True:
        sep_idx = buf.find(b"\r\n\r\n")
        while sep_idx == -1:
            if len(buf) > 65536:
                return count
            if not _read_more():
                return count
            sep_idx = buf.find(b"\r\n\r\n")

        hdr_txt = bytes(buf[:sep_idx]).decode("utf-8", "ignore")
        del buf[:sep_idx + 4]

        m_fn = re.search(r'filename="([^"]+)"', hdr_txt)
        out_f = None
        if m_fn:
            safe_n = os.path.basename(m_fn.group(1).replace("\\", "/"))
            target = _safe_join(dest_dir, safe_n) if safe_n else None
            if target:
                out_f = open(target, "wb")

        try:
            while True:
                pos = buf.find(delimiter)
                if pos != -1:
                    if out_f is not None and pos > 0:
                        out_f.write(buf[:pos])
                    if out_f is not None:
                        out_f.close()
                        out_f = None
                        count += 1
                    after = pos + len(delimiter)
                    while len(buf) < after + 2 and _read_more():
                        pass
                    suffix = bytes(buf[after:after + 2])
                    if suffix == b"--":
                        return count
                    if suffix == b"\r\n":
                        del buf[:after + 2]
                        break
                    del buf[:after]
                    break
                keep = len(delimiter)
                if len(buf) > keep:
                    flush_n = len(buf) - keep
                    if out_f is not None:
                        out_f.write(buf[:flush_n])
                    del buf[:flush_n]
                if not _read_more():
                    if out_f is not None:
                        if buf:
                            out_f.write(buf)
                        out_f.close()
                        out_f = None
                        count += 1
                    return count
        finally:
            if out_f is not None:
                try:
                    out_f.close()
                except Exception:
                    pass


class WebControlServer:
    """Web Control Center bảo mật bằng PIN 4 số, auto-off 30 phút & Cloudflare Quick Tunnel."""

    def __init__(self, save_dir: str, port: int = 8765, idle_timeout_sec: int = 1800,
                 callbacks: Optional[Dict[str, Callable]] = None):
        self.save_dir = os.path.abspath(save_dir)
        os.makedirs(self.save_dir, exist_ok=True)
        os.makedirs(os.path.join(self.save_dir, "LAN_Uploads"), exist_ok=True)

        self.requested_port = int(port or 8765)
        self.port = self.requested_port
        self.idle_timeout_sec = max(60, int(idle_timeout_sec))
        self.callbacks = callbacks or {}

        self.pin = f"{secrets.randbelow(10000):04d}"
        self._secret = secrets.token_bytes(32)
        self._session_token = hmac.new(self._secret, self.pin.encode(), hashlib.sha256).hexdigest()
        self._last_activity = time.time()
        self._httpd: Optional[http.server.ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._watchdog: Optional[threading.Thread] = None
        self._tunnel_proc: Optional[subprocess.Popen] = None
        self.tunnel_url: Optional[str] = None
        self.running = False
        self._lock = threading.Lock()

    @property
    def lan_url(self) -> str:
        return f"http://{_lan_ip()}:{self.port}"

    def active_url(self) -> Optional[str]:
        if not self.running:
            return None
        return self.tunnel_url or self.lan_url

    def touch(self) -> None:
        self._last_activity = time.time()

    def _is_authed(self, headers) -> bool:
        cookie_hdr = headers.get("Cookie") or ""
        if not cookie_hdr:
            return False
        c = http.cookies.SimpleCookie()
        try:
            c.load(cookie_hdr)
        except Exception:
            return False
        tok = c["tv5_sess"].value if "tv5_sess" in c else ""
        return bool(tok and hmac.compare_digest(tok, self._session_token))

    def _make_handler(self):
        srv = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _send_json(self, code: int, obj: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
                data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def _require_auth(self) -> bool:
                if not srv._is_authed(self.headers):
                    self._send_json(401, {"ok": False, "message": "Unauthorized"})
                    return False
                srv.touch()
                return True

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                qs = urllib.parse.parse_qs(parsed.query)

                if path == "/":
                    srv.touch()
                    body = PANEL_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if not self._require_auth():
                    return

                if path == "/api/status":
                    fn = srv.callbacks.get("status")
                    info = fn() if fn else {"cpu_load": "N/A", "ram": "N/A", "disk": "N/A", "running": 0, "queued": 0, "uptime": "N/A"}
                    self._send_json(200, info)
                    return

                if path == "/api/expenses":
                    fn = srv.callbacks.get("expenses")
                    self._send_json(200, fn() if fn else {"total_chi": 0, "total_thu": 0, "balance": 0, "categories": []})
                    return

                if path == "/api/bots":
                    fn = srv.callbacks.get("bots")
                    self._send_json(200, {"ok": True, "bots": fn() if fn else []})
                    return

                if path == "/api/bots/log":
                    name = (qs.get("name") or [""])[0]
                    fn = srv.callbacks.get("bot_log")
                    self._send_json(200, {"ok": True, "log": fn(name) if fn else ""})
                    return

                if path == "/api/files":
                    sub = (qs.get("sub") or [""])[0]
                    base = srv.save_dir
                    target = _safe_join(base, sub)
                    if not target or not os.path.isdir(target):
                        self._send_json(200, {"ok": False, "message": "Thư mục không tồn tại."})
                        return
                    dirs, files = [], []
                    for entry in sorted(os.scandir(target), key=lambda e: e.name.lower()):
                        rel = os.path.relpath(entry.path, base).replace("\\", "/")
                        if entry.is_dir():
                            dirs.append(entry.name)
                        elif entry.is_file():
                            files.append({
                                "name": entry.name,
                                "rel": rel,
                                "size_mb": entry.stat().st_size / (1024 * 1024),
                            })
                    self._send_json(200, {"ok": True, "dirs": dirs, "files": files[:100]})
                    return

                if path == "/api/file":
                    rel = (qs.get("rel") or [""])[0]
                    inline = (qs.get("inline") or ["0"])[0] == "1"
                    target = _safe_join(srv.save_dir, rel)
                    if not target or not os.path.isfile(target):
                        self.send_response(404)
                        self.end_headers()
                        return
                    fsize = os.path.getsize(target)
                    ctype, _ = mimetypes.guess_type(target)
                    ctype = ctype or "application/octet-stream"
                    fname = os.path.basename(target)

                    rng = self.headers.get("Range")
                    start, end = 0, max(0, fsize - 1)
                    status = 200
                    if fsize > 0 and rng and rng.startswith("bytes="):
                        m = re.match(r"bytes=(\d+)-(\d*)", rng)
                        if m:
                            start = int(m.group(1))
                            end = int(m.group(2)) if m.group(2) else fsize - 1
                            end = min(end, fsize - 1)
                            if start <= end:
                                status = 206
                    length = (end - start + 1) if fsize > 0 else 0
                    self.send_response(status)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(length))
                    if status == 206:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{fsize}")
                    disp = "inline" if inline else f'attachment; filename="{urllib.parse.quote(fname)}"'
                    self.send_header("Content-Disposition", disp)
                    self.end_headers()
                    with open(target, "rb") as f:
                        f.seek(start)
                        rem = length
                        while rem > 0:
                            chunk = f.read(min(65536, rem))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            rem -= len(chunk)
                    return

                self._send_json(404, {"ok": False, "message": "Not found"})

            def do_POST(self):
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                qs = urllib.parse.parse_qs(parsed.query)

                if path == "/login":
                    srv.touch()
                    ln = int(self.headers.get("Content-Length") or 0)
                    body = self.rfile.read(ln) if ln > 0 else b"{}"
                    try:
                        pin = str((json.loads(body.decode("utf-8")) or {}).get("pin") or "").strip()
                    except Exception:
                        pin = ""
                    if hmac.compare_digest(pin, srv.pin):
                        self._send_json(
                            200, {"ok": True},
                            extra_headers={"Set-Cookie": f"tv5_sess={srv._session_token}; HttpOnly; Path=/; SameSite=Lax"},
                        )
                    else:
                        self._send_json(403, {"ok": False, "message": "Sai PIN"})
                    return

                if not self._require_auth():
                    return

                if path == "/api/download":
                    ln = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(ln).decode("utf-8") or "{}")
                    url = str(body.get("url") or "").strip()
                    mode = str(body.get("mode") or "best").strip()
                    fn = srv.callbacks.get("enqueue_dl")
                    if fn and url.startswith(("http://", "https://")):
                        fn(url, mode)
                        self._send_json(200, {"ok": True, "message": "Đã đẩy vào hàng đợi tải trên bot!"})
                    else:
                        self._send_json(400, {"ok": False, "message": "Link không hợp lệ."})
                    return

                if path == "/api/bots/action":
                    ln = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(ln).decode("utf-8") or "{}")
                    name = str(body.get("name") or "")
                    action = str(body.get("action") or "")
                    fn = srv.callbacks.get("bot_action")
                    if fn:
                        ok, msg = fn(name, action)
                        self._send_json(200, {"ok": ok, "message": msg})
                    else:
                        self._send_json(400, {"ok": False, "message": "Không khả dụng."})
                    return

                if path == "/api/upload":
                    ctype = self.headers.get("Content-Type") or ""
                    dest_dir = os.path.join(srv.save_dir, "LAN_Uploads")
                    os.makedirs(dest_dir, exist_ok=True)
                    ln = int(self.headers.get("Content-Length") or 0)
                    count = 0
                    if "multipart/form-data" in ctype and "boundary=" in ctype:
                        b_str = ctype.split("boundary=", 1)[1].split(";", 1)[0].strip().strip('"')
                        boundary = b_str.encode("utf-8", "ignore")
                        count = _stream_multipart_upload(self.rfile, ln, boundary, dest_dir)
                    else:
                        raw_name = os.path.basename((qs.get("name") or [f"upload_{int(time.time())}"])[0])
                        target = _safe_join(dest_dir, raw_name) if raw_name else None
                        if target and ln >= 0:
                            rem = ln
                            with open(target, "wb") as f:
                                while rem > 0:
                                    chunk = self.rfile.read(min(65536, rem))
                                    if not chunk:
                                        break
                                    f.write(chunk)
                                    rem -= len(chunk)
                            count = 1
                    self._send_json(200, {"ok": True, "count": count})
                    return

                self._send_json(404, {"ok": False, "message": "Not found"})

            def do_DELETE(self):
                if not self._require_auth():
                    return
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/api/file":
                    self._send_json(404, {"ok": False})
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                rel = (qs.get("rel") or [""])[0]
                target = _safe_join(srv.save_dir, rel)
                if target and os.path.isfile(target):
                    try:
                        os.remove(target)
                        self._send_json(200, {"ok": True})
                        return
                    except OSError as e:
                        self._send_json(500, {"ok": False, "message": str(e)})
                        return
                self._send_json(404, {"ok": False, "message": "File không tồn tại."})

        return Handler

    def start(self, with_tunnel: bool = False) -> Tuple[bool, str]:
        with self._lock:
            if self.running:
                if with_tunnel and not self.tunnel_url:
                    self._start_tunnel()
                return True, self.active_url() or self.lan_url

            handler_cls = self._make_handler()
            httpd = None
            for cand_port in (self.requested_port, 0):
                try:
                    httpd = http.server.ThreadingHTTPServer(("0.0.0.0", cand_port), handler_cls)
                    break
                except OSError:
                    continue
            if not httpd:
                return False, "Không mở được cổng Web Server."

            self._httpd = httpd
            self.port = httpd.server_address[1]
            self.running = True
            self.touch()

            self._thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            self._thread.start()

            self._watchdog = threading.Thread(target=self._idle_loop, daemon=True)
            self._watchdog.start()

            if with_tunnel:
                self._start_tunnel()
            return True, self.active_url() or self.lan_url

    def _start_tunnel(self) -> Optional[str]:
        if not shutil.which("cloudflared"):
            return None
        try:
            proc = subprocess.Popen(
                ["cloudflared", "tunnel", "--url", f"http://127.0.0.1:{self.port}", "--no-autoupdate"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self._tunnel_proc = proc
            found_url: List[str] = []

            def _read():
                assert proc.stdout is not None
                for line in proc.stdout:
                    m = TUNNEL_URL_RE.search(line)
                    if m and not found_url:
                        found_url.append(m.group(0))
                        self.tunnel_url = m.group(0)

            rt = threading.Thread(target=_read, daemon=True)
            rt.start()
            deadline = time.time() + 12.0
            while time.time() < deadline and not self.tunnel_url and proc.poll() is None:
                time.sleep(0.25)
            return self.tunnel_url
        except Exception:
            return None

    def _idle_loop(self) -> None:
        while self.running:
            if time.time() - self._last_activity > self.idle_timeout_sec:
                self.stop()
                return
            time.sleep(5.0)

    def stop(self) -> None:
        with self._lock:
            self.running = False
            self.tunnel_url = None
            if self._tunnel_proc:
                try:
                    self._tunnel_proc.terminate()
                    self._tunnel_proc.wait(timeout=3)
                except Exception:
                    try:
                        self._tunnel_proc.kill()
                    except Exception:
                        pass
                self._tunnel_proc = None
            if self._httpd:
                try:
                    self._httpd.shutdown()
                    self._httpd.server_close()
                except Exception:
                    pass
                self._httpd = None
