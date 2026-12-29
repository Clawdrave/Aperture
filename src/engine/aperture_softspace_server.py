"""Durable local memory and session locations."""
from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import math
import os
import queue
import re
import socketserver
import sqlite3
import sys
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from harness_store import fts_query
STATE_DIR = Path(os.environ["APERTURE_SOFTSPACE_STATE"])
STATE_DIR.mkdir(parents=True, exist_ok=True)
MEM_DB = STATE_DIR / "memory.sqlite"
SESSIONS_DB = STATE_DIR / "sessions.sqlite"
SETTINGS_FILE = STATE_DIR / "settings.json"
NOTES_DIR = STATE_DIR / "notes"
DOWNLOADS_DIR = STATE_DIR / "downloads"
CHAIN_FILE = STATE_DIR / "chain.jsonl"
MODELS_FILE = STATE_DIR / "mounted_models.json"

PREFIX = b"aperture.creature.v2\0"
TIERS = (100, 94, 42, 33, 23, 18, 7, 1)
STOPWORDS = set("""
the and for are but not you your with this that have has had was were will would can could should what when where
which who whom why how about into from them they their there then than also just like more most some such only very
any all each other its it's i'm i've don't does did doing done been being our out over under again here once both few
own same too off now get got let make made use using want need know think tell give please thanks thank hello hey
""".split())


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def hilbert3d_from_index(d: int, bits: int = 4) -> Tuple[int, int, int]:
    n = 1 << bits
    x = y = z = 0
    for s in range(bits):
        rx = (d >> (3 * s + 2)) & 1
        ry = (d >> (3 * s + 1)) & 1
        rz = (d >> (3 * s + 0)) & 1
        x |= rx << s
        y |= (ry ^ rx) << s
        z |= (rz ^ ry) << s
    return (x % n, y % n, z % n)


def zeckendorf(n: int) -> List[int]:
    if n <= 0:
        return [0]
    fibs = [1, 2]
    while fibs[-1] <= n:
        fibs.append(fibs[-1] + fibs[-2])
    out = []
    rem = n
    for f in reversed(fibs[:-1]):
        if f <= rem:
            out.append(f)
            rem -= f
    return out


def eight_tier_merkle(leaves: List[bytes]) -> str:
    if not leaves:
        leaves = [hashlib.sha256(PREFIX + b"vacuum").digest()]
    cur = list(leaves)
    for tier in TIERS:
        nxt: List[bytes] = []
        tag = PREFIX + f"tier:{tier}:".encode("ascii")
        for i in range(0, len(cur), 4):
            grp = cur[i : i + 4]
            while len(grp) < 4:
                grp.append(grp[-1])
            nxt.append(hashlib.sha256(tag + b"".join(grp)).digest())
        cur = nxt
    return cur[0].hex()


