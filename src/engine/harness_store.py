"""Persistent conversations, settings, and bounded notes for the Aperture harness.

Design notes (ideas adapted from pi and hermes-agent, both MIT; no code copied):
- Conversations live in SQLite with an FTS5 index so past sessions are searchable.
- Each session freezes a snapshot of the notes when it starts, so the system prompt
  stays byte-identical turn after turn and llama.cpp can reuse its prompt cache.
- Notes (MEMORY.md / USER.md) are small, bounded, human-editable files.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import uuid
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


_INVISIBLE = re.compile("[​-‏‪-‮⁠-⁤﻿]")


def clean_text(text: str) -> str:
    return _INVISIBLE.sub("", str(text or "")).replace("\r\n", "\n").strip()


def fts_query(text: str, mode: str = "AND") -> str:
    """Turn free text into a safe FTS5 query: each word quoted, prefix-matched."""
    words = re.findall(r"\w{2,}", text.lower())[:16]
    return f" {mode} ".join(f'"{w}"*' for w in words)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
DEFAULT_SETTINGS: Dict[str, Any] = {
    "max_tokens": 8192,          # upper bound per reply; the real limit is what fits the context
    "temperature": 0.6,
    "auto_summarize": True,      # summarize older turns with the local model when the context fills
    "keep_recent_ratio": 0.5,    # share of the free context kept verbatim after a summary
    "recall_k": 3,               # memories injected per turn (0 disables)
    "context_override": 0,       # context size for opened models and a lower limit for presets, 0 = automatic
    "tools_mode": "off",         # off | supervised | auto-edits
    "tool_groups": ["files", "git", "memory"],
    "workspace": "",             # folder the file/git/shell tools may use
    "parallel_reads": False, "compact_duplicates": False,
    "record_tokens": False,
    "record_routes": True,
    "forecast_prefetch": False,
    "speak_replies": False,
    "save_prompts": True,        # keep slow-to-read prompts on disk between loads
    "pause_visualization_while_generating": True,
}

_SETTING_TYPES = {
    "max_tokens": (int, 64, 32768), "temperature": (float, 0.0, 2.0), "auto_summarize": (bool,),
    "keep_recent_ratio": (float, 0.2, 0.8), "recall_k": (int, 0, 8), "context_override": (int, 0, 1048576),
    "tools_mode": (str, ("off", "supervised", "auto-edits")), "tool_groups": (list,),
    "parallel_reads": (bool,), "compact_duplicates": (bool,),
    "record_tokens": (bool,),
    "forecast_prefetch": (bool,),
    "record_routes": (bool,), "workspace": (str,), "speak_replies": (bool,), "save_prompts": (bool,), "pause_visualization_while_generating": (bool,),
}


class Settings:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.data = dict(DEFAULT_SETTINGS)
        if path.exists():
            try:
                saved = self._validate(json.loads(path.read_text(encoding="utf-8")), strict=False)
                if saved.get("max_tokens") == 1024:  # the old default, saved by earlier versions: not a choice
                    saved.pop("max_tokens")
                self.data.update(saved)
            except Exception:
                pass

    @staticmethod
    def _validate(values: Dict[str, Any], strict: bool = True) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for key, value in (values or {}).items():
            spec = _SETTING_TYPES.get(key)
            if spec is None:
                if strict:
                    raise ValueError(f"unknown setting: {key}")
                continue
            kind = spec[0]
            try:
                if kind is bool:
                    if not isinstance(value, bool):
                        raise ValueError
                    out[key] = value
                elif kind in (int, float):
                    num = kind(value)
                    if not (spec[1] <= num <= spec[2]):
                        raise ValueError
                    out[key] = num
                elif kind is str:
                    text = str(value).strip()
                    if len(spec) > 1 and text not in spec[1]:
                        raise ValueError
                    out[key] = text
                elif kind is list:
                    allowed = {"files", "git", "shell", "memory"}
                    items = [str(v) for v in value]
                    if not set(items) <= allowed:
                        raise ValueError
                    out[key] = items
            except (TypeError, ValueError):
                if strict:
                    raise ValueError(f"invalid value for {key}: {value!r}")
        return out

    def get(self) -> Dict[str, Any]:
        with self.lock:
            return dict(self.data)

    def update(self, values: Dict[str, Any]) -> Dict[str, Any]:
        clean = self._validate(values)
        if "workspace" in clean and clean["workspace"]:
            ws = Path(os.path.expanduser(clean["workspace"]))
            if not ws.is_dir():
                raise ValueError(f"workspace folder does not exist: {ws}")
            clean["workspace"] = str(ws.resolve())
        with self.lock:
            self.data.update(clean)
            # Save only what differs from the defaults, so better defaults reach existing installs.
            changed = {k: v for k, v in self.data.items() if DEFAULT_SETTINGS.get(k) != v}
            _atomic_write(self.path, json.dumps(changed, indent=2) + "\n")
            return dict(self.data)


# ---------------------------------------------------------------------------
# Notes: MEMORY.md (facts, preferences, lessons) and USER.md (who the user is)
# ---------------------------------------------------------------------------
NOTE_DELIM = "\n§\n"
NOTE_FILES = {"memory": "MEMORY.md", "user": "USER.md"}
NOTE_LIMITS = {"memory": 900, "user": 500}  # characters; small on purpose for 2-8K contexts


class Notes:
    def __init__(self, directory: Path, limits: Optional[Dict[str, int]] = None) -> None:
        self.dir = directory
        self.limits = dict(NOTE_LIMITS, **(limits or {}))
        self.lock = threading.Lock()
        directory.mkdir(parents=True, exist_ok=True)

    def _path(self, target: str) -> Path:
        if target not in NOTE_FILES:
            raise ValueError("target must be 'memory' or 'user'")
        return self.dir / NOTE_FILES[target]

    def entries(self, target: str) -> List[str]:
        p = self._path(target)
        if not p.exists():
            return []
        seen, out = set(), []
        for part in p.read_text(encoding="utf-8").split(NOTE_DELIM):
            part = clean_text(part)
            if part and part not in seen:
                seen.add(part)
                out.append(part)
        return out

    def _save(self, target: str, items: List[str]) -> None:
        _atomic_write(self._path(target), NOTE_DELIM.join(items) + ("\n" if items else ""))

    def usage(self, target: str) -> Dict[str, int]:
        return {"chars": len(NOTE_DELIM.join(self.entries(target))), "limit": self.limits[target]}

    def _check(self, target: str, items: List[str]) -> None:
        size = len(NOTE_DELIM.join(items))
        if size > self.limits[target]:
            raise ValueError(f"{NOTE_FILES[target]} would hold {size} characters; the limit is "
                             f"{self.limits[target]}. Shorten or remove an entry first.")

    def add(self, target: str, text: str) -> Dict[str, Any]:
        text = clean_text(text)
        if not text:
            raise ValueError("empty note")
        with self.lock:
            items = self.entries(target)
            if text in items:
                return {"ok": True, "note": "Entry already exists (no duplicate added).", **self.usage(target)}
            self._check(target, items + [text])
            self._save(target, items + [text])
            return {"ok": True, **self.usage(target)}

    def remove(self, target: str, match: str) -> Dict[str, Any]:
        match = clean_text(match)
        with self.lock:
            items = self.entries(target)
            hits = [i for i, e in enumerate(items) if e == match] or [i for i, e in enumerate(items) if match and match in e]
            if len(hits) != 1:
                raise ValueError(f"'{match[:60]}' matches {len(hits)} entries; quote more of the entry")
            items.pop(hits[0])
            self._save(target, items)
            return {"ok": True, **self.usage(target)}

    def replace_all(self, target: str, text: str) -> Dict[str, Any]:
        """Used by the notes editor: one entry per paragraph block separated by '§' lines or blank lines."""
        raw = clean_text(text)
        parts = re.split(r"\n\s*§\s*\n|\n\s*\n", raw) if raw else []
        items = []
        for p in parts:
            p = clean_text(p)
            if p and p not in items:
                items.append(p)
        with self.lock:
            self._check(target, items)
            self._save(target, items)
        return {"ok": True, **self.usage(target)}

    def snapshot(self) -> str:
        """Text block frozen into a session's system prompt when the session starts."""
        blocks = []
        for target, label in (("user", "About the user"), ("memory", "Notes you saved earlier")):
            items = self.entries(target)
            if items:
                blocks.append(f"{label}:\n" + "\n".join(f"- {e}" for e in items))
        return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------
