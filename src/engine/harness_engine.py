"""The Aperture turn engine: multi-turn history inside a fixed llama.cpp context window.

How the context is managed (ideas adapted from pi's compaction and hermes-agent's
frozen-memory snapshot, both MIT; no code copied):

* The prompt for a session is append-only between compactions:
      [system: base + frozen notes snapshot + summary] [msg 1] [msg 2] ... [new msg]
  Nothing in front of the newest message changes from turn to turn, so llama.cpp's
  prompt cache (cache_prompt) skips re-reading the whole conversation each turn.
* Recalled memories are attached to the user message they were recalled for and
  stored with it, so later turns replay the exact same bytes.
* When the next request would not fit (prompt + reply reserve > n_ctx), older turns
  are condensed once into a summary by the same local model, and only recent turns
  are kept verbatim. This happens rarely, instead of sliding the window every turn
  (which would invalidate the cache every turn).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import base64
import binascii
import json
import re
import threading
import time
import uuid
import tool_window
from tool_progress import Progress, prompt_result
from observatory import prompt_digest
import hashlib
from typing import Any, Callable, Dict, List, Optional, Tuple

from harness_decoder import Decoder, DecoderError, estimate_tokens
from harness_docs import extract_text
from harness_tools import READ_FILE_CHARS, ToolRunner, parse_arguments

SYSTEM_BASE = (
    "You are Aperture, a helpful assistant that runs entirely on the user's own computer with a local "
    "language model. Answer clearly and directly. Use Markdown (lists, code blocks) when it helps. "
    "Some user messages start with a [Saved memories] block recalled from earlier chats; use it only "
    "when it is relevant. Files the user attaches appear in their message inside <file name=\"NAME\"> ... </file> tags. "
    "When the user asks you to create, write or output a file, put the complete file content in one fenced "
    "code block whose info string is file:NAME.EXT (for example ```file:notes.md); the user gets a download "
    "button for it. Use one such block per file and do not shorten the content."
)
MAX_ATTACHMENTS = 10
MAX_ATTACHMENT_CHARS = 2_000_000
MESSAGE_OVERHEAD = 8      # chat-template tokens around each message (role markers, separators)
SAFETY_MARGIN = 48        # slack for estimation error
MAX_TOOL_ROUNDS = 24
ROUNDS_SPENT = ("The tool limit for this turn has been reached. Do not call another tool. Answer now with what you have, "
                "and say what is still unfinished.")
APPROVAL_TIMEOUT = 300

_INLINE_TOOL = re.compile(r"<tool_call>\s*(\{[\s\S]*?\})\s*</tool_call>")
_THINK = re.compile(r"<think>([\s\S]*?)</think>")


class ClientGone(Exception):
    """The browser closed the stream (stop button, closed tab)."""


class Busy(Exception):
    pass


class ContextError(Exception):
    pass


def split_reasoning(content: str) -> Tuple[str, str]:
    reasoning = []
    m = _THINK.search(content)
    while m:
        reasoning.append(m.group(1).strip())
        content = content[:m.start()] + content[m.end():]
        m = _THINK.search(content)
    if "</think>" in content:  # template opened <think> in the prompt
        head, content = content.split("</think>", 1)
        reasoning.insert(0, head.replace("<think>", "").strip())
    return "\n\n".join(r for r in reasoning if r), content.strip()


def extract_inline_tool_calls(content: str) -> Tuple[List[Dict[str, Any]], str]:
    calls = []
    for i, m in enumerate(_INLINE_TOOL.finditer(content)):
        try:
            obj = json.loads(m.group(1))
        except ValueError:
            continue
        if obj.get("name"):
            args = obj.get("arguments", {})
            calls.append({"id": f"inline_{i + 1}", "type": "function",
                          "function": {"name": obj["name"],
                                       "arguments": json.dumps(args) if isinstance(args, dict) else str(args)}})
    return calls, _INLINE_TOOL.sub("", content).strip() if calls else content


class TurnEngine:
    def __init__(self, decoder: Decoder, sessions, settings, notes, memory, tools: ToolRunner,
                 model_name: Callable[[], Optional[str]], on_activity: Callable[[str, float], None],
                 generating: threading.Event) -> None:
        self.decoder = decoder
        self.sessions = sessions
        self.settings = settings
        self.notes = notes
        self.memory = memory
        self.tools = tools
        self.model_name = model_name
        self.on_activity = on_activity
        self.generating = generating
        self.lock = threading.Lock()
        self.stop_requested = threading.Event()
        self.steer_lock=threading.Lock()
        self.guidance=[]
        self.approvals: Dict[str, Dict[str, Any]] = {}
        self.approvals_lock = threading.Lock()

    # ------------------------------------------------------------------ prompt
    def system_prompt(self, session: Dict[str, Any], tool_names: List[str]) -> str:
        parts = [SYSTEM_BASE]
        if tool_names:
            ws = self.settings.get()["workspace"]
            parts.append(
                "You can call tools. " + (f"The workspace folder is {ws}; file paths are relative to it. " if ws else "")
                + "Read before you edit, keep edits small, and explain what you changed. "
                "The user approves shell commands and, depending on their settings, file edits; "
                "if a call is declined, do not retry it unchanged.")
        if session.get("notes_snapshot"):
            parts.append(session["notes_snapshot"])
        if session.get("summary"):
            parts.append("Summary of the earlier part of this conversation (older messages were condensed "
                         "to fit the context window):\n" + session["summary"])
        return "\n\n".join(parts)

    @staticmethod
    def api_message(m: Dict[str, Any]) -> Dict[str, Any]:
        if m["role"] == "assistant":
            out: Dict[str, Any] = {"role": "assistant", "content": m["content"] or ""}
            if m.get("tool_calls"):
                out["tool_calls"] = m["tool_calls"]
            return out
        if m["role"] == "tool":
            return {"role": "tool", "tool_call_id": m.get("tool_call_id") or "", "name": m.get("name") or "",
                    "content": m["content"]}
        return {"role": m["role"], "content": m["content"]}

    def message_tokens(self, m: Dict[str, Any]) -> int:
        # A saved count is specific to a tokenizer. Legacy or imported counts
        # are rechecked once per process using the decoder's content cache.
        identity = getattr(self.decoder, "count_identity", "")
        if m.get("tokens") and identity and (m.get("meta") or {}).get("count_identity") == identity:
            return int(m["tokens"])
        text = m.get("content") or ""
        if m.get("tool_calls"):
            text += json.dumps(m["tool_calls"])
        return self.decoder.count_tokens(text) + MESSAGE_OVERHEAD

    def _count_for_storage(self, text, meta):
        if hasattr(type(self.decoder), "measure_tokens"):
            count, exact = self.decoder.measure_tokens(text)
        else:
            count, exact = self.decoder.count_tokens(text), False
        if exact and getattr(self.decoder, "count_identity", ""):
            meta["count_identity"] = self.decoder.count_identity
        else:
            meta.pop("count_identity", None)
        return count + MESSAGE_OVERHEAD

    def live_messages(self, session: Dict[str, Any]) -> List[Dict[str, Any]]:
        read = self.sessions.prompt_messages if hasattr(type(self.sessions), "prompt_messages") else self.sessions.messages
        return read(session["id"], after=session["summary_upto"])

    def budget(self, session: Dict[str, Any], tool_schemas: List[Dict[str, Any]], messages=None) -> Dict[str, int]:
        cfg = self.settings.get()
        n_ctx = self.decoder.n_ctx(cfg["context_override"])
        names = [s["function"]["name"] for s in tool_schemas]
        fixed = self.decoder.count_tokens(self.system_prompt(session, names)) + MESSAGE_OVERHEAD
        if tool_schemas:
            fixed += self.decoder.count_tokens(json.dumps(tool_schemas)) + 16
        reserve = min(cfg["max_tokens"], max(128, n_ctx // 4))
        history = sum(self.message_tokens(m) for m in (messages if messages is not None else self.live_messages(session)))
        return {"n_ctx": n_ctx, "fixed": fixed, "reserve": reserve, "history": history,
                "available": n_ctx - fixed - reserve - SAFETY_MARGIN}

    # -------------------------------------------------------------- compaction
    @staticmethod
    def compact_duplicates(messages):
        """Build a temporary view only. Keep every tool call ID and the first exact result."""
        first, view = {}, []
        for msg in messages:
            text = msg.get("content") or ""
            if (msg.get("role") == "tool" and len(text) >= 512 and
                    msg.get("name") in {"read_file", "list_dir", "search_files", "git_diff", "git_status"}
                    and msg.get("tool_call_id") and not text.endswith("…(truncated)")):
                try:
                    decoded = json.loads(text)
                except ValueError:
                    decoded = None
                if (not isinstance(decoded, dict) or decoded.get("truncated") or decoded.get("error")
                        or (msg.get("meta") or {}).get("denied") or "…(truncated)" in text):
                    view.append(msg)
                    continue
                key = (msg["name"], text)
                if key in first:
                    ref = first[key]
                    msg = dict(msg, content=json.dumps({"identical_to_tool_call_id": ref}), tokens=0)
                else:
                    first[key] = msg["tool_call_id"]
            view.append(msg)
        return view

    def ensure_fits(self, sid: str, tool_schemas: List[Dict[str, Any]], emit: Callable[[Dict[str, Any]], None]) -> tuple:
        session = self.sessions.get(sid, with_messages=False)
        msgs = self.live_messages(session)
        progress = getattr(self, "tool_progress", None)
        self.repeated_pairs = 0
        if progress:
            msgs, self.repeated_pairs = progress.collapse(msgs)
        b = self.budget(session, tool_schemas, msgs)
        if b["history"] <= b["available"]:
            return session, msgs, b
        # Only replace duplicate, nontruncated outputs if this avoids a full
        # summary. If it fails, summarize the original, never a dangling reference.
        if self.settings.get().get("compact_duplicates"):
            view = self.compact_duplicates(msgs)
            if any(a is not bmsg for a, bmsg in zip(view, msgs)):
                smaller = self.budget(session, tool_schemas, view)
                if smaller["history"] <= smaller["available"]:
                    smaller["dedup_saved"] = b["history"] - smaller["history"]
                    emit({"type": "status", "text": f"Reused duplicate outputs · {smaller['dedup_saved']} estimated tokens saved"})
                    return session, view, smaller
        if b["available"] < 64:
            raise ContextError(f"The model's context window ({b['n_ctx']} tokens) is too small for the system "
                               f"prompt and tools ({b['fixed']} tokens). Turn tools off or raise -c in the launcher.")
        keep_budget = int(b["available"] * self.settings.get()["keep_recent_ratio"])
        user_idx = [i for i, m in enumerate(msgs) if m["role"] == "user"
                    and not (m.get("meta") or {}).get("steered")]
        tail = [0] * (len(msgs) + 1)
        for i in range(len(msgs) - 1, -1, -1):
            tail[i] = tail[i + 1] + self.message_tokens(msgs[i])
        cut = next((i for i in user_idx if tail[i] <= keep_budget), None)
        if cut is None and user_idx:
            cut = user_idx[-1]
        if not cut:
            if user_idx and user_idx[0] == 0:
                window = tool_window.fit(self, sid, session, tool_schemas, msgs, b, emit)
                if window:
                    return session, *window
            last = tail[user_idx[-1]] if user_idx else b["history"]
            raise ContextError(f"This message and its tool results need about {last} tokens, but only "
                               f"{b['available']} fit in the {b['n_ctx']}-token context. Shorten it, start a new "
                               "chat, or raise -c in the launcher.")
        older = msgs[:cut]
        emit({"type": "status", "text": f"Condensing {len(older)} older messages to fit the "
                                         f"{b['n_ctx']}-token context…"})
        started = time.time()
        summary, method = self.summarize(session, older, b["n_ctx"])
        # Never advance the persistent boundary until we have a usable prompt.
        session = dict(session, summary=summary, summary_upto=older[-1]["seq"])
        recent = msgs[cut:]
        after = self.budget(session, tool_schemas, recent)
        while after["history"] > after["available"]:
            if after["available"] >= 64:
                window = tool_window.fit(self, sid, session, tool_schemas, recent, after, emit)
                if window:
                    recent, after = window
                    break
            if len(summary) <= 64:
                raise ContextError("The current instruction and latest tool exchange exceed the available context.")
            summary = summary[:max(64, len(summary) // 2)]
            session["summary"] = summary
            after = self.budget(session, tool_schemas, recent)
        self.sessions.touch(sid, summary=summary, summary_upto=session["summary_upto"])
        self.tools.forget_reads()
        emit({"type": "compacted", "summary": self.sessions.get(sid, with_messages=False)["summary"],
              "summary_upto": older[-1]["seq"], "method": method, "condensed_messages": len(older),
              "seconds": round(time.time() - started, 2)})

        return session, recent, after

    def summarize(self, session: Dict[str, Any], older: List[Dict[str, Any]], n_ctx: int) -> Tuple[str, str]:
        cfg = self.settings.get()
        fallback = self._fallback_summary(session, older)
        if not cfg["auto_summarize"]:
            return fallback, "fallback"
        lines = []
        for m in older:
            text = (m.get("display") if m["role"] == "user" and m.get("display") is not None else m["content"]) or ""
            if m["role"] == "tool":
                lines.append(f"[Tool result {m.get('name') or ''}]: {text[:300]}")
            elif m["role"] == "assistant" and m.get("tool_calls") and not text:
                names = ", ".join((c.get("function") or {}).get("name", "?") for c in m["tool_calls"])
                lines.append(f"[Assistant called tools]: {names}")
            else:
                lines.append(f"[{'User' if m['role'] == 'user' else 'Assistant'}]: {text[:900]}")
        out_tokens = max(160, min(400, n_ctx // 6))
        room = n_ctx - out_tokens - 260 - estimate_tokens(session.get("summary") or "")
        transcript = "\n".join(lines)
        while estimate_tokens(transcript) > room and len(lines) > 1:
            lines.pop(0)  # keep the most recent part of what is being condensed
            transcript = "\n".join(lines)
        transcript = transcript[: max(400, room * 3)]
        prior = f"Existing summary of even earlier messages:\n{session['summary']}\n\n" if session.get("summary") else ""
        payload = {
            "model": self.model_name() or "local",
            "messages": [
                {"role": "system", "content": "You condense conversations so an assistant can continue them "
                                              "seamlessly. Be factual and brief."},
                {"role": "user", "content": prior + "Conversation to condense:\n" + transcript +
                 "\n\nWrite a summary under these headings, as short bullet points:\n"
                 "Goal:\nUser preferences and constraints:\nKey facts, decisions and results:\n"
                 "Open questions and next steps:\n"
                 "Keep names, numbers, file paths and code identifiers exact. At most 180 words."},
            ],
            "max_tokens": out_tokens, "temperature": 0.2,
        }
        try:
            result = self.decoder.complete(payload)
            _, text = split_reasoning(result.get("content") or "")
            if len(text.strip()) >= 40:
                return text.strip(), "model"
        except Exception:
            pass
        return fallback, "fallback"

    @staticmethod
    def _fallback_summary(session: Dict[str, Any], older: List[Dict[str, Any]]) -> str:
        asks = [((m.get("display") if m.get("display") is not None else m["content"]) or "").strip().replace("\n", " ")
                for m in older if m["role"] == "user"]
        body = "Earlier in this chat the user asked:\n" + "\n".join(f"- {a[:140]}" for a in asks[-10:])
        if session.get("summary"):
            body = session["summary"][:600] + "\n\n" + body
        return body

    # ---------------------------------------------------------------- approvals
    def decide(self, approval_id: str, allow: bool, note: str = "") -> bool:
        with self.approvals_lock:
            entry = self.approvals.get(approval_id)
        if not entry:
            return False
        entry["allow"] = bool(allow)
        entry["note"] = str(note or "")[:500]
        entry["event"].set()
        return True

    def _wait_for_approval(self, call: Dict[str, Any], name: str, args: Dict[str, Any], preview: Dict[str, Any],
                           emit: Callable[[Dict[str, Any]], None], interactive: bool) -> Tuple[bool, str]:
        if not interactive:
            return False, "No one was available to approve this tool call."
        aid = uuid.uuid4().hex[:10]
        entry = {"event": threading.Event(), "allow": None, "note": ""}
        with self.approvals_lock:
            self.approvals[aid] = entry
        try:
            emit({"type": "approval", "id": aid, "call_id": call["id"], "name": name, "args": args, "preview": preview})
            waited = 0
            while not entry["event"].wait(5):
                waited += 5
                emit({"type": "ping"})  # raises ClientGone if the browser went away
                if waited >= APPROVAL_TIMEOUT or self.stop_requested.is_set():
                    return False, "The approval request timed out."
            return bool(entry["allow"]), entry["note"]
        finally:
            with self.approvals_lock:
                self.approvals.pop(aid, None)

    # ------------------------------------------------------------------- turns
    def stop(self) -> None:
        self.stop_requested.set()
        self.tools.cancelled.set()
        self.decoder.abort()
        with self.approvals_lock:
            for entry in self.approvals.values():
                entry["allow"] = False
                entry["event"].set()

    @staticmethod
    def clean_attachments(raw: Any) -> List[Dict[str, str]]:
        if not raw:
            return []
        if not isinstance(raw, list) or len(raw) > MAX_ATTACHMENTS:
            raise ValueError(f"attach at most {MAX_ATTACHMENTS} files at a time")
        out = []
        for item in raw:
            if not isinstance(item, dict) or not isinstance(item.get("text", item.get("data")), str):
                raise ValueError("each attachment needs a name and its text")
            name = re.sub(r'[\x00-\x1f"<>]', "", str(item.get("name") or "file.txt")).strip()[:120] or "file.txt"
            if isinstance(item.get("data"), str):  # base64 of a Word/Excel/PowerPoint/PDF file
                try:
                    blob = base64.b64decode(item["data"], validate=True)
                except (ValueError, binascii.Error):
                    raise ValueError(f"{name} was not sent correctly")
                item = {"text": extract_text(name, blob)}
            text = item["text"].lstrip("\ufeff").replace("\r\n", "\n")  # strip a BOM (as pi does)
            if not text.strip():
                continue  # empty files add nothing
            if len(text) > MAX_ATTACHMENT_CHARS:
                raise ValueError(f"{name} is larger than {MAX_ATTACHMENT_CHARS // 1_000_000} MB of text")
            if "\x00" in text[:8000]:
                raise ValueError(f"{name} looks like a binary file; only text files can be attached")
            out.append({"name": name, "text": text})
        return out

    def _attachment_block(self, session: Dict[str, Any], schemas: List[Dict[str, Any]], head: str, prompt: str,
                          files: List[Dict[str, str]], emit: Callable[[Dict[str, Any]], None]
                          ) -> Tuple[str, List[Dict[str, Any]]]:
        """Format attached files, shortening them if the message would not fit in the context window."""
        if not files:
            return "", []
        b = self.budget(session, schemas)
        # Room for one message once older turns are condensed: leave space for the summary itself.
        room = int(b["available"] * 0.85) - 400 - self.decoder.count_tokens(head + prompt) - 24 * len(files)
        sizes = [self.decoder.count_tokens(f["text"]) for f in files]
        total = sum(sizes)
        ratio = 1.0 if total <= room else max(0.0, room / max(total, 1)) * 0.95
        parts, meta = [], []
        for f, size in zip(files, sizes):
            text = f["text"]
            keep = len(text) if ratio >= 1.0 else int(len(text) * ratio)
            truncated = keep < len(text)
            body = text[:keep]
            if truncated:
                body += (f"\n[... truncated: only the first {keep:,} of {len(text):,} characters fit in the "
                         f"model's {b['n_ctx']}-token context window]")
            # Format adapted from pi's @file handling (earendil-works/pi, MIT).
            parts.append(f'<file name="{f["name"]}">\n{body}\n</file>')
            meta.append({"name": f["name"], "chars": len(text), "tokens": size, "truncated": truncated,
                         "kept_chars": keep})
            if truncated:
                pct = int(100 * keep / max(len(text), 1))
                emit({"type": "status", "text": f"{f['name']} is too long for the {b['n_ctx']}-token context "
                                                 f"window, so only its first {pct}% was given to the model."})
        if ratio <= 0:
            raise ContextError(f"There is no room left for attached files in the {b['n_ctx']}-token context "
                               "window. Start a new chat or raise -Context in the launcher.")
        return "\n\n".join(parts) + "\n\n", meta

    def steer(self,text):
        with self.steer_lock:
            if (not self.generating.is_set() or self.stop_requested.is_set() or
                len(self.guidance)>=8 or not text.strip() or len(text)>8192):return False
            self.guidance.append(text)
            return True

    def take_guidance(self,closing=False):
        with self.steer_lock:
            if closing:self.generating.clear()
            pending,self.guidance=self.guidance,[]
            return pending

    def run_turn(self, sid: Optional[str], prompt: str, emit: Callable[[Dict[str, Any]], None],
                 remember: bool = False, interactive: bool = True,
                 attachments: Any = None) -> Dict[str, Any]:
        turn_clock = time.perf_counter()
        prompt = (prompt or "").replace("\r\n", "\n").strip()
        files = self.clean_attachments(attachments)
        if not prompt and files:
            prompt = "Please look at the attached file" + ("s." if len(files) > 1 else ".")
        if not prompt:
            raise ValueError("empty message")
        if not self.lock.acquire(blocking=False):
            raise Busy("Aperture is already answering. Wait for it to finish or press Stop.")
        self.stop_requested.clear()
        self.tool_progress = Progress()
        self.repeat_warnings = 0
        self.generating.set()
        try:
            cfg = self.settings.get()
            session = self.sessions.get(sid, with_messages=False) if sid else self.sessions.create(self.notes.snapshot())
            sid = session["id"]
            emit({"type": "session", "session": session})
            self.on_activity(f"turn:{prompt[:64]}", 1.8)

            recalled = self.memory.recall(prompt, limit=cfg["recall_k"]) if cfg["recall_k"] else []
            head = ""
            if recalled:
                block = "\n".join(f"- {r['subject']}: {r['content'][:240]}" for r in recalled)
                head = f"[Saved memories]\n{block}\n[/Saved memories]\n\n"
            files_text, files_meta = self._attachment_block(session, self.tools.schemas(), head, prompt, files, emit)
            content = head + files_text + prompt
            first = not self.sessions.has_user(sid)
            meta: Dict[str, Any] = {"recalled": [{"id": r["id"], "subject": r["subject"]} for r in recalled]}
            meta["source_bounds"]=[len(head),len(files_text)]
            if files_meta:
                meta["attachments"] = files_meta
            user_msg = self.sessions.add_message(
                sid, "user", content, display=prompt,
                tokens=self._count_for_storage(content, meta), meta=meta)
            if first:
                self.sessions.auto_title(sid, prompt)
            emit({"type": "user", "message": user_msg,
                  "recalled": [{"id": r["id"], "subject": r["subject"], "content": r["content"]} for r in recalled]})

            schemas = [] if getattr(self.decoder,"prism",False) else self.tools.schemas()
            # About an eighth of the context per file read, within fixed bounds.
            self.tools.read_chars = max(READ_FILE_CHARS, min(16000, self.decoder.n_ctx(cfg["context_override"]) * 3 // 8))
            names = [s["function"]["name"] for s in schemas]
            turn_id = uuid.uuid4().hex
            self.tools.begin_turn(sid,turn_id)
            totals = {"completion_tokens": 0, "seconds": 0.0, "turn_id": turn_id}
            last: Dict[str, Any] = {}
            rounds = 0
            while True:
                use_tools = bool(schemas) and rounds < MAX_TOOL_ROUNDS
                # Tools stay in the prompt after the last round. Removing them would change its
                # beginning and force the decoder to read the whole conversation again.
                session, live, b = self.ensure_fits(sid, schemas, emit)
                messages = [{"role": "system", "content": self.system_prompt(session, names)}]
                messages += [self.api_message(m) for m in live]
                prompt_est = b["fixed"] + b["history"]
                if schemas and not use_tools:
                    messages.append({"role": "user", "content": ROUNDS_SPENT})
                    prompt_est += self.decoder.count_tokens(ROUNDS_SPENT) + MESSAGE_OVERHEAD
                max_tokens = max(64, min(cfg["max_tokens"], b["n_ctx"] - prompt_est - 16))
                payload: Dict[str, Any] = {"model": self.model_name() or "local", "messages": messages,
                                           "max_tokens": max_tokens, "temperature": cfg["temperature"]}
                if getattr(self.decoder,"prism",False):
                    payload.update(logprobs=True,top_logprobs=5,cache_prompt=False)
                elif cfg.get("record_tokens"):
                    payload.update(logprobs=True, top_logprobs=5)
                if schemas:
                    payload["tools"] = schemas
                    payload["tool_choice"] = "auto" if use_tools else "none"
                emit({"type": "start", "round": rounds, "max_tokens": max_tokens})
                if getattr(self.decoder,"deferred",False):
                    # Attach provenance to a private copy, never change model inputs.
                    self.provenance=[dict(m) for m in messages]
                    for segment,stored in zip(self.provenance[1:],live):
                        if segment.get("role")!="user": continue
                        bounds=(stored.get("meta") or {}).get("source_bounds")
                        if not isinstance(bounds,list) or len(bounds)!=2:continue
                        a,f=bounds
                        text=segment.get("content","")
                        if type(a)==type(f)==int and a>=0 and f>=0 and a+f<=len(text):
                            segment["parts"]=[(4,text[:a]),(6,text[a:a+f]),(2,text[a+f:])]
                last = self._stream_reply(sid, payload, emit, {
                    "round": rounds + 1, "turn_id": turn_id, "model": payload["model"],
                    "request_hash":prompt_digest(payload),
                    "prefix_change": self.prefix_change(sid, payload),
                    "temperature": payload["temperature"], "context": b["n_ctx"],
                    "tokenizer": getattr(self.decoder, "count_identity", ""),
                    "profile": getattr(self.decoder, "profile", ""),
                    "dedup_saved": b.get("dedup_saved", 0),
                    "window_groups": b.get("window_groups", 0),
                    "window_saved": b.get("window_saved", 0),
                    "repeat_warnings": self.repeat_warnings,
                    "repeated_pairs": self.repeated_pairs,
                    "reserve_estimate": b["reserve"], "fixed_estimate": b["fixed"], "history_estimate": b["history"],
                    "round_start_ms": round(1000 * (time.perf_counter() - turn_clock), 2)
                })
                totals["completion_tokens"] += last["stats"].get("completion_tokens") or 0
                totals["seconds"] += last["stats"].get("seconds") or 0
                # The round that read the most says how long rereading this chat would take.
                if (last["stats"].get("prompt_tokens_new") or 0) > totals.get("prompt_tokens_read", 0):
                    totals["prompt_tokens_read"] = last["stats"]["prompt_tokens_new"]
                    totals["prompt_read_rate"] = last["stats"].get("prompt_per_second")
                if last["stopped"] or not last["tool_calls"] or not use_tools:
                    break
                self._run_tools(sid, last["tool_calls"], names, emit, interactive)
                if self.stop_requested.is_set():
                    break
                # User steering is an ordinary new user message after all tool
                # results. Never rewrite a pending approval or a sampled prefix.
                guidance=self.take_guidance()
                if guidance:
                    text="\n\n".join(guidance)
                    try:
                        note=self.sessions.add_message(sid,"user",text,display=text,
                            tokens=self._count_for_storage(text,{}),meta={"steered":True})
                    except Exception:
                        emit(dict(type="unapplied",text=text))
                        raise
                    emit(dict(type="user",message=note,recalled=[]))
                rounds += 1

            saved_memory = None
            stopped = bool(last.get("stopped") or self.stop_requested.is_set())
            completed = (not stopped and not last.get("tool_calls") and
                         last.get("stats", {}).get("finish_reason") in ("stop", "eos", "end_turn"))
            if remember and completed and last.get("content"):
                saved_memory = self.memory.add("episodic", prompt[:48],
                                               f"Q: {prompt[:200]} -> A: {last['content'][:300]}")
                emit({"type": "memory_saved", "memory": {"id": saved_memory["id"], "subject": saved_memory["subject"]}})
            session = self.sessions.get(sid, with_messages=False)
            totals.update(rounds=rounds + 1, elapsed=round(time.perf_counter() - turn_clock, 3))
            used = last.get("stats", {}).get("prompt_tokens_total") or 0
            used += last.get("stats", {}).get("completion_tokens") or 0
            self.sessions.touch(sid, last_prompt_tokens=used)
            result = {"type": "done", "session_id": sid, "title": session["title"],
                      "reply": last.get("content", ""), "stopped": stopped, "completed": completed,
                      "stats": last.get("stats", {}), "totals": totals,
                      "context": {"used": used, "n_ctx": self.decoder.n_ctx(cfg["context_override"])},
                      "saved_memory": saved_memory}
            emit(result)
            return result
        finally:
            self.provenance=[]
            unused=self.take_guidance(closing=True)
            self.lock.release()
            if unused:emit(dict(type="unapplied",text="\n\n".join(unused)))
            self.on_activity("reply", 1.3)

    def prefix_change(self, sid, payload):
        """First differing request segment. Only engine timings can measure actual reuse."""
        def key(obj):
            return hashlib.blake2s(json.dumps(obj, ensure_ascii=False, separators=(",",":")).encode("utf8","replace"),
                                   digest_size=16).digest()
        engine = (sid, payload.get("model"), getattr(self.decoder, "count_identity", ""))
        tools = key(payload.get("tools"))
        messages = tuple(key(msg) for msg in payload["messages"])
        previous = getattr(self, "_previous_request", None)
        self._previous_request = engine, tools, messages
        if not previous or engine != previous[0]:
            return "New session or model"
        if tools != previous[1]:
            return "Tool schema changed"
        before = previous[2]
        for i,(a,b) in enumerate(zip(before,messages)):
            if a != b:
                return "System prompt changed" if i==0 else f"Message {i} changed"
        if len(before) < len(messages):
            return f"Appended after {len(before)} messages"
        return "Same request prefix" if len(before)==len(messages) else "History shortened"

    def _stream_reply(self, sid: str, payload: Dict[str, Any], emit: Callable[[Dict[str, Any]], None], metrics=None) -> Dict[str, Any]:
        content_parts: List[str] = []
        reasoning_parts: List[str] = []
        final: Dict[str, Any] = {}
        started = time.perf_counter()
        first_token: Optional[float] = None
        first_content = None
        stopped = False
        error: Optional[str] = None
        records = []
        replay=None
        if getattr(self.decoder,"deferred",False):self.decoder.snapshot=None
        if getattr(self.decoder,"prism",False):
            from prism import Replay
            self.decoder.replay=replay=Replay()
        gen = self.decoder.stream(payload)
        try:
            for ev in gen:
                if self.stop_requested.is_set():
                    stopped = True
                    break
                kind = ev["type"]
                if kind in ("content", "reasoning"):
                    if kind == "content" and first_content is None and ev.get("text"):
                        first_content = time.perf_counter()
                    if first_token is None:
                        first_token = time.perf_counter()
                    (content_parts if kind == "content" else reasoning_parts).append(ev["text"])
                    emit({"type": kind, "text": ev["text"]})
                elif kind == "score" and payload.get("logprobs"):
                    if replay:
                        replay.ingest(ev["record"])
                        if ev["record"].get("attention",{}).get("heads"):
                            emit(dict(type="lens",sample=ev["record"]))
                    records.append(dict(ev["record"], received_ms=round(1000*(time.perf_counter()-started), 2)))
                elif kind == "done":
                    final = ev
        except ClientGone:
            stopped = True
            raise
        except DecoderError as exc:
            if self.stop_requested.is_set():
                stopped = True
            else:
                error = str(exc)
        except OSError:
            if not self.stop_requested.is_set():
                error = "The connection to the model server was lost mid-reply."
            stopped = True
        finally:
            gen.close()
            stopped = stopped or self.stop_requested.is_set()
            raw = "".join(content_parts)
            reasoning, content = split_reasoning(raw)
            reasoning = "\n\n".join(p for p in ("".join(reasoning_parts).strip(), reasoning) if p)
            tool_calls = list(final.get("tool_calls") or [])
            if not tool_calls and "<tool_call>" in content:
                tool_calls, content = extract_inline_tool_calls(content)
            elapsed = time.perf_counter() - started
            timings = final.get("timings") or {}
            usage = final.get("usage") or {}
            completion = int(timings.get("predicted_n") or usage.get("completion_tokens") or 0)
            stats = {
                **(metrics or {}),
                **{key: timings.get(key) for key in ("prompt_ms", "predicted_ms", "prompt_per_second", "draft_n", "draft_n_accepted")},
                "first_content_seconds": round(first_content - started, 3) if first_content else None,
                "completion_tokens": completion,
                "seconds": round(elapsed, 3),
                "first_token_seconds": round(first_token - started, 3) if first_token else None,
                "tokens_per_second": round(float(timings["predicted_per_second"]), 2)
                if timings.get("predicted_per_second") else None,
                "prompt_tokens_new": timings.get("prompt_n"),
                "prompt_tokens_cached": timings.get("cache_n"),
                "prompt_tokens_total": (int(timings.get("prompt_n") or 0) + int(timings.get("cache_n") or 0))
                or usage.get("prompt_tokens"),
                "finish_reason": "stopped" if stopped else final.get("finish_reason"),
            }
            if content or reasoning or tool_calls or not error:
                text_for_tokens = content + (json.dumps(tool_calls) if tool_calls else "")
                trace = None
                if payload.get("logprobs"):
                    stats["recorded_tokens"] = len(records)
                    if replay:
                        stats["attention_samples"]=sum(bool(x.get("attention",{}).get("heads")) for x in records)
                    if records:
                        trace = {"model": payload["model"], "temperature": payload["temperature"],
                                 "source": "decoder_top_logprobs", "records": records}
                assistant_meta = {"stats": stats, "stopped": stopped}
                msg = self.sessions.add_message(
                    sid, "assistant", content, reasoning=reasoning, tool_calls=tool_calls or None,
                    tokens=self._count_for_storage(text_for_tokens, assistant_meta),
                    meta=assistant_meta, trace=trace)
                if getattr(self.decoder,"deferred",False) and not tool_calls and not stopped and not error:
                    from after import Snapshot
                    packet=final.get("snapshot") or {}
                    if packet.get("pieces"):
                        try:
                            self.decoder.snapshot=Snapshot(sid,msg["id"],self.decoder,packet,getattr(self,"provenance",payload["messages"]))
                            emit(self.decoder.snapshot.describe())
                        except ValueError as exc:emit(dict(type="notice",text=str(exc)))
                    else:emit(dict(type="notice",text=packet.get("error","No complete token sequence for this reply.")))
                if replay and content and not tool_calls:
                    replay.bind(sid,msg["id"],self.decoder,records,content)
                result = {"content": content, "tool_calls": tool_calls, "stopped": stopped, "stats": stats,
                          "message": msg}
            else:
                result = {"content": "", "tool_calls": [], "stopped": stopped, "stats": stats, "message": None}
        if error:
            raise DecoderError(error)
        emit({"type": "assistant", "message": result["message"], "stats": stats})
        if stats["finish_reason"] == "length":
            emit({"type": "status", "text": "The reply hit its length limit. Say 'continue' to get the rest."})
        return result

    def _run_tools(self, sid, calls, enabled, emit, interactive):
        # Only commute independent reads. Mixed rounds retain serial approval,
        # edit and shell barriers. Commit results on the engine thread in order.
        safe = {"read_symbol", "read_file", "list_dir", "search_files"}
        if (len(calls) <= 1 or not self.settings.get().get("parallel_reads") or
                any((c.get("function") or {}).get("name") not in safe.intersection(enabled) for c in calls)):
            for call in calls:
                if self.stop_requested.is_set():
                    self._save_tool(sid, call, {}, {"error": "Stopped before execution"}, True, emit, 0)
                else:
                    self._handle_tool(sid, call, enabled, emit, interactive)
            return

        def read_one(name, args):
            started = time.perf_counter()
            if self.stop_requested.is_set():
                return {"error": "Stopped before execution"}, 0
            return self.tools.run(name, args), round((time.perf_counter()-started)*1000, 2)

        jobs, results = {}, []
        with ThreadPoolExecutor(max_workers=3) as pool:
            for call in calls:
                fn = call["function"]
                name, args = fn["name"], parse_arguments(fn.get("arguments"))
                preview = self.tools.preview(name, args)
                if preview.get("blocked") or preview.get("kind") == "error" or self.tools.needs_approval(name):
                    # No mixed side effects in this branch, refuse newly restricted reads.
                    results.append((call, args, None, preview))
                    continue
                emit({"type": "tool_call", "call_id": call["id"], "name": name, "args": args,
                      "needs_approval": False, "preview": preview})
                key = (name, json.dumps(args, sort_keys=True))
                if key not in jobs:
                    jobs[key] = pool.submit(read_one, name, args)
                results.append((call, args, jobs[key], preview))
            for call, args, future, preview in results:
                result, ms = future.result() if future else ({"error": preview.get("error") or "Read blocked"}, 0)
                self._save_tool(sid, call, args, result, future is None, emit, ms)

    def _handle_tool(self, sid: str, call: Dict[str, Any], enabled: List[str],
                     emit: Callable[[Dict[str, Any]], None], interactive: bool) -> None:
        fn = call.get("function") or {}
        name = fn.get("name") or ""
        args = parse_arguments(fn.get("arguments"))
        preview = self.tools.preview(name, args) if name in enabled else {"kind": "error", "error": "not enabled"}
        invalid = preview.get("kind") == "error"
        needs = name in enabled and not invalid and self.tools.needs_approval(name)
        emit({"type": "tool_call", "call_id": call["id"], "name": name, "args": args,
              "needs_approval": needs, "preview": preview})
        started = time.perf_counter()
        denied, note = False, ""
        if name not in enabled:
            result = {"error": f"Unknown or disabled tool '{name}'. Available: {', '.join(enabled) or 'none'}."}
        elif invalid:
            result = {"error": preview["error"]}  # e.g. edit text not found: nothing to approve
        elif preview.get("blocked"):
            result = {"error": f"Refused: {preview['blocked']}. Aperture never runs this kind of command."}
            denied = True
        else:
            allowed = True
            if needs:
                allowed, note = self._wait_for_approval(call, name, args, preview, emit, interactive)
            if allowed and not self.stop_requested.is_set():
                self.on_activity(f"tool:{name}", 1.9)
                if name in ("write_file", "edit_file"):
                    result = self.tools.run(name, args, expected=preview["revision"])
                else:
                    result = self.tools.run(name, args)
            else:
                denied = True
                result = {"error": "The user declined this tool call." + (f" Their note: {note}" if note else "")}
        self._save_tool(sid, call, args, result, denied, emit, round(1000*(time.perf_counter()-started), 2))

    def _save_tool(self, sid, call, args, result, denied, emit, elapsed_ms):
        name = (call.get("function") or {}).get("name") or ""
        if name in ("write_file","edit_file") and not result.get("error"):
            emit(dict(type="checkpoint",**self.tools.checkpoint()))
        advice = None
        if not denied and hasattr(self, "tool_progress"):
            advice = self.tool_progress.observe(name, args, result)
        if advice:
            self.repeat_warnings += 1
            emit(dict(type="status", text=advice, repeat_warning=True))
        limit = self.tools.read_chars + 700 if name == "read_file" else 3500
        text = prompt_result(result, advice, limit)
        tool_meta = {"denied": denied, "args": args, "tool_wall_ms": elapsed_ms}
        msg = self.sessions.add_message(sid, "tool", text, tool_call_id=call["id"], name=name,
                                        tokens=self._count_for_storage(text, tool_meta), meta=tool_meta)
        if not denied and hasattr(self, "tool_progress"):
            self.tool_progress.record(msg, advice)
        emit({"type": "tool_result", "call_id": call["id"], "name": name, "result": result, "denied": denied,
              "message": msg})
