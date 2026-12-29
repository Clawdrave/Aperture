"""Bounded diagnostics. Advice never runs, retries or suppresses an action."""
from collections import deque
from difflib import SequenceMatcher
import hashlib
import json


class Progress:
    def __init__(self):
        self.recent = deque(maxlen=12)
        self.observed = {}
        self.warned = set()
        self.last = None

    def observe(self, name, args, result):
        self.last = None
        if name not in {"run_shell", "read_file", "search_files", "list_dir", "git_status", "git_diff"}:
            self.recent.clear()
            return None
        command = str(args.get("command") or json.dumps(args, sort_keys=True, ensure_ascii=False))
        signature = hashlib.sha256(command.encode("utf8", "replace")).digest()
        # Ignore harness clocks. Never treat a repeated command with changed
        # output as an exact duplicate.
        keys = ("stdout", "stderr", "exit_code", "error")
        data = {k:result.get(k) for k in keys} if name == "run_shell" else result
        value = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf8", "replace")).digest()
        fragment = command[:384]
        exact = 1
        similar = 1
        for tool, sig, val, previous in self.recent:
            if name != tool:
                continue
            if signature == sig:
                if value == val:
                    exact += 1
            elif name == "run_shell" and len(fragment) >= 64 and len(previous) >= 64:
                if SequenceMatcher(None, previous, fragment).ratio() >= .88:
                    similar += 1
        self.recent.append((name, signature, value, fragment))
        self.last = (name, signature, value)
        if exact >= 3:
            return (f"Repeated action with identical output {exact} times recently. "
                    "Use the existing result. Check actual progress and take a different next step toward the task.")
        if similar >= 5:
            return (f"{similar} closely related commands recently. If these are exploratory probes, "
                    "finish investigating now and implement or verify the requested change.")
        return None

    def record(self, message, advice):
        if self.last and message.get("id") is not None:
            self.observed[message["id"]] = self.last
            if advice:
                self.warned.add(message["id"])

    def collapse(self, messages):
        """Only collapse adjacent identical single calls observed in this turn.

        No execution is skipped. Preserve changed outputs, nonempty assistant
        prose, parallel groups, denials, steering and unrelated actions.
        """
        if not self.warned:
            return messages, 0
        view = []
        previous = None
        repeats = 0
        omitted = 0
        i = 0
        while i < len(messages):
            a = messages[i]
            calls = a.get("tool_calls") or []
            b = messages[i+1] if i+1 < len(messages) else {}
            key = self.observed.get(b.get("id"))
            if (key is None or a["role"] != "assistant" or a.get("content") or
                    len(calls) != 1 or b.get("role") != "tool" or
                    not calls[0].get("id") or calls[0]["id"] != b.get("tool_call_id")):
                view.append(a)
                previous = None
                i += 1
                continue
            repeats = repeats + 1 if key == previous else 1
            previous = key
            if repeats >= 3:
                # The newest complete pair represents the run. Keep an explicit
                # count, since an identical result does not prove idempotence.
                remove = 2 if repeats == 3 else 1
                del view[-2*remove:]
                omitted += remove
                b = dict(b, tokens=0, content=f"[Aperture: {repeats} consecutive executions returned identical output. Latest result follows.]\n" + b["content"])
            view.extend((a,b))
            i += 2
        return view, omitted


def prompt_result(result, advice=None, limit=3500):
    """Keep shell responses parseable and preserve exit status and error tails."""
    record = dict(result)
    if advice:
        record["aperture_notice"] = advice
    text = json.dumps(record, ensure_ascii=False)
    if len(text) <= limit:
        return text
    if "exit_code" not in record or not any(k in record for k in ("stdout","stderr")):
        return text[:limit] + "…(truncated)"
    record["truncated"] = True
    # Bound serialized size even for control characters and quoted source.
    for key in ("stdout", "stderr"):
        if not isinstance(record.get(key), str):
            continue
        value = record[key]
        record[key + "_chars"] = len(value)
        if len(value) > limit:
            record[key] = value[:limit//2] + "…" + value[-limit//2:]
    while True:
        text = json.dumps(record, ensure_ascii=False)
        if len(text) <= limit:
            return text
        key = max(("stdout", "stderr"), key=lambda k:len(record.get(k) or ""))
        value = record.get(key) or ""
        if len(value) < 32:
            return text[:limit] + "…(truncated)"
        size = max(4, min(len(value) - (len(text)-limit) - 6, len(value)*3//4))
        record[key] = value[:size//2] + "\n…\n" + value[-(size//2):]