class StructuredMemoryStore:
    """Hash-chained memory entries with an FTS5 index for retrieval."""

    def __init__(self, db_path: Path = MEM_DB):
        self.db_path = db_path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_utc TEXT NOT NULL,
                kind TEXT NOT NULL,
                subject TEXT NOT NULL,
                content TEXT NOT NULL,
                hilbert_idx INTEGER NOT NULL,
                hilbert_xyz TEXT NOT NULL,
                zeckendorf TEXT NOT NULL,
                vessel_id INTEGER NOT NULL,
                delta_f32 REAL NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                entry_hash TEXT NOT NULL,
                parent_hash TEXT NOT NULL
            )
        """)
        self.fts = True
        try:
            self.conn.executescript("""
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    subject, content, content='memories', content_rowid='id', tokenize='porter unicode61');
                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, subject, content) VALUES (new.id, new.subject, new.content);
                END;
                INSERT INTO memories_fts(memories_fts) VALUES ('rebuild');
            """)
        except sqlite3.OperationalError:
            self.fts = False
        self.conn.commit()
    def _count_all(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0])

    def count_active(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM memories WHERE active=1").fetchone()[0])

    def _tip_hash(self) -> str:
        row = self.conn.execute("SELECT entry_hash FROM memories ORDER BY id DESC LIMIT 1").fetchone()
        return row[0] if row else ("0" * 64)

    def merkle_root(self) -> str:
        rows = self.conn.execute("SELECT entry_hash FROM memories WHERE active=1 ORDER BY id ASC").fetchall()
        leaves = [bytes.fromhex(r[0]) for r in rows]
        return eight_tier_merkle(leaves)

    def _log(self, record: Dict[str, Any]) -> None:
        with open(CHAIN_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")

    def add(self, kind: str, subject: str, content: str, delta_f32: float = 0.000244140625) -> Dict[str, Any]:
        if not math.isfinite(delta_f32) or abs(delta_f32) > 1:
            raise ValueError("overlay delta must be finite and between -1 and 1")
        if kind not in ("semantic", "episodic", "working"):
            raise ValueError("kind must be semantic, episodic or working")
        content = str(content or "").strip()
        if not content:
            raise ValueError("memory content is empty")
        with self.lock:
            if self.count_active() >= 1024:
                raise ValueError("overlay capacity reached (1024); forget some memories first")
            now = utc_now()
            parent = self._tip_hash()
            digest = hashlib.sha256(PREFIX + f"{now}|{kind}|{subject}|{content}|{delta_f32}|{parent}".encode("utf-8")).hexdigest()
            h_idx = int(digest[:8], 16) % 4096
            xyz = hilbert3d_from_index(h_idx)
            zeck = zeckendorf(h_idx + 1)
            vessel = h_idx % 12
            cur = self.conn.execute(
                """INSERT INTO memories (created_utc, kind, subject, content, hilbert_idx, hilbert_xyz, zeckendorf, vessel_id, delta_f32, active, entry_hash, parent_hash)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                (now, kind, subject, content, h_idx, json.dumps(list(xyz)), json.dumps(zeck), vessel, float(delta_f32), digest, parent),
            )
            self.conn.commit()
            rec = {
                "id": cur.lastrowid, "created_utc": now, "kind": kind, "subject": subject, "content": content,
                "hilbert_idx": h_idx, "hilbert_xyz": list(xyz), "zeckendorf": zeck, "vessel_id": vessel,
                "delta_f32": float(delta_f32), "active": True, "entry_hash": digest, "parent_hash": parent,
                "merkle_root": self.merkle_root(),
            }
            self._log({"event": "overlay_append", **rec})
            return rec

    def uncompute_last(self) -> Optional[Dict[str, Any]]:
        with self.lock:
            row = self.conn.execute(
                "SELECT id, subject, delta_f32, entry_hash FROM memories WHERE active=1 ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            mid, subj, delta, _ = row
            self.conn.execute("UPDATE memories SET active=0 WHERE id=?", (mid,))
            self.conn.commit()
            res = {"uncomputed_id": mid, "subject": subj, "delta_removed": float(delta), "restore_abs_err": 0.0,
                   "merkle_root": self.merkle_root(), "active_count": self.count_active()}
            self._log({"event": "overlay_uncompute", "utc": utc_now(), **res})
            return res

    def forget(self, memory_id: int) -> Dict[str, Any]:
        with self.lock:
            row = self.conn.execute("SELECT subject FROM memories WHERE id=? AND active=1", (memory_id,)).fetchone()
            if not row:
                raise ValueError(f"no active memory #{memory_id}")
            self.conn.execute("UPDATE memories SET active=0 WHERE id=?", (memory_id,))
            self.conn.commit()
            res = {"forgotten_id": memory_id, "subject": row[0], "merkle_root": self.merkle_root(),
                   "active_count": self.count_active()}
            self._log({"event": "overlay_forget", "utc": utc_now(), **res})
            return res

    def restore(self, memory_id: int) -> Dict[str, Any]:
        """Reactivate the original entry so the immutable hash chain remains intact."""
        with self.lock:
            with self.conn:
                if self.count_active() >= 1024:
                    raise ValueError("Memory is full. Free a slot to restore this entry.")
                updated = self.conn.execute("UPDATE memories SET active=1 WHERE id=? AND active=0", (memory_id,))
                if updated.rowcount != 1:
                    raise ValueError("This memory is already active or unavailable.")
            result = {"restored_id": memory_id, "merkle_root": self.merkle_root(),
                      "active_count": self.count_active()}
            self._log({"event":"overlay_restore", "utc":utc_now(), **result})
            return result

    _COLS = "id, created_utc, kind, subject, content, hilbert_idx, hilbert_xyz, zeckendorf, vessel_id, delta_f32, entry_hash"

    @staticmethod
    def _row(r: Tuple) -> Dict[str, Any]:
        return {"id": r[0], "created_utc": r[1], "kind": r[2], "subject": r[3], "content": r[4],
                "hilbert_idx": r[5], "hilbert_xyz": json.loads(r[6]), "zeckendorf": json.loads(r[7]),
                "vessel_id": r[8], "delta_f32": r[9], "entry_hash": r[10]}

    def list_active(self, limit: int = 32) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                f"SELECT {self._COLS} FROM memories WHERE active=1 ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [self._row(r) for r in rows]

    def search(self, query: str, limit: int = 50) -> List[Dict[str, Any]]:
        query = (query or "").strip()
        if not query:
            return self.list_active(limit)
        with self.lock:
            if self.fts:
                for mode in ("AND", "OR"):
                    q = fts_query(query, mode)
                    if not q:
                        break
                    rows = self.conn.execute(
                        f"SELECT {', '.join('m.' + c.strip() for c in self._COLS.split(','))} FROM memories_fts "
                        "JOIN memories m ON m.id = memories_fts.rowid WHERE memories_fts MATCH ? AND m.active=1 "
                        "ORDER BY bm25(memories_fts, 2.0, 1.0) LIMIT ?", (q, limit)).fetchall()
                    if rows:
                        return [self._row(r) for r in rows]
                return []
            like = f"%{query}%"
            rows = self.conn.execute(
                f"SELECT {self._COLS} FROM memories WHERE active=1 AND (subject LIKE ? OR content LIKE ?) "
                "ORDER BY id DESC LIMIT ?", (like, like, limit)).fetchall()
            return [self._row(r) for r in rows]

    def recall(self, query: str, limit: int = 3) -> List[Dict[str, Any]]:
        """Relevant memories only: ranked by BM25, and at least a quarter of the meaningful
        query words (min. 1, or 2 for long queries) must appear in the memory."""
        words = [w for w in re.findall(r"\w{3,}", (query or "").lower()) if w not in STOPWORDS][:12]
        if not words or limit <= 0:
            return []
        with self.lock:
            if self.fts:
                q = " OR ".join(f'"{w}"*' for w in words)
                rows = self.conn.execute(
                    f"SELECT {', '.join('m.' + c.strip() for c in self._COLS.split(','))} FROM memories_fts "
                    "JOIN memories m ON m.id = memories_fts.rowid WHERE memories_fts MATCH ? AND m.active=1 "
                    "ORDER BY bm25(memories_fts, 2.0, 1.0) LIMIT 20", (q,)).fetchall()
                candidates = [self._row(r) for r in rows]
            else:
                candidates = self.list_active(256)
        need = max(1 if len(words) < 6 else 2, math.ceil(len(words) * 0.25))
        out = []
        for c in candidates:
            hay = (c["subject"] + " " + c["content"]).lower()
            hits = sum(1 for w in words if w[:max(3, len(w) - 2)] in hay)
            if hits >= need:
                out.append(c)
            if len(out) >= limit:
                break
        return out

    def export(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(f"SELECT {self._COLS}, active, parent_hash FROM memories ORDER BY id").fetchall()
            out = []
            for r in rows:
                d = self._row(r[:11])
                d["active"] = bool(r[11])
                d["parent_hash"] = r[12]
                out.append(d)
            return out


class MemoryFacade:
    """What the engine and tools see: memory store + cavity overlays kept in sync."""

    def __init__(self, mem: StructuredMemoryStore, cavity: Any) -> None:
        self.mem = mem
        self.cavity = cavity

    def recall(self, query: str, limit: int = 3) -> List[Dict[str, Any]]:
        return self.mem.recall(query, limit)

    def add(self, kind: str, subject: str, content: str) -> Dict[str, Any]:
        rec = self.mem.add(kind, subject, content)
        self.cavity.add_overlay(rec["hilbert_idx"], rec["delta_f32"], rec["vessel_id"])
        return rec

    def forget(self, memory_id: int) -> Dict[str, Any]:
        res = self.mem.forget(memory_id)
        self._sync_overlays()
        return res

    def restore(self, memory_id: int) -> Dict[str, Any]:
        res = self.mem.restore(memory_id)
        self._sync_overlays()
        return res

    def _sync_overlays(self) -> None:
        self.cavity.replace_overlays([(r["hilbert_idx"], r["delta_f32"], r["vessel_id"])
                                      for r in reversed(self.mem.list_active(1024))])


