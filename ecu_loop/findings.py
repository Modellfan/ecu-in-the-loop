"""Evidence log: every finding keeps its source and confidence, contradictions stay visible.

The log is append-only. A finding is never edited: a review adds a new line that changes its
status and says why. Findings with the same topic but different values are a conflict as long
as more than one of them is still standing.
"""
import json
import threading
import time
from pathlib import Path

SOURCES = ("file", "can_log", "measurement", "web", "dbc", "inference", "person")
CONFIDENCE = ("high", "medium", "low")
STATUS = ("open", "confirmed", "refuted")


def same(a, b):
    return str(a).strip().casefold() == str(b).strip().casefold()


class Findings:
    def __init__(self, path, seeds=()):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._seeds = [self._check(s) | {"id": f"P{i}", "t": s.get("t"), "author": s.get("author", "profile")} for i, s in enumerate(seeds, 1)]

    @staticmethod
    def _check(entry):
        """A finding without a traceable source is rejected."""
        out = {k: entry.get(k) for k in ("topic", "statement", "value", "source", "method", "confidence", "session", "dbc_rev")}
        source = out["source"] or {}
        if not (out["topic"] or "").strip() or not (out["statement"] or "").strip():
            raise ValueError("A finding needs a topic and a statement")
        if source.get("kind") not in SOURCES:
            raise ValueError(f"Source kind must be one of {', '.join(SOURCES)}")
        if not (source.get("ref") or "").strip():
            raise ValueError("A finding needs a source reference: file and position, session, link or measurement")
        if out["confidence"] not in CONFIDENCE:
            raise ValueError(f"Confidence must be one of {', '.join(CONFIDENCE)}")
        out["topic"] = out["topic"].strip()
        out["simulated"] = bool(entry.get("simulated"))
        return out

    def _lines(self):
        return [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines() if x] if self.path.exists() else []

    def _append(self, line):
        with self.path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    def add(self, author, entry):
        with self._lock:
            number = sum(x["kind"] == "finding" for x in self._lines()) + 1
            line = {"kind": "finding", "id": f"F{number}", "t": time.time(), "author": author} | self._check(entry)
            self._append(line)
        return next(f for f in self.list() if f["id"] == line["id"])

    def review(self, author, finding, status, reason, dbc_rev=None):
        if status not in STATUS:
            raise ValueError(f"Status must be one of {', '.join(STATUS)}")
        if not reason.strip():
            raise ValueError("A review needs a reason")
        with self._lock:
            if finding not in {f["id"] for f in self.list()}:
                raise KeyError(f"finding {finding}")
            self._append({"kind": "review", "finding": finding, "t": time.time(), "author": author, "status": status, "reason": reason.strip(), "dbc_rev": dbc_rev})
        return next(f for f in self.list() if f["id"] == finding)

    def list(self):
        lines = self._lines()
        found = [dict(f) | {"status": "open", "reviews": []} for f in [*self._seeds, *(x for x in lines if x["kind"] == "finding")]]
        by_id = {f["id"]: f for f in found}
        for r in (x for x in lines if x["kind"] == "review"):
            if target := by_id.get(r["finding"]):
                target["status"] = r["status"]
                target["reviews"].append({k: r.get(k) for k in ("t", "author", "status", "reason", "dbc_rev")})
        for f in found:
            f.pop("kind", None)
            f["conflicts_with"] = [o["id"] for o in found if o is not f and o["topic"] == f["topic"] and "refuted" not in (o["status"], f["status"])
                                   and None not in (o["value"], f["value"]) and not same(o["value"], f["value"])]
        return found
