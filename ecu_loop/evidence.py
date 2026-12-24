"""Links the evidence log to the DBC: where a message or signal comes from and how it was checked.

A finding belongs to a message if its topic names the message or its ID, for example message.0x0A8.layout, crc.Motor_12 or signal.Motor_12.MO_Drehzahl_01.layout.
What remains of the topic is the aspect (name, layout, cycle_ms, crc, comment ...). A message is as good as the weaker one of its name and its layout.
"""
import re

LEVELS = ("conflict", "candidate", "source", "verified")  # from worst to best


def level(findings):
    """verified: confirmed by a review, or measured on real hardware with high confidence. source: stated by a file or DBC. Simulated results never count."""
    valid = [f for f in findings if f["status"] != "refuted" and not f["stale"] and not f["simulated"]]
    if any(f["conflicts_with"] for f in valid):
        return "conflict"
    if any(f["status"] == "confirmed" or f["source"]["kind"] in ("measurement", "can_log") and f["confidence"] == "high" for f in valid):
        return "verified"
    if any(f["source"]["kind"] in ("file", "dbc") and f["confidence"] != "low" for f in valid):
        return "source"
    return "candidate"


def worst(*levels):
    return min(levels, key=LEVELS.index)


def shape(message, signal=None):
    """What a check was about. If it differs in the shown revision, the check no longer counts."""
    if not message:
        return None
    signals = {s["name"]: {k: s[k] for k in ("start", "length", "order", "signed", "factor", "offset")} for s in message["signals"]}
    return signals.get(signal) if signal else (message["length"], signals)


def evidence(messages, findings, revision):
    """`revision(rev)` returns the messages of an older DBC revision, or None if it does not exist."""
    names, out = {m["name"].casefold() for m in messages}, []
    for m in messages:
        keys = {m["name"].casefold(), f"0x{m['id']:03x}"}
        about, signals, mentions = {}, {}, []
        by_name = {s["name"].casefold(): s["name"] for s in m["signals"]}
        for f in findings:
            tokens = f["topic"].split(".")
            low = [t.casefold() for t in tokens]
            signal = next((by_name[t] for t in low if t in by_name), None)
            named = bool(keys & set(low))
            if not named and (signal is None or names & set(low)):
                if re.search(rf"\b{re.escape(m['name'])}\b", f["statement"]):
                    mentions.append(f | {"stale": False})
                continue
            aspect = " ".join(t for t, k in zip(tokens, low) if k not in keys | {"message", "signal"} and k not in by_name) or "general"
            rev = next((r["dbc_rev"] for r in reversed(f["reviews"]) if r.get("dbc_rev")), f.get("dbc_rev"))
            old = revision(rev) if rev and (signal or aspect in ("name", "layout")) else None
            before = next((o for o in old or [] if (o["id"], o["ext"]) == (m["id"], m["ext"])), None)
            stale = bool(old) and (not before or before["name"] != m["name"] if aspect == "name" and not signal else shape(before, signal) != shape(m, signal))
            (signals.setdefault(signal, {}) if signal else about).setdefault(aspect, []).append(f | {"stale": stale})
        rate = lambda group: {a: {"level": None if a == "comment" else level(l), "findings": l} for a, l in group.items()}
        about, signals = rate(about), {s: rate(g) for s, g in signals.items()}
        of = lambda group, aspect, default="candidate": group[aspect]["level"] if aspect in group else default
        layout = of(about, "layout")
        rated = {s["name"]: "conflict" if any(a["level"] == "conflict" for a in signals.get(s["name"], {}).values()) else of(signals.get(s["name"], {}), "layout", layout)
                 for s in m["signals"]}
        out.append({"id": m["id"], "ext": m["ext"], "name": m["name"], "level": worst(of(about, "name"), layout), "about": about,
                    "signals": {n: {"level": l, "about": signals.get(n, {})} for n, l in rated.items()}, "mentions": mentions})
    return out
