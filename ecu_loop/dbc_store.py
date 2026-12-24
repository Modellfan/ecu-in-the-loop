"""DBC revisions, append-only: restoring an old one also creates a new revision."""
import difflib
import hashlib
import json
import threading
import time
from pathlib import Path

import cantools


def low(s):
    """Lowest physical value: the DBC minimum, or what the bits can hold if the DBC gives no range."""
    return s.minimum if (s.maximum or 0) > (s.minimum or 0) and s.minimum is not None else raw_range(s)[0]


def high(s):
    return s.maximum if (s.maximum or 0) > (s.minimum or 0) else raw_range(s)[1]


def raw_range(s):
    """Physical limits of the raw bits, independent of the range stated in the DBC."""
    raw = (-(1 << s.length - 1), (1 << s.length - 1) - 1) if s.is_signed else (0, (1 << s.length) - 1)
    return sorted(r * s.scale + s.offset for r in raw)


class DbcStore:
    def __init__(self, folder, node=None):
        """`node`: name of the ECU among the senders. Its own messages are only shown, never sent by the generated script."""
        self.node = node
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._log = self.folder / "revisions.json"
        self._lock = threading.Lock()

    def history(self):
        return json.loads(self._log.read_text(encoding="utf-8")) if self._log.exists() else []

    def text(self, rev):
        entry = next((r for r in self.history() if r["rev"] == rev), None)
        if not entry:
            raise KeyError(f"DBC revision {rev}")
        raw = (self.folder / entry["file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError(f"DBC revision {rev} was modified after it was saved")
        return raw.decode("utf-8")

    def commit(self, text, author, message, *, base=None, restored_from=None):
        """Creates a revision. `base` protects against overwriting someone else's change."""
        if not message.strip():
            raise ValueError("A revision needs a reason")
        cantools.database.load_string(text, "dbc")
        with self._lock:
            history = self.history()
            head = history[-1]["rev"] if history else 0
            if base is not None and base != head:
                raise ValueError(f"Current revision is {head}, but you edited {base}")
            raw = text.replace("\r\n", "\n").encode("utf-8")
            entry = {"rev": head + 1, "parent": head or None, "t": time.time(), "author": author, "message": message.strip(),
                     "restored_from": restored_from, "file": f"rev_{head + 1:04d}.dbc", "sha256": hashlib.sha256(raw).hexdigest()}
            (self.folder / entry["file"]).write_bytes(raw)
            temp = self._log.with_suffix(".tmp")
            temp.write_text(json.dumps([*history, entry], ensure_ascii=False, indent=1), encoding="utf-8")
            temp.replace(self._log)
            return entry

    def restore(self, rev, author):
        return self.commit(self.text(rev), author, f"Restore revision {rev}", restored_from=rev)

    def diff(self, old, new):
        return "\n".join(difflib.unified_diff(self.text(old).splitlines(), self.text(new).splitlines(),
                                              f"revision {old}", f"revision {new}", lineterm="", n=1))

    def load(self, rev=None):
        history = self.history()
        rev = rev or history[-1]["rev"]
        return rev, cantools.database.load_string(self.text(rev), "dbc")

    def describe(self, rev=None):
        rev, db = self.load(rev)
        return {"rev": rev, "messages": [
            {"name": m.name, "id": m.frame_id, "ext": m.is_extended_frame, "length": m.length, "cycle_ms": m.cycle_time, "comment": m.comment,
             "from_ecu": bool(self.node) and self.node in m.senders,
             "signals": [{"name": s.name, "start": s.start, "length": s.length, "order": s.byte_order, "signed": s.is_signed,
                          "factor": s.scale, "min": low(s), "max": high(s), "offset": s.offset, "unit": s.unit, "comment": s.comment,
                          "mux": [s.multiplexer_signal, list(s.multiplexer_ids)] if s.multiplexer_ids else None,
                          "choices": {str(k): str(v) for k, v in (s.choices or {}).items()}} for s in m.signals]}
            for m in db.messages]}
