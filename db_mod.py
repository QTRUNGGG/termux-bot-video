#!/usr/bin/env python3
"""
db_mod.py — Tầng lưu trữ SQLite an toàn đa luồng cho Termux Super-Bot v5.
Quản lý 10 bảng:
  history, schedules, expenses, notes, reminders,
  web_watches, channels, vault_files, jukebox, macros
Hỗ trợ tự động migrate từ file JSON cũ (bot_video_history.json / bot_video_schedule.json).
"""

import json
import os
import sqlite3
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple


class BotDB:
    """Thread-safe SQLite database wrapper (WAL mode, chmod 600)."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False, timeout=15)
        self._conn.row_factory = sqlite3.Row
        try:
            os.chmod(db_path, 0o600)
        except OSError:
            pass
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    mode TEXT NOT NULL,
                    url TEXT NOT NULL,
                    title TEXT DEFAULT '',
                    size_mb REAL DEFAULT 0.0
                );
                CREATE INDEX IF NOT EXISTS idx_history_chat_ts ON history(chat_id, ts DESC);

                CREATE TABLE IF NOT EXISTS schedules (
                    id TEXT PRIMARY KEY,
                    chat_id INTEGER NOT NULL,
                    run_ts REAL NOT NULL,
                    run_str TEXT NOT NULL,
                    url TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'best'
                );
                CREATE INDEX IF NOT EXISTS idx_sched_run ON schedules(run_ts ASC);

                CREATE TABLE IF NOT EXISTS expenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    amount INTEGER NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'chi',
                    category TEXT NOT NULL DEFAULT 'Khác',
                    note TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_exp_chat_ts ON expenses(chat_id, ts DESC);

                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    content TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    run_ts REAL NOT NULL,
                    run_str TEXT NOT NULL,
                    content TEXT NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_rem_due ON reminders(done, run_ts ASC);

                CREATE TABLE IF NOT EXISTS web_watches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    last_hash TEXT DEFAULT '',
                    last_snippet TEXT DEFAULT '',
                    updated_ts INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS channels (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    feed_url TEXT NOT NULL,
                    last_entry_id TEXT DEFAULT '',
                    updated_ts INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS vault_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    total_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    chunk_count INTEGER NOT NULL,
                    chunks_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jukebox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    artist TEXT DEFAULT '',
                    source_url TEXT DEFAULT '',
                    local_path TEXT DEFAULT '',
                    duration INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS macros (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    command TEXT NOT NULL,
                    UNIQUE(chat_id, name)
                );

                CREATE TABLE IF NOT EXISTS meta_kv (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                );
                """
            )
            self._conn.commit()
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # -------------------- MIGRATION --------------------

    def migrate_legacy_json(self, history_json_path: str, schedule_json_path: str) -> Dict[str, int]:
        """Import dữ liệu cũ từ JSON sang SQLite đúng 1 lần."""
        imported = {"history": 0, "schedules": 0}
        with self._lock:
            row = self._conn.execute("SELECT v FROM meta_kv WHERE k='migrated_v5'").fetchone()
            if row:
                return imported

        if history_json_path and os.path.exists(history_json_path):
            try:
                with open(history_json_path, "r", encoding="utf-8") as f:
                    items = json.load(f)
                if isinstance(items, list):
                    for it in items:
                        if isinstance(it, dict) and it.get("chat_id") and it.get("url"):
                            try:
                                raw_ts = int(it.get("ts"))
                            except (TypeError, ValueError):
                                raw_ts = int(time.time())
                            self.add_history(
                                int(it["chat_id"]),
                                str(it.get("mode") or "best"),
                                str(it["url"]),
                                title=str(it.get("title") or ""),
                                size_mb=float(it.get("size_mb") or 0.0),
                                ts=raw_ts,
                            )
                            imported["history"] += 1
            except Exception:
                pass

        if schedule_json_path and os.path.exists(schedule_json_path):
            try:
                with open(schedule_json_path, "r", encoding="utf-8") as f:
                    items = json.load(f)
                if isinstance(items, list):
                    for it in items:
                        if isinstance(it, dict) and it.get("chat_id") and it.get("url"):
                            run_ts = float(it.get("run_ts") or time.time())
                            run_str = str(it.get("run_str") or datetime.fromtimestamp(run_ts).strftime("%H:%M %d/%m"))
                            self.add_schedule(
                                int(it["chat_id"]),
                                run_ts,
                                run_str,
                                str(it["url"]),
                                mode=str(it.get("mode") or "best"),
                                sid=str(it.get("id") or ""),
                            )
                            imported["schedules"] += 1
            except Exception:
                pass

        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO meta_kv(k, v) VALUES('migrated_v5', ?)",
                (str(int(time.time())),),
            )
            self._conn.commit()
        return imported

    # -------------------- 1. HISTORY --------------------

    def add_history(self, chat_id: int, mode: str, url: str, title: str = "",
                    size_mb: float = 0.0, ts: Optional[int] = None) -> int:
        ts_val = int(ts if ts is not None else time.time())
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO history(ts, chat_id, mode, url, title, size_mb) VALUES(?, ?, ?, ?, ?, ?)",
                (ts_val, int(chat_id), str(mode), str(url), str(title or "")[:160], round(float(size_mb), 2)),
            )
            # Giữ tối đa 200 dòng lịch sử gần nhất mỗi chat
            self._conn.execute(
                """
                DELETE FROM history WHERE chat_id=? AND id NOT IN (
                    SELECT id FROM history WHERE chat_id=? ORDER BY ts DESC, id DESC LIMIT 200
                )
                """,
                (int(chat_id), int(chat_id)),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def recent_history(self, chat_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, chat_id, mode, url, title, size_mb FROM history WHERE chat_id=? ORDER BY ts DESC, id DESC LIMIT ?",
                (int(chat_id), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    # -------------------- 2. SCHEDULES --------------------

    def add_schedule(self, chat_id: int, run_ts: float, run_str: str, url: str,
                     mode: str = "best", sid: str = "") -> str:
        with self._lock:
            if not sid:
                row = self._conn.execute("SELECT COUNT(*) FROM schedules").fetchone()
                base_n = int(row[0]) + 1 if row else 1
                sid = f"s{int(time.time()) % 10000}_{base_n}"
                while self._conn.execute("SELECT 1 FROM schedules WHERE id=?", (sid,)).fetchone():
                    base_n += 1
                    sid = f"s{int(time.time()) % 10000}_{base_n}"
            self._conn.execute(
                "INSERT OR REPLACE INTO schedules(id, chat_id, run_ts, run_str, url, mode) VALUES(?, ?, ?, ?, ?, ?)",
                (sid, int(chat_id), float(run_ts), str(run_str), str(url), str(mode)),
            )
            self._conn.commit()
            return sid

    def remove_schedule(self, sid: str, chat_id: Optional[int] = None) -> bool:
        with self._lock:
            if chat_id is None:
                cur = self._conn.execute("DELETE FROM schedules WHERE id=?", (str(sid),))
            else:
                cur = self._conn.execute(
                    "DELETE FROM schedules WHERE id=? AND chat_id=?",
                    (str(sid), int(chat_id)),
                )
            self._conn.commit()
            return cur.rowcount > 0

    def list_schedules(self, chat_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, chat_id, run_ts, run_str, url, mode FROM schedules WHERE chat_id=? ORDER BY run_ts ASC",
                (int(chat_id),),
            ).fetchall()
        return [dict(r) for r in rows]

    def pop_due_schedules(self, now_ts: float) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, chat_id, run_ts, run_str, url, mode FROM schedules WHERE run_ts <= ? ORDER BY run_ts ASC",
                (float(now_ts),),
            ).fetchall()
            if not rows:
                return []
            ids = [(r["id"],) for r in rows]
            self._conn.executemany("DELETE FROM schedules WHERE id=?", ids)
            self._conn.commit()
        return [dict(r) for r in rows]

    def count_schedules(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM schedules").fetchone()
            return int(row[0]) if row else 0

    # -------------------- 3. EXPENSES --------------------

    def add_expense(self, chat_id: int, amount: int, kind: str = "chi",
                    category: str = "📦 Khác", note: str = "", ts: Optional[int] = None) -> int:
        norm_kind = "thu" if str(kind).lower() == "thu" else "chi"
        ts_val = int(ts if ts is not None else time.time())
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO expenses(ts, chat_id, amount, kind, category, note) VALUES(?, ?, ?, ?, ?, ?)",
                (ts_val, int(chat_id), abs(int(amount)), norm_kind, str(category)[:40], str(note)[:120]),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def delete_expense(self, eid: int, chat_id: Optional[int] = None) -> bool:
        with self._lock:
            if chat_id is None:
                cur = self._conn.execute("DELETE FROM expenses WHERE id=?", (int(eid),))
            else:
                cur = self._conn.execute(
                    "DELETE FROM expenses WHERE id=? AND chat_id=?",
                    (int(eid), int(chat_id)),
                )
            self._conn.commit()
            return cur.rowcount > 0

    def recent_expenses(self, chat_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, chat_id, amount, kind, category, note FROM expenses WHERE chat_id=? ORDER BY ts DESC, id DESC LIMIT ?",
                (int(chat_id), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def expense_summary(self, chat_id: int, days: int = 30) -> Dict[str, Any]:
        since = int(time.time()) - int(days) * 86400
        with self._lock:
            rows = self._conn.execute(
                "SELECT amount, kind, category FROM expenses WHERE chat_id=? AND ts >= ?",
                (int(chat_id), since),
            ).fetchall()
        total_chi = 0
        total_thu = 0
        by_cat: Dict[str, int] = {}
        for r in rows:
            amt = int(r["amount"])
            if r["kind"] == "thu":
                total_thu += amt
            else:
                total_chi += amt
                cat = str(r["category"])
                by_cat[cat] = by_cat.get(cat, 0) + amt
        top_cats = sorted(by_cat.items(), key=lambda x: x[1], reverse=True)
        return {
            "days": int(days),
            "count": len(rows),
            "total_chi": total_chi,
            "total_thu": total_thu,
            "balance": total_thu - total_chi,
            "categories": top_cats,
        }

    # -------------------- 4. NOTES --------------------

    def add_note(self, chat_id: int, content: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO notes(ts, chat_id, content) VALUES(?, ?, ?)",
                (int(time.time()), int(chat_id), str(content)[:2000]),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_notes(self, chat_id: int, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, chat_id, content FROM notes WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                (int(chat_id), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_note(self, nid: int, chat_id: Optional[int] = None) -> bool:
        with self._lock:
            if chat_id is None:
                cur = self._conn.execute("DELETE FROM notes WHERE id=?", (int(nid),))
            else:
                cur = self._conn.execute(
                    "DELETE FROM notes WHERE id=? AND chat_id=?",
                    (int(nid), int(chat_id)),
                )
            self._conn.commit()
            return cur.rowcount > 0

    # -------------------- 5. REMINDERS --------------------

    def add_reminder(self, chat_id: int, run_ts: float, run_str: str, content: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO reminders(chat_id, run_ts, run_str, content, done) VALUES(?, ?, ?, ?, 0)",
                (int(chat_id), float(run_ts), str(run_str), str(content)[:500]),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_pending_reminders(self, chat_id: int, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, chat_id, run_ts, run_str, content, done FROM reminders WHERE chat_id=? AND done=0 ORDER BY run_ts ASC LIMIT ?",
                (int(chat_id), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def today_reminders(self, chat_id: int) -> List[Dict[str, Any]]:
        now = datetime.now()
        start_day = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        end_day = now.replace(hour=23, minute=59, second=59, microsecond=999999).timestamp()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, chat_id, run_ts, run_str, content, done FROM reminders
                WHERE chat_id=? AND done=0 AND run_ts BETWEEN ? AND ?
                ORDER BY run_ts ASC
                """,
                (int(chat_id), start_day, end_day),
            ).fetchall()
        return [dict(r) for r in rows]

    def pop_due_reminders(self, now_ts: float) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, chat_id, run_ts, run_str, content, done FROM reminders WHERE done=0 AND run_ts <= ? ORDER BY run_ts ASC",
                (float(now_ts),),
            ).fetchall()
            if not rows:
                return []
            ids = [(int(r["id"]),) for r in rows]
            self._conn.executemany("UPDATE reminders SET done=1 WHERE id=?", ids)
            self._conn.commit()
        return [dict(r) for r in rows]

    def snooze_reminder(self, rid: int, minutes: int = 15, chat_id: Optional[int] = None) -> bool:
        new_ts = time.time() + max(1, int(minutes)) * 60
        new_str = datetime.fromtimestamp(new_ts).strftime("%H:%M %d/%m")
        with self._lock:
            if chat_id is None:
                cur = self._conn.execute(
                    "UPDATE reminders SET done=0, run_ts=?, run_str=? WHERE id=?",
                    (new_ts, new_str, int(rid)),
                )
            else:
                cur = self._conn.execute(
                    "UPDATE reminders SET done=0, run_ts=?, run_str=? WHERE id=? AND chat_id=?",
                    (new_ts, new_str, int(rid), int(chat_id)),
                )
            self._conn.commit()
            return cur.rowcount > 0

    def mark_reminder_done(self, rid: int, chat_id: Optional[int] = None) -> bool:
        with self._lock:
            if chat_id is None:
                cur = self._conn.execute("UPDATE reminders SET done=1 WHERE id=?", (int(rid),))
            else:
                cur = self._conn.execute(
                    "UPDATE reminders SET done=1 WHERE id=? AND chat_id=?",
                    (int(rid), int(chat_id)),
                )
            self._conn.commit()
            return cur.rowcount > 0

    # -------------------- 6. WEB WATCHES --------------------

    def add_watch(self, chat_id: int, name: str, url: str, last_hash: str = "", last_snippet: str = "") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO web_watches(chat_id, name, url, last_hash, last_snippet, updated_ts) VALUES(?, ?, ?, ?, ?, ?)",
                (int(chat_id), str(name)[:60], str(url), str(last_hash), str(last_snippet)[:300], int(time.time())),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def remove_watch(self, wid: int, chat_id: Optional[int] = None) -> bool:
        with self._lock:
            if chat_id is None:
                cur = self._conn.execute("DELETE FROM web_watches WHERE id=?", (int(wid),))
            else:
                cur = self._conn.execute(
                    "DELETE FROM web_watches WHERE id=? AND chat_id=?",
                    (int(wid), int(chat_id)),
                )
            self._conn.commit()
            return cur.rowcount > 0

    def list_watches(self, chat_id: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if chat_id is None:
                rows = self._conn.execute(
                    "SELECT id, chat_id, name, url, last_hash, last_snippet, updated_ts FROM web_watches ORDER BY id ASC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, chat_id, name, url, last_hash, last_snippet, updated_ts FROM web_watches WHERE chat_id=? ORDER BY id ASC",
                    (int(chat_id),),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_watch_state(self, wid: int, last_hash: str, last_snippet: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE web_watches SET last_hash=?, last_snippet=?, updated_ts=? WHERE id=?",
                (str(last_hash), str(last_snippet)[:300], int(time.time()), int(wid)),
            )
            self._conn.commit()

    # -------------------- 7. CHANNELS / RSS --------------------

    def add_channel(self, chat_id: int, name: str, feed_url: str, last_entry_id: str = "") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO channels(chat_id, name, feed_url, last_entry_id, updated_ts) VALUES(?, ?, ?, ?, ?)",
                (int(chat_id), str(name)[:80], str(feed_url), str(last_entry_id), int(time.time())),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def remove_channel(self, cid: int, chat_id: Optional[int] = None) -> bool:
        with self._lock:
            if chat_id is None:
                cur = self._conn.execute("DELETE FROM channels WHERE id=?", (int(cid),))
            else:
                cur = self._conn.execute(
                    "DELETE FROM channels WHERE id=? AND chat_id=?",
                    (int(cid), int(chat_id)),
                )
            self._conn.commit()
            return cur.rowcount > 0

    def list_channels(self, chat_id: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if chat_id is None:
                rows = self._conn.execute(
                    "SELECT id, chat_id, name, feed_url, last_entry_id, updated_ts FROM channels ORDER BY id ASC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, chat_id, name, feed_url, last_entry_id, updated_ts FROM channels WHERE chat_id=? ORDER BY id ASC",
                    (int(chat_id),),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_channel_entry(self, cid: int, last_entry_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE channels SET last_entry_id=?, updated_ts=? WHERE id=?",
                (str(last_entry_id), int(time.time()), int(cid)),
            )
            self._conn.commit()

    # -------------------- 8. VAULT FILES --------------------

    def add_vault_file(self, chat_id: int, name: str, total_bytes: int, sha256: str,
                       chunk_ids: List[str]) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO vault_files(ts, chat_id, name, total_bytes, sha256, chunk_count, chunks_json)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(time.time()), int(chat_id), str(name)[:180], int(total_bytes),
                    str(sha256), len(chunk_ids), json.dumps(chunk_ids),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_vault_files(self, chat_id: int, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, ts, chat_id, name, total_bytes, sha256, chunk_count, chunks_json
                FROM vault_files WHERE chat_id=? ORDER BY id DESC LIMIT ?
                """,
                (int(chat_id), int(limit)),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["chunks"] = json.loads(d["chunks_json"])
            except Exception:
                d["chunks"] = []
            out.append(d)
        return out

    def get_vault_file(self, vid: int, chat_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            if chat_id is None:
                r = self._conn.execute(
                    "SELECT id, ts, chat_id, name, total_bytes, sha256, chunk_count, chunks_json FROM vault_files WHERE id=?",
                    (int(vid),),
                ).fetchone()
            else:
                r = self._conn.execute(
                    "SELECT id, ts, chat_id, name, total_bytes, sha256, chunk_count, chunks_json FROM vault_files WHERE id=? AND chat_id=?",
                    (int(vid), int(chat_id)),
                ).fetchone()
        if not r:
            return None
        d = dict(r)
        try:
            d["chunks"] = json.loads(d["chunks_json"])
        except Exception:
            d["chunks"] = []
        return d

    def delete_vault_file(self, vid: int, chat_id: Optional[int] = None) -> bool:
        with self._lock:
            if chat_id is None:
                cur = self._conn.execute("DELETE FROM vault_files WHERE id=?", (int(vid),))
            else:
                cur = self._conn.execute(
                    "DELETE FROM vault_files WHERE id=? AND chat_id=?",
                    (int(vid), int(chat_id)),
                )
            self._conn.commit()
            return cur.rowcount > 0

    # -------------------- 9. JUKEBOX --------------------

    def add_jukebox_track(self, chat_id: int, title: str, artist: str = "",
                          source_url: str = "", local_path: str = "", duration: int = 0) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO jukebox(ts, chat_id, title, artist, source_url, local_path, duration)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(time.time()), int(chat_id), str(title)[:140], str(artist)[:80],
                    str(source_url), str(local_path), int(duration or 0),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_jukebox(self, chat_id: int, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, ts, chat_id, title, artist, source_url, local_path, duration
                FROM jukebox WHERE chat_id=? ORDER BY id DESC LIMIT ?
                """,
                (int(chat_id), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_jukebox_track(self, jid: int, chat_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            if chat_id is None:
                r = self._conn.execute(
                    "SELECT id, ts, chat_id, title, artist, source_url, local_path, duration FROM jukebox WHERE id=?",
                    (int(jid),),
                ).fetchone()
            else:
                r = self._conn.execute(
                    "SELECT id, ts, chat_id, title, artist, source_url, local_path, duration FROM jukebox WHERE id=? AND chat_id=?",
                    (int(jid), int(chat_id)),
                ).fetchone()
        return dict(r) if r else None

    def delete_jukebox_track(self, jid: int, chat_id: Optional[int] = None) -> bool:
        with self._lock:
            if chat_id is None:
                cur = self._conn.execute("DELETE FROM jukebox WHERE id=?", (int(jid),))
            else:
                cur = self._conn.execute(
                    "DELETE FROM jukebox WHERE id=? AND chat_id=?",
                    (int(jid), int(chat_id)),
                )
            self._conn.commit()
            return cur.rowcount > 0

    # -------------------- 10. MACROS --------------------

    def set_macro(self, chat_id: int, name: str, command: str) -> None:
        clean_name = str(name).strip().lower()[:32]
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO macros(chat_id, name, command) VALUES(?, ?, ?)",
                (int(chat_id), clean_name, str(command)[:500]),
            )
            self._conn.commit()

    def get_macro(self, chat_id: int, name: str) -> Optional[str]:
        clean_name = str(name).strip().lower()[:32]
        with self._lock:
            r = self._conn.execute(
                "SELECT command FROM macros WHERE chat_id=? AND name=?",
                (int(chat_id), clean_name),
            ).fetchone()
        return str(r["command"]) if r else None

    def list_macros(self, chat_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name, command FROM macros WHERE chat_id=? ORDER BY name ASC",
                (int(chat_id),),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_macro(self, chat_id: int, name: str) -> bool:
        clean_name = str(name).strip().lower()[:32]
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM macros WHERE chat_id=? AND name=?",
                (int(chat_id), clean_name),
            )
            self._conn.commit()
            return cur.rowcount > 0
