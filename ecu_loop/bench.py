"""First contact with an ECU: listen, then identify it and read its fault memory. Nothing is written.

What this module may send is limited twice: it only asks with services 0x22 and 0x19, and the connection level "read"
refuses everything else on the bus (see bus.py and diagnostics.py).
"""
import time

PAUSE = 0.1  # s between requests


def listen(bus, db, seconds, expected=(), wait=time.sleep):
    """Collects what others send. We send nothing in this time."""
    seen = {}

    def note(frame):
        if frame.dir == "rx":
            seen.setdefault((frame.can_id, frame.ext), []).append(frame.t)
    stop = bus.listen(note)
    try:
        wait(seconds)
    finally:
        stop()
    known = {(int(e["id"], 16), bool(e.get("ext"))): e for e in expected}
    names = {k: e["name"] for k, e in known.items()} | {(m.frame_id, m.is_extended_frame): m.name for m in db.messages}
    messages = [{"id": i, "ext": ext, "name": names.get((i, ext)), "count": len(t),
                 "period_ms": round((t[-1] - t[0]) / (len(t) - 1) * 1000, 1) if len(t) > 1 else None} for (i, ext), t in sorted(seen.items())]
    frames = sum(m["count"] for m in messages)
    hint = None if frames else ("Nothing received. That is no proof of a fault: many ECUs stay silent until they get messages, and an ECU alone on the bus "
                                "needs a partner that acknowledges its frames. Otherwise check supply, ground, CAN high and low, 120 ohm at both ends and the bit rate.")
    return {"seconds": seconds, "frames": frames, "messages": messages, "hint": hint,
            "expected": [e | {"seen": k in seen} for k, e in known.items()]}


def identify(diag, actor):
    """Reads the identifiers the variants differ in. Gives up after the first silence instead of scanning."""
    data = diag.profile.data
    dids = list(dict.fromkeys([d for v in data["variants"] for m in v.get("match", []) for d in m] + data.get("identify", [])))
    answers, values = [], {}
    for did in dids:
        r = diag.read_did(actor, did)
        fields = r.get("fields") or [{}]
        value = fields[0].get("value")  # this one is compared with the variants
        answers.append({"did": did, "name": r.get("name"), "result": r["result"], "value": value if len(fields) == 1 else r["response"][9:], "text": r.get("text"),
                        "fields": [{"name": f["name"], "value": f.get("label", f.get("value"))} for f in fields] if len(fields) > 1 else [], "response": r["response"]})
        if r["result"] == "timeout":
            break
        if r["result"] == "positive":
            values[did] = value
        time.sleep(PAUSE)
    reachable = any(a["result"] != "timeout" for a in answers)
    fits = [v["id"] for v in data["variants"] if any(m and all(values.get(d) == x for d, x in m.items()) for m in v.get("match", []))]
    hint = None
    if not dids:
        hint = "The profile names no identifiers to read."
    elif not reachable:
        t = data["transport"]
        hint = f"No answer to {t['request_id']}. Nothing else was tried. Check supply and wiring, then whether the request ID fits this ECU."
    elif len(fits) != 1:
        hint = "The answers fit no known variant. The variant was left unchanged." if not fits else f"The answers fit several variants: {', '.join(fits)}."
    return {"answers": answers, "reachable": reachable, "variant": fits[0] if len(fits) == 1 else None, "hint": hint}
