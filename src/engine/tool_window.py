"""Transient, role-preserving windows for long, tool-heavy turns.

Originals stay in SessionStore. The only synthetic content is a compact
receipt in the tool channel, never an instruction or a system message.
"""
import json


def groups(messages):
    """Return whole assistant/response intervals, or fail closed on ambiguous history."""
    spans = []
    i = 0
    while i < len(messages):
        m = messages[i]
        calls = m.get("tool_calls") or []
        if not calls:
            if m["role"] == "tool":
                return []
            i += 1
            continue
        if m["role"] != "assistant":
            return []
        ids = [c.get("id") for c in calls]
        if not all(isinstance(k, str) and k for k in ids) or len(set(ids)) != len(ids):
            return []
        pending = set(ids)
        j = i + 1
        while j < len(messages) and messages[j]["role"] == "tool":
            key = messages[j].get("tool_call_id")
            if key not in pending:
                return []
            pending.remove(key)
            j += 1
        if pending:
            # Leave the pending call and every partial result untouched.
            return spans if j == len(messages) else []
        spans.append((i, j))
        i = j
    return spans


def receipt(call, result):
    fn = call.get("function") or {}
    args = fn.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    if not isinstance(args, dict):
        args = {}
    try:
        data = json.loads(result.get("content") or "")
    except ValueError:
        data = None
    status = "result omitted"
    if (result.get("meta") or {}).get("denied"):
        status = "denied"
    elif isinstance(data, dict):
        if data.get("error"):
            status = "error"
        elif isinstance(data.get("exit_code"), int):
            status = "exit " + str(data["exit_code"])
    # Do not copy arbitrary output or command bodies into the summary.
    target = str(args.get("path") or args.get("command") or "").strip()
    return [str(fn.get("name") or "")[:40], target.partition("\n")[0][:90], status]


def reduced(messages, spans, count, limit=10):
    """Keep original order, steering messages and the newest exchange verbatim."""
    start, end = spans[count-1]
    archived = {i for a, b in spans[:count-1] for i in range(a, b)}
    view = [m for i, m in enumerate(messages[:start]) if i not in archived]
    if limit:
        log = []
        for a, b in reversed(spans[:count]):
            calls = {c["id"]: c for c in messages[a]["tool_calls"]}
            for m in reversed(messages[a+1:b]):
                log.append(receipt(calls[m["tool_call_id"]], m))
                if len(log) == limit:
                    break
            if len(log) == limit:
                break
        view.append(messages[start])
        for i in range(start + 1, end):
            record = {"output_omitted": True}
            if i == end-1:
                record.update(condensed_exchanges=count, recent_actions=log[::-1])
            view.append(dict(messages[i], tokens=0, content=json.dumps(record, ensure_ascii=False)))
    return view + messages[end:]


def fit(engine, sid, session, schemas, messages, budget, emit):
    spans = groups(messages)
    if len(spans) < 2:
        return None
    # Cache a boundary, not any message data. Reconstruct from SQLite every time.
    # Keeping the same prefix while the window fits lets the decoder reuse KV.
    identity = (sid, messages[0].get("id"), session["summary_upto"], budget["n_ctx"])
    old = getattr(engine, "_window_boundary", None)
    def candidate(n, limit):
        view = reduced(messages, spans, n, limit)
        after = engine.budget(session, schemas, view)
        if after["history"] > after["available"]:
            return None
        after["window_groups"] = n
        after["window_saved"] = budget["history"] - after["history"]
        return view, after
    if old and old[0] == identity and old[1] < len(spans):
        found = candidate(old[1], old[2])
        if found:
            return found
    # Evict in blocks so that we do not rebuild the prompt for every tool call.
    # Reserve about 20% for upcoming observations and a small action ledger.
    target = int(budget["available"] * 0.80) - min(600, budget["available"] // 16)
    remaining = budget["history"]
    for n, (a, b) in enumerate(spans[:-1], 1):
        remaining -= sum(engine.message_tokens(m) for m in messages[a:b])
        if remaining > target and n < len(spans)-1:
            continue
        for limit in ((10, 2, 0) if n == len(spans)-1 else (10,)):
            found = candidate(n, limit)
            if found:
                engine._window_boundary = (identity, n, limit)
                engine.tools.forget_reads()
                _, after = found
                emit({"type": "status", "text": f"Condensed {n} completed tool exchanges · "
                      f"{after['window_saved']:,} estimated tokens saved. Full history retained.",
                      "window_groups": n, "window_saved": after["window_saved"],
                      "window_receipt": bool(limit)})
                return found
    return None
