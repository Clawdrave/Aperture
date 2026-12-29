"""Opt-in tools for the Aperture harness, with workspace confinement and approvals.

Permission modes (idea adapted from t3code's supervised / auto-accept-edits modes, MIT):
  off         no tools are offered to the model (default)
  supervised  read-only tools run automatically; every write and every shell command asks first
  auto-edits  reads and file edits inside the workspace run automatically; shell still asks
Shell commands always need approval, and a hard blocklist (idea from hermes-agent, MIT)
refuses destructive commands even when approved.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
import shell
from shell import check_command
from typing import Any, Dict, List, Optional, Tuple

READ_FILE_CHARS = 3000       # raised for larger contexts by the turn engine
READ_FILE_BYTES = 20_000_000
TOOL_RESULT_CHARS = 3000
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", "dist", "build"}

TOOL_GROUPS: Dict[str, List[str]] = {
    "files": ["read_file", "read_symbol", "list_dir", "search_files", "write_file", "edit_file", "send_file"],
    "git": ["git_status", "git_diff"],
    "shell": ["run_shell"],
    "memory": ["save_note", "search_memory"],
}
READ_ONLY = {"read_symbol", "read_file", "list_dir", "search_files", "git_status", "git_diff", "search_memory", "send_file"}
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
EDITS = {"write_file", "edit_file", "save_note"}
SHELL = {"run_shell"}


def _fn(name: str, desc: str, props: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": required}}}


_S = {"type": "string"}
_I = {"type": "integer"}
SCHEMAS: Dict[str, Dict[str, Any]] = {
    "read_symbol": _fn("read_symbol","Read an exact Python function, class or Class.method by qualified name in one workspace file. Use read_file for large definitions.",
                       {"path":_S,"symbol":_S},["path","symbol"]),
    "read_file": _fn("read_file", "Read a text file in the workspace. Optional 1-based start line and line count. "
                     "If more_lines_after is above 0, call again with start set to next_start before relying on the rest.",
                     {"path": _S, "start": _I, "lines": _I}, ["path"]),
    "list_dir": _fn("list_dir", "List a folder in the workspace ('.' for the root).", {"path": _S}, []),
    "search_files": _fn("search_files", "Find text (case-insensitive) in workspace files. Returns path:line matches.",
                        {"text": _S, "path": _S}, ["text"]),
    "write_file": _fn("write_file", "Create or overwrite a text file in the workspace. Read all of an existing file "
                      "before overwriting it, or use edit_file to change part of it.",
                      {"path": _S, "content": _S}, ["path", "content"]),
    "edit_file": _fn("edit_file", "Replace old_text with new_text in a workspace file. old_text must match exactly once.",
                     {"path": _S, "old_text": _S, "new_text": _S}, ["path", "old_text", "new_text"]),
    # Adapted from pi's send_file tool (earendil-works/pi, MIT).
    "send_file": _fn("send_file", "Offer a workspace file to the user as a download (max 25 MB). Use it after "
                     "writing a file the user asked for. The user still has to click to download.",
                     {"path": _S, "name": _S}, ["path"]),
    "git_status": _fn("git_status", "Show git branch and changed files in the workspace.", {}, []),
    "git_diff": _fn("git_diff", "Show uncommitted git changes, optionally for one path.", {"path": _S}, []),
    "run_shell": _fn("run_shell", "Run a PowerShell (Windows) or bash command in the workspace. The user must approve it. "
                     "It stops after timeout_seconds (default 120, at most 1800).",
                     {"command": _S, "timeout_seconds": _I}, ["command"]),
    "save_note": _fn("save_note", "Save a short lasting note. target 'user' for facts about the user, 'memory' for "
                     "everything else. action 'add' or 'remove'.",
                     {"target": {"type": "string", "enum": ["memory", "user"]},
                      "action": {"type": "string", "enum": ["add", "remove"]}, "text": _S}, ["target", "text"]),
    "search_memory": _fn("search_memory", "Search saved memories and past conversations.", {"query": _S}, ["query"]),
}

def _cap(text: str, limit: int = TOOL_RESULT_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n… [{len(text) - limit} more characters cut]"


def unified_diff(old: str, new: str, path: str) -> str:
    diff = difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                fromfile=f"a/{path}", tofile=f"b/{path}", n=2)
    return "".join(diff)


class ToolError(Exception):
    pass


import hashlib
import tempfile
import os
import re
import stat

def revision(path, data, proposed=""):
    prefix = str(path).encode("utf-8") + b"\0"
    if data is not None:
        st=path.stat()
        prefix+=repr((st.st_dev,st.st_ino,st.st_mtime_ns)).encode()
    prefix+=hashlib.sha256(proposed.encode("utf-8")).digest()
    return hashlib.sha256(prefix + (b"-" if data is None else b"+" + data)).hexdigest()


class ToolRunner:
    def __init__(self, settings, notes, memory_search, downloads_dir: Optional[Path] = None) -> None:
        self.last_edit = None
        self.journal={}
        self.journal_key=None
        self.edit_turn=None
        self.read_chars = READ_FILE_CHARS
        self.cancelled = threading.Event()
        self.reads = {}      # path -> (digest, lines the model has seen) in the current chat
        self.reads_chat = None
        self.reads_lock = threading.Lock()
        self.downloads_dir = downloads_dir
        self.settings = settings
        self.notes = notes
        self.memory_search = memory_search  # callable(query) -> list of dicts

    def begin_turn(self, sid, turn_id):
        self.edit_turn = (sid, turn_id)
        self.cancelled.clear()
        if sid != self.reads_chat:
            self.forget_reads()
            self.reads_chat = sid

    def forget_reads(self):
        """The model no longer has earlier file contents in front of it."""
        with self.reads_lock:
            self.reads.clear()

    def saw(self, path, raw, lines):
        digest = hashlib.sha256(raw).digest()
        with self.reads_lock:
            known = self.reads.get(path)
            self.reads[path] = (digest, (known[1] if known and known[0] == digest else set()) | set(lines))

    def unread(self, path, raw):
        """Lines of the current file that the model has not been shown."""
        digest = hashlib.sha256(raw).digest()
        with self.reads_lock:
            known = self.reads.get(path)
            seen = known[1] if known and known[0] == digest else set()
        return len(set(range(1, len(raw.decode("utf-8", "replace").splitlines()) + 1)) - seen)

    def require_read(self, name, path, raw):
        if name == "write_file" and raw and (missing := self.unread(path, raw)):
            raise ToolError(f"{path.name} already exists and {missing} of its lines have not been read in full since it last "
                            "changed. Read all of it with read_file first, or use edit_file to change only part of it.")

    # -- configuration -----------------------------------------------------
    def enabled_tools(self) -> List[str]:
        cfg = self.settings.get()
        if cfg["tools_mode"] == "off":
            return []
        names: List[str] = []
        # A fixed registry order keeps equivalent schema sets byte-stable.
        for group in TOOL_GROUPS:
            if group not in cfg["tool_groups"]:
                continue
            if group in ("files", "git", "shell") and not cfg["workspace"]:
                continue
            names += TOOL_GROUPS.get(group, [])
        return names

    def schemas(self) -> List[Dict[str, Any]]:
        return [SCHEMAS[n] for n in self.enabled_tools()]

    def needs_approval(self, name: str) -> bool:
        mode = self.settings.get()["tools_mode"]
        if name in SHELL:
            return True
        if name in READ_ONLY:
            return False
        if name in EDITS:
            return mode != "auto-edits"
        return True

    def workspace(self) -> Path:
        ws = self.settings.get()["workspace"]
        if not ws:
            raise ToolError("No workspace folder is set. Ask the user to choose one in Settings.")
        return Path(ws).resolve()

    def _resolve(self, path: str) -> Path:
        root = self.workspace()
        raw = str(path or ".").strip().strip('"')
        p = Path(os.path.expanduser(raw))
        full = (p if p.is_absolute() else root / p).resolve()
        if full != root and root not in full.parents:
            raise ToolError(f"'{raw}' is outside the workspace ({root}).")
        return full

    def _rel(self, p: Path) -> str:
        return p.relative_to(self.workspace()).as_posix() or "."

    # -- preview (shown in the approval card) ------------------------------
    def preview(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if name == "run_shell":
                blocked, risks = check_command(str(args.get("command") or ""))
                return {"kind": "command", "command": str(args.get("command") or ""), "cwd": str(self.workspace()),
                        "blocked": blocked, "risks": risks}
            if name in ("write_file", "edit_file"):
                path = self._resolve(args.get("path"))
                raw = path.read_bytes() if path.is_file() else None
                self.require_read(name, path, raw)
                old = (raw or b"").decode("utf-8-sig")
                new = self._new_content(name, path, old, args)
                return {"kind": "diff", "revision": revision(path, raw, new), "path": self._rel(path), "created": not path.exists(),
                        "diff": _cap(unified_diff(old, new, self._rel(path)), 12000)}
            if name == "save_note":
                return {"kind": "note", "target": args.get("target"), "action": args.get("action") or "add",
                        "text": str(args.get("text") or "")}
        except ToolError as exc:
            return {"kind": "error", "error": str(exc)}
        except Exception as exc:
            return {"kind": "error", "error": f"{exc.__class__.__name__}: {exc}"}
        return {"kind": "args"}

    @staticmethod
    def _new_content(name: str, path: Path, old: str, args: Dict[str, Any]) -> str:
        line = re.search(r"\r\n|\r|\n", old)
        def inserted(text):
            return re.sub(r"\r\n|\r|\n", line.group(), text) if line else text
        if name == "write_file":
            return inserted(str(args.get("content") or ""))
        if not path.is_file():
            raise ToolError(f"{path.name} does not exist; use write_file to create it.")
        old_text, new_text = str(args.get("old_text") or ""), str(args.get("new_text") or "")
        if not old_text:
            raise ToolError("old_text is empty")
        # Match LF or CRLF in the selection. Leave all bytes outside it untouched.
        parts = re.split(r"\r\n|\n|\r", old_text)
        pattern = re.compile(r"(?:\r\n|\n|\r)".join(map(re.escape, parts)))
        matches = list(pattern.finditer(old))
        count = len(matches)
        if count != 1:
            raise ToolError(f"old_text matches {count} places in {path.name}; it must match exactly once. "
                            "Include more surrounding lines.")
        return old[:matches[0].start()] + inserted(new_text) + old[matches[0].end():]

    # -- execution ---------------------------------------------------------
    def run(self, name: str, args: Dict[str, Any], *, expected=None) -> Dict[str, Any]:
        if name not in self.enabled_tools():
            return {"error": f"tool '{name}' is not enabled"}
        try:
            if name in ("write_file", "edit_file"):
                return self._commit_edit(name, args, expected)
            return getattr(self, f"_t_{name}")(args)
        except ToolError as exc:
            return {"error": str(exc)}
        except Exception as exc:
            return {"error": f"{exc.__class__.__name__}: {exc}"}

    @staticmethod
    def _index_symbols(source):
        # ast line numbers use universal newlines. Reject bare CR to preserve
        # exact input bytes, including CRLF, without remapping source lines.
        if '\r' in source.replace('\r\n', ''):
            raise ValueError('Use LF or CRLF source')
        import ast
        raw = source.encode('utf8')
        starts = [0] + [i+1 for i,c in enumerate(raw) if c == 10] + [len(raw)]
        definitions = []
        def walk(nodes, prefix):
            for node in nodes:
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                name = prefix + node.name
                line = min([node.lineno] + [d.lineno for d in node.decorator_list])
                start, end = starts[line-1], starts[node.end_lineno]
                digest = hashlib.sha256(raw[start:end]).hexdigest()
                definitions.append((name,line,node.end_lineno,start,end-start,digest))
                if isinstance(node,ast.ClassDef):
                    walk(node.body, name+'.')
        walk(ast.parse(source).body, '')
        return raw, definitions

    def _t_read_symbol(self,a):
        path=self._resolve(a.get("path"))
        if path.suffix.lower() not in (".py",".pyi") or not path.is_file() or path.stat().st_size>1_000_000:
            raise ToolError("Choose a Python source file up to 1 MB.")
        raw=path.read_bytes()
        if len(raw)>1_000_000 or b"\0" in raw:raise ToolError("Unsupported source.")
        blob,defs=self._index_symbols(raw.decode("utf-8-sig"))
        hits=[x for x in defs if x[0]==a.get("symbol")]
        if len(hits)!=1:raise ToolError("Missing or ambiguous qualified name. Use read_file.")
        name,first,last,start,length,digest=hits[0]
        source=blob[start:start+length]
        if self._resolve(a.get("path"))!=path or path.read_bytes()!=raw or hashlib.sha256(source).hexdigest()!=digest:
            raise ToolError("Source changed. Please read it again.")
        record=dict(path=self._rel(path),symbol=name,line=first,end=last,revision=hashlib.sha256(raw).hexdigest(),source=source.decode("utf8"))
        if len(json.dumps(record,ensure_ascii=False))>3400:
            return dict(path=record["path"][:260],line=first,end=last,revision=record["revision"],error="Definition too large. Use read_file with these lines.")
        return record

    def _t_read_file(self, a: Dict[str, Any]) -> Dict[str, Any]:
        p = self._resolve(a.get("path"))
        if not p.is_file():
            raise ToolError(f"not a file: {a.get('path')}")
        with p.open("rb") as source:
            data = source.read(READ_FILE_BYTES + 1)
        if b"\0" in data[:8000]:
            raise ToolError("binary file; not shown")
        partial = len(data) > READ_FILE_BYTES
        lines = data[:READ_FILE_BYTES].decode("utf-8", "replace").splitlines()
        start = max(1, int(a.get("start") or 1))
        count = max(1, min(int(a.get("lines") or 400), 2000))
        shown, whole, room = [], [], self.read_chars
        # Only whole lines count as read, measured as the JSON the model receives.
        for number, line in enumerate(lines[start - 1:start - 1 + count], start):
            row = f"{number:>5}  {line}"
            size = len(json.dumps(row, ensure_ascii=False))
            if size > room and shown:
                break
            if size > room:
                while len(json.dumps(row, ensure_ascii=False)) > room:
                    row = row[:len(row) * 3 // 4]
                shown.append(row + " [line cut]")
                break
            shown.append(row)
            whole.append(number)
            room -= size
        end = start - 1 + len(shown)
        if not partial:
            self.saw(p, data, whole)
        left = max(0, len(lines) - end)
        result = {"path": self._rel(p), "total_lines": len(lines), "content": "\n".join(shown),
                  "more_lines_after": left}
        if left and shown:
            result["next_start"] = end + 1
        if partial:
            result["note"] = "Only the first 20 MB of this file can be read. total_lines covers that part."
        return result

    def _t_list_dir(self, a: Dict[str, Any]) -> Dict[str, Any]:
        p = self._resolve(a.get("path") or ".")
        if not p.is_dir():
            raise ToolError(f"not a folder: {a.get('path')}")
        items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        names = [x.name + ("/" if x.is_dir() else "") for x in items if x.name not in SKIP_DIRS][:200]
        return {"path": self._rel(p), "entries": names, "truncated": len(items) > 200}

    def _t_search_files(self, a: Dict[str, Any]) -> Dict[str, Any]:
        needle = str(a.get("text") or "")
        if len(needle) < 2:
            raise ToolError("search text must be at least 2 characters")
        base = self._resolve(a.get("path") or ".")
        low, hits, scanned = needle.lower(), [], 0
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                fp = Path(dirpath) / fn
                try:
                    if fp.stat().st_size > 1_000_000:
                        continue
                    data = fp.read_bytes()
                except OSError:
                    continue
                scanned += 1
                if b"\0" in data[:4000]:
                    continue
                for i, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
                    if low in line.lower():
                        hits.append(f"{self._rel(fp)}:{i}: {line.strip()[:160]}")
                        if len(hits) >= 40:
                            return {"matches": hits, "truncated": True}
                if scanned > 5000:
                    return {"matches": hits, "truncated": True, "note": "stopped after 5000 files"}
        return {"matches": hits, "truncated": False}

    def _commit_edit(self, name, args, expected):
        path = self._resolve(args.get("path"))
        raw = path.read_bytes() if path.is_file() else None
        self.require_read(name, path, raw)
        old = (raw or b"").decode("utf-8-sig")
        new = self._new_content(name, path, old, args)
        original_revision=revision(path,raw)
        before = revision(path, raw, new)
        if expected is not None and expected != before:
            raise ToolError("File changed after preview. Read it again and request a new diff.")
        data = new.encode("utf-8-sig" if raw and raw.startswith(bytes.fromhex("efbbbf")) else "utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".aperture-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if self._resolve(args.get("path")) != path:
                raise ToolError("Workspace changed during edit")
            if raw is not None:
                os.chmod(temp, stat.S_IMODE(path.stat().st_mode))
            now = path.read_bytes() if path.is_file() else None
            if revision(path, now, new) != before:
                raise ToolError("File changed during edit. Preview again.")
            if raw is None:
                if os.name == "nt":
                    os.rename(temp,path)  # Windows rename fails if a new file appeared.
                else:
                    os.link(temp,path)
            else:
                os.replace(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)
        if name == "write_file" or not self.unread(path, raw or b""):
            self.saw(path, data, range(1, len(data.decode("utf-8", "replace").splitlines()) + 1))
        if not self.edit_turn or self.edit_turn!=getattr(self,"journal_turn",None):
            self.journal_turn=self.edit_turn
            self.journal={}
            self.journal_key=uuid.uuid4().hex
        previous=self.journal.get(path)
        # revision(path,raw) would now use the new file identity. Capture it before replacing.
        if previous and previous[1]!=original_revision:
            self.journal_key=None
        self.journal[path]=(previous[0] if previous else raw,revision(path,data))
        if len(self.journal)>64 or sum(len(x[0] or b"") for x in self.journal.values())>8*1024*1024:
            self.journal_key=None
        if self.journal_key is None:self.journal={}
        self.last_edit=(path,*self.journal[path]) if self.journal_key else None
        return {"path": self._rel(path), "undo_available": self.last_edit is not None, "written_chars": len(new), "created": raw is None,
                "diff": _cap(unified_diff(old, new, self._rel(path)), 2000)}

    def checkpoint(self):
        return dict(key=self.journal_key,paths=[dict(path=self._rel(p),created=raw is None) for p,(raw,_) in self.journal.items()])

    def forget_checkpoint(self):
        self.journal.clear()
        self.journal_key=None
        self.last_edit=None

    def rollback(self,key,paths):
        if not key or key!=self.journal_key or not paths or not self.journal:
            raise ToolError("This edit checkpoint expired.")
        selected=[(p,v) for p,v in self.journal.items() if self._rel(p) in paths]
        if len(selected)!=len(paths):raise ToolError("Invalid selection.")
        for p,(_,expected) in selected:
            if self._resolve(self._rel(p))!=p or not p.is_file() or revision(p,p.read_bytes())!=expected:
                raise ToolError("Files changed since the edit. No files restored.")
        restored=0
        try:
            for p,(raw,expected) in reversed(selected):
                self.last_edit=(p,raw,expected)
                self.undo(self._rel(p))
                self.journal.pop(p)
                restored+=1
        except Exception as exc:
            raise ToolError(f"Restored {restored} files before stopping. {exc}") from exc
        if not self.journal:self.forget_checkpoint()
        else:
            p=next(reversed(self.journal))
            self.last_edit=(p,*self.journal[p])

    def undo(self, name):
        if not self.last_edit:
            raise ToolError("No reversible edit in this session")
        path, raw, expected = self.last_edit
        if self._resolve(name)!=path or not path.is_file() or revision(path,path.read_bytes())!=expected:
            raise ToolError("The file or workspace changed. Undo cancelled.")
        if raw is None:
            path.unlink()
        else:
            fd,tmp=tempfile.mkstemp(dir=path.parent,prefix=".aperture-")
            try:
                with os.fdopen(fd,"wb") as out:
                    out.write(raw)
                    out.flush()
                    os.fsync(out.fileno())
                os.chmod(tmp,stat.S_IMODE(path.stat().st_mode))
                if revision(path,path.read_bytes())!=expected:
                    raise ToolError("File changed during undo")
                os.replace(tmp,path)
            finally:
                Path(tmp).unlink(missing_ok=True)
        self.last_edit=None

    def _t_send_file(self, a: Dict[str, Any]) -> Dict[str, Any]:
        if self.downloads_dir is None:
            raise ToolError("downloads are not available")
        p = self._resolve(a.get("path"))
        if not p.is_file():
            raise ToolError(f"not a file: {a.get('path')}")
        size = p.stat().st_size
        if size > MAX_DOWNLOAD_BYTES:
            raise ToolError(f"{p.name} is {size // (1024 * 1024)} MB; the limit is 25 MB")
        name = safe_file_name(str(a.get("name") or p.name))
        did = uuid.uuid4().hex[:16]
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, self.downloads_dir / f"{did}-{name}")  # a snapshot: later edits do not change it
        return {"download_id": did, "name": name, "size": size,
                "note_for_model": "The user now sees a Download button for this file."}

    def _git(self, *args: str) -> str:
        r = subprocess.run(["git", "-C", str(self.workspace()), *args], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           timeout=15, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise ToolError((r.stderr or r.stdout or "git failed").strip()[:400])
        return r.stdout

    def _t_git_status(self, a: Dict[str, Any]) -> Dict[str, Any]:
        return {"status": _cap(self._git("status", "--short", "--branch") or "(clean)")}

    def _t_git_diff(self, a: Dict[str, Any]) -> Dict[str, Any]:
        extra = ["--", self._rel(self._resolve(a["path"]))] if a.get("path") else []
        return {"diff": _cap(self._git("diff", *extra) or "(no uncommitted changes)", 6000)}

    def _t_run_shell(self, a: Dict[str, Any]) -> Dict[str, Any]:
        cmd = str(a.get("command") or "").strip()
        if not cmd:
            raise ToolError("empty command")
        blocked, _ = check_command(cmd)
        if blocked:
            raise ToolError(f"refused: {blocked}. Aperture never runs this kind of command.")
        try:
            seconds = int(a.get("timeout_seconds") or shell.DEFAULT_SECONDS)
        except (TypeError, ValueError):
            seconds = shell.DEFAULT_SECONDS
        return shell.run(cmd, str(self.workspace()), max(1, min(seconds, shell.MAX_SECONDS)), self.cancelled)

    def _t_save_note(self, a: Dict[str, Any]) -> Dict[str, Any]:
        target = str(a.get("target") or "memory")
        if (a.get("action") or "add") == "remove":
            return self.notes.remove(target, str(a.get("text") or ""))
        out = self.notes.add(target, str(a.get("text") or ""))
        out["note_for_model"] = "Saved. It will appear in the notes of new chats."
        return out

    def _t_search_memory(self, a: Dict[str, Any]) -> Dict[str, Any]:
        return {"results": self.memory_search(str(a.get("query") or ""))}


def safe_file_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .")[:120]
    return name or "file.txt"


def find_download(downloads_dir: Path, did: str) -> Optional[Path]:
    if not re.fullmatch(r"[0-9a-f]{16}", did or ""):
        return None
    for p in downloads_dir.glob(f"{did}-*"):
        if p.is_file():
            return p
    return None


def parse_arguments(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {}
    except ValueError:
        return {}