class WorkspaceNotes(Notes):
    """Global notes plus one pinned project brief, frozen at chat creation."""
    def __init__(self, directory, settings):
        super().__init__(directory)
        self.settings = settings

    def project_key(self):
        import hashlib
        path = self.settings.get().get("workspace")
        if not path:
            return ""
        return hashlib.sha256(os.path.normcase(str(Path(path).resolve())).encode()).hexdigest()

    def brief(self, value=None, key=None):
        current = self.project_key()
        if value is not None and (not current or key != current):
            raise ValueError("Workspace changed. Reopen Memory before saving.")
        if not current:
            return ""
        path = self.dir / "projects" / (current + ".md")
        with self.lock:
            if value is not None:
                if len(value)>1600:
                    raise ValueError("Project brief exceeds 1,600 characters")
                path.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write(path, clean_text(value))
            return path.read_text(encoding="utf-8") if path.is_file() else ""

    def snapshot(self):
        value = self.brief()
        base = super().snapshot()
        return (base + "\n\nProject brief at chat creation\n" + value).strip() if value else base


class SessionStore:
    def __init__(self, db_path: Path) -> None:
        self.lock = threading.RLock()
        self._prompt_view = None
        self._local_stamp = -1
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                title_locked INTEGER NOT NULL DEFAULT 0,
                created_utc TEXT NOT NULL,
                updated_utc TEXT NOT NULL,
                notes_snapshot TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                summary_upto INTEGER NOT NULL DEFAULT 0,
                archived INTEGER NOT NULL DEFAULT 0,
                last_prompt_tokens INTEGER NOT NULL DEFAULT 0,
                meta TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                seq INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                display TEXT,
                reasoning TEXT NOT NULL DEFAULT '',
                tool_calls TEXT,
                tool_call_id TEXT,
                name TEXT,
                tokens INTEGER NOT NULL DEFAULT 0,
                created_utc TEXT NOT NULL,
                meta TEXT NOT NULL DEFAULT '{}',
                UNIQUE(session_id, seq)
            );
            CREATE TABLE IF NOT EXISTS token_traces (
                message_id INTEGER PRIMARY KEY,
                data BLOB NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS remove_message_trace AFTER DELETE ON messages
            BEGIN
                DELETE FROM token_traces WHERE message_id=OLD.id;
            END;
            CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, seq);
        """)
        self.fts = True
        try:
            self.conn.executescript("""
                CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                    text, content='', tokenize='porter unicode61');
            """)
        except sqlite3.OperationalError:
            self.fts = False
        self.conn.commit()

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _session_dict(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["meta"] = json.loads(d.get("meta") or "{}")
        d["archived"] = bool(d["archived"])
        d["title_locked"] = bool(d["title_locked"])
        return d

    @staticmethod
    def _message_dict(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["tool_calls"] = json.loads(d["tool_calls"]) if d.get("tool_calls") else None
        d["meta"] = json.loads(d.get("meta") or "{}")
        return d

    def _index(self, message_id: int, text: str) -> None:
        if self.fts and text:
            self.conn.execute("INSERT INTO messages_fts(rowid, text) VALUES (?, ?)", (message_id, text))

    def _unindex(self, message_id: int, text: str) -> None:
        if self.fts and text:
            self.conn.execute("INSERT INTO messages_fts(messages_fts, rowid, text) VALUES ('delete', ?, ?)",
                              (message_id, text))

    @staticmethod
    def _search_text(role: str, content: str, display: Optional[str]) -> str:
        if role not in ("user", "assistant"):
            return ""
        return display if display is not None else content

    # -- sessions ----------------------------------------------------------
    def create(self, notes_snapshot: str = "", title: str = "New chat") -> Dict[str, Any]:
        sid = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.lock:
            self.conn.execute(
                "INSERT INTO sessions (id, title, created_utc, updated_utc, notes_snapshot) VALUES (?, ?, ?, ?, ?)",
                (sid, title, now, now, notes_snapshot))
            self._commit()
        return self.get(sid, with_messages=False)

    def get(self, sid: str, with_messages: bool = True) -> Dict[str, Any]:
        with self.lock:
            row = self.conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
            if not row:
                raise KeyError(f"no session {sid}")
            out = self._session_dict(row)
            if with_messages:
                out["messages"] = self.messages(sid)
            return out

    def list(self, include_archived: bool = False, limit: int = 200) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id=s.id AND m.role IN ('user','assistant')) AS message_count "
                "FROM sessions s WHERE (? OR archived=0) ORDER BY updated_utc DESC LIMIT ?",
                (1 if include_archived else 0, limit)).fetchall()
            return [self._session_dict(r) for r in rows]

    def rename(self, sid: str, title: str) -> Dict[str, Any]:
        title = clean_text(title)[:120] or "Untitled chat"
        with self.lock:
            self.conn.execute("UPDATE sessions SET title=?, title_locked=1 WHERE id=?", (title, sid))
            self._commit()
        return self.get(sid, with_messages=False)

    def set_archived(self, sid: str, archived: bool) -> None:
        with self.lock:
            self.conn.execute("UPDATE sessions SET archived=? WHERE id=?", (1 if archived else 0, sid))
            self._commit()

    def delete(self, sid: str) -> None:
        with self.lock:
            self._prompt_view = None
            for m in self.messages(sid):
                self._unindex(m["id"], self._search_text(m["role"], m["content"], m["display"]))
            self.conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))
            self.conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
            self._commit()

    def touch(self, sid: str, **fields: Any) -> None:
        allowed = {"summary", "summary_upto", "last_prompt_tokens", "title"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        sets["updated_utc"] = utc_now()
        with self.lock:
            known = self._local_stamp == self.conn.total_changes and not self.conn.in_transaction
            self.conn.execute(f"UPDATE sessions SET {', '.join(k + '=?' for k in sets)} WHERE id=?",
                              (*sets.values(), sid))
            self._commit()
            if known and not self.conn.in_transaction:
                self._local_stamp = self.conn.total_changes

    def auto_title(self, sid: str, first_user_text: str) -> None:
        title = re.sub(r"\s+", " ", first_user_text).strip()
        if len(title) > 60:
            title = title[:57].rsplit(" ", 1)[0] + "…"
        with self.lock:
            self.conn.execute("UPDATE sessions SET title=? WHERE id=? AND title_locked=0 AND title='New chat'",
                              (title or "New chat", sid))
            self._commit()

    # -- messages ----------------------------------------------------------
    def add_message(self, sid: str, role: str, content: str = "", display: Optional[str] = None,
                    reasoning: str = "", tool_calls: Optional[List[Dict[str, Any]]] = None,
                    tool_call_id: Optional[str] = None, name: Optional[str] = None,
                    tokens: int = 0, meta: Optional[Dict[str, Any]] = None,
                    trace: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        # Keep large traces out of the history rows read for every turn.
        packed = zlib.compress(json.dumps(trace, separators=(",", ":")).encode(), 1) if trace else None
        with self.lock:
            known = self._local_stamp == self.conn.total_changes and not self.conn.in_transaction
            seq = (self.conn.execute("SELECT COALESCE(MAX(seq), 0) FROM messages WHERE session_id=?",
                                     (sid,)).fetchone()[0]) + 1
            cur = self.conn.execute(
                "INSERT INTO messages (session_id, seq, role, content, display, reasoning, tool_calls, tool_call_id, "
                "name, tokens, created_utc, meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, seq, role, content, display, reasoning, json.dumps(tool_calls) if tool_calls else None,
                 tool_call_id, name, int(tokens), utc_now(), json.dumps(meta or {})))
            if packed:
                self.conn.execute("INSERT INTO token_traces VALUES (?,?)", (cur.lastrowid, packed))
            self._index(cur.lastrowid, self._search_text(role, content, display))
            self.conn.execute("UPDATE sessions SET updated_utc=? WHERE id=?", (utc_now(), sid))
            self._commit()
            if known and not self.conn.in_transaction:
                self._local_stamp = self.conn.total_changes
            return self._message_dict(self.conn.execute("SELECT * FROM messages WHERE id=?", (cur.lastrowid,)).fetchone())

    def token_trace(self, sid: str, mid: int) -> Dict[str, Any]:
        with self.lock:
            row = self.conn.execute("SELECT t.data FROM token_traces t JOIN messages m ON m.id=t.message_id "
                                    "WHERE m.session_id=? AND m.id=?", (sid, mid)).fetchone()
        if not row:
            raise KeyError("No local token recording for this reply")
        return json.loads(zlib.decompress(row[0]))

    def has_user(self, sid: str) -> bool:
        with self.lock:
            return self.conn.execute("SELECT 1 FROM messages WHERE session_id=? AND role='user' LIMIT 1",
                                     (sid,)).fetchone() is not None

    def prompt_messages(self, sid: str, after: int = 0) -> List[Dict[str, Any]]:
        """Read only the active prompt. Do not reload past reasoning for tool rounds.

        Keep at most one session. Append-only writes can reuse its rows. A changed
        summary boundary, another SQLite writer or an untracked local mutation
        invalidates the view. Archive, export and UI reads always use messages().
        """
        from copy import deepcopy
        with self.lock:
            key = (sid, after, self.conn.execute("PRAGMA data_version").fetchone()[0])
            previous = self._prompt_view
            if (previous is not None and previous[0] == key and
                    self._local_stamp == self.conn.total_changes and not self.conn.in_transaction):
                _, rows, weight = previous
            else:
                rows, weight = [], 0
            self._prompt_view = None
            start = rows[-1]["seq"] if rows else after
            additions = self.conn.execute(
                "SELECT id,seq,role,content,display,tool_calls,tool_call_id,name,tokens,meta "
                "FROM messages WHERE session_id=? AND seq>? ORDER BY seq", (sid, start))
            for r in additions:
                weight += sum(len(value) for value in r if isinstance(value, str))
                row = self._message_dict(r)
                row["meta"] = {k: row["meta"][k] for k in ("denied", "count_identity", "steered", "source_bounds") if k in row["meta"]}
                rows.append(row)
            if not self.conn.in_transaction and len(rows) <= 1024 and weight <= 1024*1024:
                self._prompt_view = (key, rows, weight)
                self._local_stamp = self.conn.total_changes
            result = []
            for row in rows:
                item = row.copy()
                item["meta"] = row["meta"].copy()
                if row["tool_calls"] is not None:
                    item["tool_calls"] = deepcopy(row["tool_calls"])
                result.append(item)
            return result

    def messages(self, sid: str, after: int = 0) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM messages WHERE session_id=? AND seq>? ORDER BY seq", (sid, after)).fetchall()
            return [self._message_dict(r) for r in rows]

    # -- search ------------------------------------------------------------
    def search(self, query: str, limit: int = 30) -> List[Dict[str, Any]]:
        query = (query or "").strip()
        if not query:
            return []
        with self.lock:
            rows: List[sqlite3.Row] = []
            if self.fts:
                for mode in ("AND", "OR"):
                    q = fts_query(query, mode)
                    if not q:
                        break
                    rows = self.conn.execute(
                        "SELECT m.id AS message_id, m.session_id, m.seq, m.role, m.created_utc, s.title, "
                        "COALESCE(m.display, m.content) AS text, bm25(messages_fts) AS rank "
                        "FROM messages_fts JOIN messages m ON m.id = messages_fts.rowid "
                        "JOIN sessions s ON s.id = m.session_id "
                        "WHERE messages_fts MATCH ? ORDER BY rank LIMIT ?", (q, limit)).fetchall()
                    if rows:
                        break
            if not rows:  # substring fallback
                like = f"%{query}%"
                rows = self.conn.execute(
                    "SELECT m.id AS message_id, m.session_id, m.seq, m.role, m.created_utc, s.title, "
                    "COALESCE(m.display, m.content) AS text, 0 AS rank FROM messages m JOIN sessions s ON s.id=m.session_id "
                    "WHERE m.role IN ('user','assistant') AND (COALESCE(m.display, m.content) LIKE ? OR s.title LIKE ?) "
                    "ORDER BY m.id DESC LIMIT ?", (like, like, limit)).fetchall()
            words = [w for w in re.findall(r"\w{2,}", query.lower())]
            out = []
            for r in rows:
                d = dict(r)
                d["snippet"] = _snippet(d.pop("text") or "", words)
                out.append(d)
            return out

    # -- export / import ---------------------------------------------------
    def export_json(self, sid: str) -> Dict[str, Any]:
        with self.lock:
            s = self.get(sid)
            for m in s["messages"]:
                try:
                    m["recording"] = self.token_trace(sid, m["id"])
                except KeyError:
                    pass
        return {"format": "aperture.session.v1", "exported_utc": utc_now(), "session": s}

    def transcript(self, sid):
        # No title, system snapshot, attachment payload, summaries, tool calls or token metadata.
        lines = []
        for m in self.messages(sid):
            if m["role"] == "user":
                text = m["display"] if m["display"] is not None else m["content"]
                if m["display"] is None and text.startswith("[Saved memories]"):
                    text = "[Message omitted because it contains recalled context]"
                lines.append("You\n" + text)
            elif m["role"] == "assistant" and m["content"]:
                lines.append("Aperture\n" + m["content"])
        return "\n\n".join(lines) + "\n"

    def export_markdown(self, sid: str) -> str:
        s = self.get(sid)
        lines = [f"# {s['title']}", "", f"_Aperture conversation · started {s['created_utc']} · exported {utc_now()}_", ""]
        if s.get("summary"):
            lines += ["> **Summary of earlier turns (made when the context filled up):**", ">"]
            lines += [f"> {ln}" for ln in s["summary"].splitlines()] + [""]
        for m in s["messages"]:
            if m["role"] == "user":
                lines += ["## You", "", m["display"] if m["display"] is not None else m["content"], ""]
                files = (m.get("meta") or {}).get("attachments") or []
                if files:
                    lines += ["_Attached: " + ", ".join(f"`{f['name']}`" + (" (truncated)" if f.get("truncated") else "")
                                                        for f in files) + "_", ""]
            elif m["role"] == "assistant":
                if m["content"] or not m["tool_calls"]:
                    lines += ["## Aperture", "", m["content"] or "_(no text)_", ""]
                for tc in m["tool_calls"] or []:
                    fn = tc.get("function") or {}
                    lines += [f"**Tool call:** `{fn.get('name')}`", "", "```json", fn.get("arguments") or "{}", "```", ""]
            elif m["role"] == "tool":
                lines += [f"<details><summary>Tool result: {m.get('name') or ''}</summary>", "", "```",
                          (m["content"] or "")[:4000], "```", "</details>", ""]
        return "\n".join(lines).rstrip() + "\n"

    def import_json(self, data):
        with self.lock:
            self.conn.execute("BEGIN")
            self._importing = True
            try:
                row = self._import_json(data)
                self.conn.commit()
                return row
            except Exception:
                self.conn.rollback()
                raise
            finally:
                self._importing = False

    def _commit(self):
        if not getattr(self, "_importing", False):
            self.conn.commit()

    def _import_json(self, data: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(data, dict) or data.get("format") != "aperture.session.v1":
            raise ValueError("not a Aperture session export (format aperture.session.v1)")
        src = data.get("session") or {}
        title = clean_text(src.get("title") or "Imported chat")[:120]
        new = self.create(notes_snapshot=str(src.get("notes_snapshot") or ""), title=f"{title} (imported)")
        for m in src.get("messages") or []:
            if not isinstance(m,dict) or m.get("role") not in ("user", "assistant", "tool"):
                raise ValueError("Invalid message in backup")
            trace = m.get("recording")
            if trace is not None and (not isinstance(trace, dict) or not isinstance(trace.get("records"), list)
                                      or any(not isinstance(r, dict) for r in trace["records"])):
                raise ValueError("Invalid recording in backup")
            meta = dict(m.get("meta") or {})
            meta.pop("count_identity", None)
            if isinstance(meta.get("stats"), dict):
                meta["stats"] = {k: v for k, v in meta["stats"].items() if k != "recorded_tokens"}
            if trace and trace["records"]:
                meta.setdefault("stats", {})["recorded_tokens"] = len(trace["records"])
            self.add_message(new["id"], m["role"], str(m.get("content") or ""),
                             display=m.get("display"), reasoning=str(m.get("reasoning") or ""),
                             tool_calls=m.get("tool_calls"), tool_call_id=m.get("tool_call_id"),
                             name=m.get("name"), tokens=int(m.get("tokens") or 0), meta=meta, trace=trace)
        if src.get("summary"):
            self.touch(new["id"], summary=str(src["summary"]), summary_upto=int(src.get("summary_upto") or 0))
        with self.lock:
            self.conn.execute("UPDATE sessions SET title_locked=1 WHERE id=?", (new["id"],))
            self._commit()
        return self.get(new["id"], with_messages=False)


def _snippet(text: str, words: List[str], width: int = 160) -> str:
    low = text.lower()
    pos = min((low.find(w) for w in words if low.find(w) >= 0), default=0)
    start = max(0, pos - width // 3)
    piece = text[start:start + width].replace("\n", " ")
    return ("…" if start else "") + piece + ("…" if start + width < len(text) else "")
