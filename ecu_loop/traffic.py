"""Evaluates the messages of a bus with the DBC: which came, how often, between which values. The same for the live bus and for a log."""
from .session import thin

SHOWN = 8       # so many different values of a signal are listed one by one
REMEMBER = 5000  # payloads per message that need no second look


def _reader(signal):
    """Raw value of one signal from the bytes, None if the frame is too short."""
    size, mask = signal.length, (1 << signal.length) - 1
    if signal.byte_order == "little_endian":
        first, end = signal.start, signal.start + size
        raw = lambda data: int.from_bytes(data, "little") >> first & mask if len(data) * 8 >= end else None
    else:
        end = signal.start // 8 * 8 + 7 - signal.start % 8 + size
        raw = lambda data: int.from_bytes(data, "big") >> len(data) * 8 - end & mask if len(data) * 8 >= end else None
    if not signal.is_signed:
        return raw
    half = 1 << size - 1

    def signed(data):
        value = raw(data)
        return value if value is None or value < half else value - 2 * half
    return signed


class Decoder:
    def __init__(self, db):
        self.messages = {}
        for m in db.messages:
            signals = {s.name: (s, _reader(s)) for s in m.signals}
            self.messages[m.frame_id, bool(m.is_extended_frame)] = (m, signals)

    def values(self, can_id, ext, data, only=None):
        """{signal: (raw, physical)} of a frame. Signals of another multiplexer page are left out."""
        _, signals = self.messages.get((can_id, bool(ext)), (None, {}))
        out = {}
        for name, (s, read) in signals.items():
            if only and name not in only:
                continue
            if s.multiplexer_ids and s.multiplexer_signal in signals and signals[s.multiplexer_signal][1](data) not in s.multiplexer_ids:
                continue
            raw = read(data)
            if raw is not None:
                out[name] = (raw, raw * s.scale + s.offset)
        return out


class Traffic:
    """Takes frames in the order of time, a few at a time or a whole log at once. A frame is (t, sender, origin, can_id, ext, data)."""

    def __init__(self, decoder):
        self.decoder, self._messages = decoder, {}

    def add(self, frames):
        for t, sender, origin, can_id, ext, data in frames:
            key = (sender, can_id, bool(ext))
            m = self._messages.get(key)
            if not m:
                m = self._messages[key] = {"count": 0, "first": t, "last": t, "gaps": None, "payloads": set(), "signals": {}}
            elif m["gaps"]:
                gap = t - m["last"]
                m["gaps"] = (min(m["gaps"][0], gap), max(m["gaps"][1], gap))
            else:
                m["gaps"] = (t - m["last"],) * 2
            m.update(count=m["count"] + 1, last=t, data=data, origin=origin)
            if data in m["payloads"]:
                continue
            if len(m["payloads"]) < REMEMBER:
                m["payloads"].add(data)
            for name, (raw, value) in self.decoder.values(can_id, ext, data).items():
                s = m["signals"].get(name)
                if not s:
                    m["signals"][name] = {"min": value, "max": value, "seen": {raw}}
                    continue
                s["min"], s["max"] = min(s["min"], value), max(s["max"], value)
                if len(s["seen"]) <= SHOWN:
                    s["seen"].add(raw)

    def summary(self):
        out = []
        for (sender, can_id, ext), m in sorted(self._messages.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            known = self.decoder.messages.get((can_id, ext))
            out.append({"id": can_id, "ext": ext, "sender": sender, "origin": m["origin"], "name": known[0].name if known else None, "data": bytes(m["data"]).hex(" ").upper(),
                        "count": m["count"], "t": m["last"], "first": m["first"], "payloads": len(m["payloads"]),
                        "period_ms": round((m["last"] - m["first"]) / (m["count"] - 1) * 1000, 1) if m["count"] > 1 else None,
                        "gaps_ms": [round(g * 1000, 1) for g in m["gaps"]] if m["gaps"] else None,
                        "signals": {n: {"min": s["min"], "max": s["max"], "seen": sorted(s["seen"]) if len(s["seen"]) <= SHOWN else None} for n, s in m["signals"].items()}})
        return out


def wanted(decoder, names):
    """{(can_id, ext): {signal, ...}} for names like Message.Signal."""
    by_name, out = {m.name: (key, signals) for key, (m, signals) in decoder.messages.items()}, {}
    for full in names:
        message, _, name = full.partition(".")
        if message not in by_name or name not in by_name[message][1]:
            raise KeyError(f"signal {full}")
        out.setdefault(by_name[message][0], set()).add(name)
    return out


def traces(decoder, frames, names, max_points=1500):
    """Course of the chosen signals, one trace per signal and sender."""
    ids, out = wanted(decoder, names), {}
    for t, sender, _, can_id, ext, data in frames:
        only = ids.get((can_id, bool(ext)))
        if only:
            for name, (_, value) in decoder.values(can_id, ext, data, only).items():
                out.setdefault((f"{decoder.messages[can_id, bool(ext)][0].name}.{name}", sender), []).append((t, value))
    order = {n: i for i, n in enumerate(names)}
    found = []
    for (full, sender), points in sorted(out.items(), key=lambda kv: (order[kv[0][0]], kv[0][1])):
        message, _, name = full.partition(".")
        s = next(sig[name][0] for m, sig in decoder.messages.values() if m.name == message)
        found.append({"name": full, "sender": sender, "unit": s.unit, "choices": {str(int(k) * s.scale + s.offset): str(v) for k, v in (s.choices or {}).items()},
                      "count": len(points), "min": min(p[1] for p in points), "max": max(p[1] for p in points), "points": thin(points, max_points)})
    return found
