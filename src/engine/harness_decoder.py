"""Client for a local llama.cpp server (or any OpenAI-compatible local server).

Only talks to the configured host/port (127.0.0.1 by default). Uses llama.cpp's
extra endpoints when present (/props for the real context size, /tokenize for exact
token counts) and falls back to estimates when they are not.
"""
from __future__ import annotations

import hashlib
import math
import http.client
import json
import os
import socket
import threading
import time
from typing import Any, Dict, Iterator, List, Optional


def estimate_tokens(text: str) -> int:
    """Conservative fallback (~3 characters per token for mixed text/code)."""
    return max(1, (len(text) + 2) // 3)


def _token_records(choice):
    """Copy only measured top candidates. A stream chunk can contain zero or many tokens."""
    probs = choice.get("logprobs")
    if not isinstance(probs, dict):
        return
    delta = choice.get("delta") or {}
    channel = "reasoning" if delta.get("reasoning_content") else "content" if delta.get("content") else "other"

    def candidate(item):
        lp = item.get("logprob")
        raw = item.get("bytes")
        return {"token": str(item.get("token") or ""), "id": item.get("id"),
                "bytes": raw if isinstance(raw, list) else None,
                "logprob": lp if isinstance(lp, (float, int)) and math.isfinite(lp) and -9999 < lp <= 0 else None}

    for item in probs.get("content") or []:
        if isinstance(item, dict):
            yield {"type": "score", "record": {**candidate(item), "channel": channel,
                   **({"attention":item["aperture"]} if isinstance(item.get("aperture"),dict) else {}),
                   "top": [candidate(c) for c in (item.get("top_logprobs") or [])[:5] if isinstance(c, dict)]}}


class DecoderError(RuntimeError):
    pass


class Decoder:
    def __init__(self, host: str, port: int, timeout: float = 600.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._props: Optional[Dict[str, Any]] = None
        self._props_at = 0.0
        self._tok_cache: Dict[str, int] = {}
        self._tok_lock = threading.Lock()
        self._tokenize_ok: Optional[bool] = None
        self._active: Optional[socket.socket] = None
        self._tokenize_retry_at = 0.0

    # ---- small requests -------------------------------------------------
    def connection(self, timeout):
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout)

    def _request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None,
                 timeout: float = 5.0) -> Any:
        conn = self.connection(timeout)
        try:
            data = json.dumps(body).encode("utf-8") if body is not None else None
            headers = {"Content-Type": "application/json"} if data is not None else {}
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            if resp.status != 200:
                raise DecoderError(f"HTTP {resp.status} from {path}: {raw[:200]!r}")
            return json.loads(raw) if raw else {}
        finally:
            conn.close()

    def health(self) -> Dict[str, Any]:
        try:
            data = self._request("GET", "/health", timeout=2.0)
            return {"ok": data.get("status") == "ok", "status": data.get("status", "unknown")}
        except Exception as exc:  # connection refused, 503 while loading, ...
            return {"ok": False, "status": "unavailable", "error": f"{exc.__class__.__name__}: {exc}"[:200]}

    def props(self, refresh: bool = False) -> Dict[str, Any]:
        if self._props is not None and not refresh and time.time() - self._props_at < 30:
            return self._props
        info: Dict[str, Any] = {}
        try:
            data = self._request("GET", "/props", timeout=3.0)
            gen = data.get("default_generation_settings") or {}
            info = {
                "n_ctx": int(gen.get("n_ctx") or data.get("n_ctx") or 0) or None,
                "model_alias": data.get("model_alias"),
                "model_path": data.get("model_path"),
                "total_slots": data.get("total_slots"),
                "build_info": data.get("build_info"),
            }
        except Exception:
            info = {}
        if not info.get("model_alias"):
            try:
                models = self._request("GET", "/v1/models", timeout=3.0)
                first = (models.get("data") or [{}])[0]
                info.setdefault("model_alias", first.get("id"))
            except Exception:
                pass
        self._props, self._props_at = info, time.time()
        return info

    def n_ctx(self, override: int = 0) -> int:
        real = self.props().get("n_ctx")
        if real:
            return min(int(real), int(override)) if override and override > 0 else int(real)
        if override and override > 0:
            return int(override)
        return int(os.environ.get("APERTURE_CONTEXT", "2048"))

    def count_tokens(self, text: str) -> int:
        """Exact count through /tokenize when available, cached by content hash."""
        return self.measure_tokens(text)[0]

    def measure_tokens(self, text: str) -> tuple[int, bool]:
        """Return a count and whether it was measured, including cache hits."""
        if not text:
            return 0, True
        key = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
        with self._tok_lock:
            if key in self._tok_cache:
                return self._tok_cache[key], True
        count = None
        if self._tokenize_ok is not False or time.time() > self._tokenize_retry_at:
            try:
                data = self._request("POST", "/tokenize", {"content": text}, timeout=5.0)
                if not isinstance(data.get("tokens"), list):
                    raise DecoderError("no tokenizer endpoint")
                count = len(data["tokens"])
                self._tokenize_ok = True
            except Exception:
                self._tokenize_ok = False  # server offline or no endpoint: estimate, retry in a minute
                self._tokenize_retry_at = time.time() + 60
        if count is None:
            return estimate_tokens(text), False
        with self._tok_lock:
            if len(self._tok_cache) > 4096:
                self._tok_cache.clear()
            self._tok_cache[key] = count
        return count, True

    # ---- generation ------------------------------------------------------
    def stream(self, payload: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
        """Yield {'type': 'content'|'reasoning', 'text'} deltas, then one {'type': 'done', ...}.

        Closing the generator closes the HTTP connection, which makes llama.cpp stop
        generating. Servers that ignore "stream" and return plain JSON also work.
        """
        body = dict(payload)
        body["stream"] = True
        body.setdefault("cache_prompt", True)  # llama.cpp: reuse the KV cache for the shared prefix
        conn = self.connection(self.timeout)
        try:
            try:
                conn.connect()
                # Keep the raw socket: http.client drops conn.sock for connection-close responses.
                self._active = conn.sock
                conn.request("POST", "/v1/completions" if "prompt" in body else "/v1/chat/completions", body=json.dumps(body).encode("utf-8"),
                             headers={"Content-Type": "application/json", "Accept": "text/event-stream"})
                resp = conn.getresponse()
            except (OSError, http.client.HTTPException) as exc:
                raise DecoderError(f"The language model at {self.host}:{self.port} is not reachable "
                                   f"({exc.__class__.__name__}). Is llama-server running?") from exc
            if resp.status != 200:
                raw = resp.read()[:400].decode("utf-8", "replace")
                hint = ""
                if "context" in raw.lower() and ("exceed" in raw.lower() or "size" in raw.lower()):
                    hint = " The prompt is larger than the model's context window."
                raise DecoderError(f"The model server returned HTTP {resp.status}: {raw}{hint}")

            ctype = (resp.getheader("Content-Type") or "").lower()
            if "text/event-stream" not in ctype:
                data = json.loads(resp.read() or b"{}")
                yield from self._from_full_response(data)
                return

            tool_calls: Dict[int, Dict[str, Any]] = {}
            finish_reason = None
            timings: Dict[str, Any] = {}
            usage: Dict[str, Any] = {}
            after=None
            while True:
                line = resp.readline()
                if not line:
                    break
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == b"[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except ValueError:
                    continue
                if chunk.get("error"):
                    raise DecoderError(str(chunk["error"].get("message") if isinstance(chunk["error"], dict) else chunk["error"]))
                if getattr(self,"deferred",False) and "aperture_after" in chunk:after=chunk["aperture_after"]
                if chunk.get("timings"):
                    timings = chunk["timings"]
                if chunk.get("usage"):
                    usage = chunk["usage"]
                for choice in chunk.get("choices") or []:
                    if body.get("logprobs"):
                        yield from _token_records(choice)
                    if "prompt" in body and choice.get("text"):
                        yield {"type":"content","text":choice["text"]}
                    delta = choice.get("delta") or {}
                    if delta.get("reasoning_content"):
                        yield {"type": "reasoning", "text": delta["reasoning_content"]}
                    if delta.get("content"):
                        yield {"type": "content", "text": delta["content"]}
                    for tc in delta.get("tool_calls") or []:
                        slot = tool_calls.setdefault(int(tc.get("index", 0)),
                                                     {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]
                    if choice.get("finish_reason"):
                        finish_reason = choice["finish_reason"]
            calls = [tool_calls[i] for i in sorted(tool_calls)]
            for i, call in enumerate(calls):
                call["id"] = call["id"] or f"call_{i + 1}"
            yield {"type": "done", "finish_reason": finish_reason, "tool_calls": calls,
                   "timings": timings, "usage": usage, "snapshot":after}
        finally:
            self._active = None
            conn.close()

    def abort(self) -> None:
        """Stop the reply in progress: closing the socket makes llama.cpp cancel the task."""
        sock = self._active
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    @staticmethod
    def _from_full_response(data: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
        choice = (data.get("choices") or [{}])[0]
        yield from _token_records(choice)
        msg = choice.get("message") or {}
        if msg.get("reasoning_content"):
            yield {"type": "reasoning", "text": msg["reasoning_content"]}
        if msg.get("content"):
            yield {"type": "content", "text": msg["content"]}
        calls = msg.get("tool_calls") or []
        for i, call in enumerate(calls):
            call.setdefault("id", f"call_{i + 1}")
            call.setdefault("type", "function")
        yield {"type": "done", "finish_reason": choice.get("finish_reason"), "tool_calls": calls,
               "timings": data.get("timings") or {}, "usage": data.get("usage") or {}}

    def complete(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Non-streaming helper (used for summaries). Returns {'content', 'reasoning', ...}."""
        content: List[str] = []
        reasoning: List[str] = []
        final: Dict[str, Any] = {}
        for ev in self.stream(payload):
            if ev["type"] == "content":
                content.append(ev["text"])
            elif ev["type"] == "reasoning":
                reasoning.append(ev["text"])
            elif ev["type"] == "done":
                final = ev
        final["content"] = "".join(content)
        final["reasoning"] = "".join(reasoning)
        return final
