"""ECU profile: diagnostic definitions of one ECU, independent of the manufacturer."""
import json
from pathlib import Path


def number(value):
    return int(value, 16) if isinstance(value, str) else int(value)


class Profile:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.data = json.loads((self.folder / "profile.json").read_text(encoding="utf-8"))
        self.id = self.data["id"]
        self.variant = self.data["variants"][0]["id"]

    def select(self, variant):
        if variant not in {v["id"] for v in self.data["variants"]}:
            raise ValueError(f"Unknown variant {variant}")
        self.variant = variant

    def items(self, kind):
        return [x for x in self.data.get(kind, []) if x.get("variant") in (None, self.variant)]

    def did(self, did):
        return next((d for d in self.items("dids") if number(d["id"]) == number(did)), None)

    def dtc(self, code):
        return next((d for d in self.items("dtcs") if d.get("wire") is not None and number(d["wire"]) == code), None)


def decode(fields, payload):
    """Splits a payload into fields. `bit` counts from the least significant bit of the field's last byte."""
    out = []
    for f in fields:
        kind, start, bits = f.get("kind", "uint"), f.get("byte", 0), f.get("length")
        row = {"name": f["name"], "unit": f.get("unit") or "", "status": f.get("status", "unknown")}
        if kind in ("ascii", "hex"):
            raw = payload[start:start + bits // 8] if bits else payload[start:]
            row["raw"] = raw.hex(" ").upper()
            row["value"] = raw.split(b"\0")[0].decode("latin-1").strip() if kind == "ascii" else row["raw"]
        else:
            shift = f.get("bit", 0)
            raw = payload[start:start + (bits + shift + 7) // 8]
            if len(raw) * 8 < bits + shift:
                row.update(raw=raw.hex(" ").upper(), value=None, error="Response too short")
                out.append(row)
                continue
            value = (int.from_bytes(raw, f.get("order", "big")) >> shift) & ((1 << bits) - 1)
            if kind == "int" and value >> (bits - 1):
                value -= 1 << bits
            row.update(raw=raw.hex(" ").upper(), integer=value)
            label = (f.get("choices") or {}).get(str(value))
            row["value"] = round(value * f.get("factor", 1) + f.get("offset", 0), 6)
            if label is not None:
                row["label"] = label
        out.append(row)
    return out
