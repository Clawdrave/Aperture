"""Keep the decoder's processed prompt for a chat on disk, so reopening it does not read everything again.

A file holds the decoder state of one chat for one exact model and runtime. It is
only a cache: any failure falls back to reading the prompt normally.
"""
import hashlib
import re
import shutil
import threading
import time

GIB = 1024 ** 3
MAX_BYTES = 12 * GIB
MIN_FREE = 10 * GIB          # never fill the drive for a cache
WORTH_SECONDS = 3.0          # rereading faster than this is not worth the disk writes
IDLE_SECONDS = 20.0          # save once a chat has been quiet this long, so a crash loses little
GROWTH = 1.15                # until then an older file still covers most of the prompt
ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


class PromptStore:
    def __init__(self, folder, decoder, enabled):
        self.folder, self.decoder, self.enabled = folder, decoder, enabled
        self.lock = threading.RLock()
        self.saved = {}      # file name -> tokens it covers, when known
        self.detach()
        for stale in folder.glob("*.tmp"):
            stale.unlink(missing_ok=True)

    # ---- decoder lifetime ------------------------------------------------
    def attach(self, *identity, size=None):
        with self.lock:
            self.identity = hashlib.sha256(repr(identity).encode()).hexdigest()[:16]
            self.size = size            # tokens -> bytes, when known
            self.owner, self.tokens, self.rate, self.quiet_since = None, 0, 0.0, None

    def detach(self):
        with self.lock:
            self.identity = self.owner = None
            self.tokens, self.rate, self.size, self.quiet_since = 0, 0.0, None, None

    def path(self, sid):
        return self.folder / f"{sid}.{self.identity}.kv"

    # ---- one chat --------------------------------------------------------
    def enter(self, sid):
        """Before a turn. Save the chat being left and restore this one. Returns restored tokens."""
        with self.lock:
            self.quiet_since = None
            if not self.identity or (sid and sid == self.owner):
                return 0
            self.save()
            self.owner = None
            if not sid or not ID.match(sid) or not self.enabled():
                return 0
            path = self.path(sid)
            if not path.is_file():
                return 0
            try:
                result = self.decoder._request("POST", "/slots/0?action=restore", {"filename": path.name}, timeout=120)
                path.touch()
                self.saved[path.name] = int(result.get("n_restored") or 0)
                return self.saved[path.name]
            except Exception:
                path.unlink(missing_ok=True)
                return 0

    def leave(self, sid, stats, totals):
        """After a turn. The decoder now holds this chat."""
        with self.lock:
            self.owner = sid if sid and ID.match(sid) else None
            self.quiet_since = time.monotonic()
            self.tokens = int(stats.get("prompt_tokens_total") or 0) + int(stats.get("completion_tokens") or 0)
            # Short continuations say little about how fast a long prompt is read.
            if (totals.get("prompt_tokens_read") or 0) >= 256 and totals.get("prompt_read_rate"):
                self.rate = float(totals["prompt_read_rate"])

    def idle(self):
        """Called regularly. Saves a quiet chat once. A new turn waits for the save to finish."""
        with self.lock:
            if self.quiet_since is None or time.monotonic() - self.quiet_since < IDLE_SECONDS:
                return False
            self.quiet_since = None
            return self.save()

    def displaced(self):
        """Something other than a chat used the decoder."""
        with self.lock:
            self.owner = self.quiet_since = None

    def save(self):
        with self.lock:
            sid, tokens = self.owner, self.tokens
            if not sid or not self.identity or not self.enabled() or not self.rate:
                return False
            if tokens / self.rate < WORTH_SECONDS:
                return False
            path = self.path(sid)
            covered = self.saved.get(path.name, 0)
            estimate = self.size(tokens) if self.size else 0
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                if path.is_file() and covered <= tokens <= covered * GROWTH:
                    return False
                if estimate > MAX_BYTES or shutil.disk_usage(self.folder).free - estimate < MIN_FREE:
                    return False
                temp = path.with_suffix(".tmp")
                try:
                    result = self.decoder._request("POST", "/slots/0?action=save", {"filename": temp.name}, timeout=120)
                    if not result.get("n_saved"):
                        return False
                    temp.replace(path)
                    self.saved[path.name] = int(result["n_saved"])
                finally:
                    temp.unlink(missing_ok=True)
                self.prune()
                return True
            except Exception:
                return False

    # ---- housekeeping ----------------------------------------------------
    def files(self):
        return sorted(self.folder.glob("*.kv"), key=lambda path: path.stat().st_mtime, reverse=True)

    def prune(self):
        total = 0
        for path in self.files():
            total += path.stat().st_size
            if total > MAX_BYTES:
                path.unlink(missing_ok=True)

    def forget(self, sid):
        with self.lock:
            if self.owner == sid:
                self.owner = None
            if ID.match(sid or ""):
                for path in self.folder.glob(f"{sid}.*.kv"):
                    path.unlink(missing_ok=True)

    def clear(self):
        with self.lock:
            for path in self.files():
                path.unlink(missing_ok=True)
