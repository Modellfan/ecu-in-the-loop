"""One log = one SQLite file with raw frames, UDS traffic, signals and events. A log belongs to a run or to work by hand."""
import csv
import io
import json
import queue
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

from .instruments import evaluate, spectrum

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE frames(n INTEGER PRIMARY KEY, t REAL, dir TEXT, sender TEXT, origin TEXT, can_id INTEGER, ext INTEGER, data BLOB);
CREATE TABLE uds(n INTEGER PRIMARY KEY, t REAL, actor TEXT, request TEXT, response TEXT, ms REAL, result TEXT);
CREATE TABLE events(n INTEGER PRIMARY KEY, t REAL, actor TEXT, kind TEXT, detail TEXT);
CREATE TABLE samples(n INTEGER PRIMARY KEY, t REAL, source TEXT, name TEXT, value REAL);
CREATE INDEX frames_id ON frames(can_id, t);
CREATE INDEX samples_name ON samples(name, t);
"""
COLUMNS = {"frames": "t,dir,sender,origin,can_id,ext,data", "uds": "t,actor,request,response,ms,result",
           "events": "t,actor,kind,detail", "samples": "t,source,name,value"}


_reserved = set()  # paths of logs that have an ID but no file yet


class Session:
    """Writes from its own thread so that the bus cycle never waits for the disk. The file appears with the first entry."""

    def __init__(self, folder, meta):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.t0 = time.time()
        base = datetime.fromtimestamp(self.t0).strftime("%Y%m%d-%H%M%S")
        self.id = next(i for i in (base, *(f"{base}-{k}" for k in range(2, 100))) if not (folder / f"{i}.sqlite").exists() and folder / f"{i}.sqlite" not in _reserved)
        self.path = folder / f"{self.id}.sqlite"
        _reserved.add(self.path)
        self.meta = meta
        self._queue = queue.Queue()
        self._lock, self._thread = threading.Lock(), None

    def _create(self):
        db = sqlite3.connect(self.path)
        with db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.executemany("INSERT INTO meta VALUES(?,?)", [(k, json.dumps(v, ensure_ascii=False)) for k, v in
                                                            (self.meta | {"started": time.time()}).items()])
        db.close()
        self._thread = threading.Thread(target=self._write, daemon=True)
        self._thread.start()

    def _put(self, item):
        if not self._thread:
            with self._lock:
                if not self._thread:
                    self._create()
        self._queue.put(item)

    def _write(self):
        db = sqlite3.connect(self.path)
        stop = False
        while not stop:
            batch = [self._queue.get()]
            time.sleep(0.05)
            while not self._queue.empty():
                batch.append(self._queue.get_nowait())
            with db:
                for item in batch:
                    if item is None:
                        stop = True
                    elif isinstance(item, threading.Event):
                        pass
                    else:
                        table, row = item
                        db.execute(f"INSERT INTO {table}({COLUMNS[table]}) VALUES({','.join('?' * len(row))})", row)
            for item in batch:
                if isinstance(item, threading.Event):
                    item.set()
        db.close()

    def frame(self, t, direction, sender, origin, can_id, ext, data):
        if direction == "rx" and not self._thread:
            return  # an ECU that talks on its own does not open a log, somebody has to do something first
        self._put(("frames", (t, direction, sender, origin, can_id, int(ext), bytes(data))))

    def uds(self, t, actor, request, response, ms, result):
        self._put(("uds", (t, actor, request, response, ms, json.dumps(result, ensure_ascii=False))))

    def event(self, actor, kind, /, **detail):
        self._put(("events", (time.time(), actor, kind, json.dumps(detail, ensure_ascii=False))))

    def sample(self, source, name, value, t=None):
        self._put(("samples", (t or time.time(), source, name, float(value))))

    @property
    def opened(self):
        return self._thread is not None

    def flush(self):
        if not self._thread:
            return
        done = threading.Event()
        self._queue.put(done)
        done.wait(5)

    def close(self):
        _reserved.discard(self.path)
        if not self._thread:
            return
        self._queue.put(None)
        self._thread.join(5)


class SessionStore:
    def __init__(self, folder):
        self.folder = Path(folder)

    def _open(self, session_id):
        if not re.fullmatch(r"\d{8}-\d{6}(-\d+)?", session_id):
            raise ValueError("Invalid session ID")
        path = self.folder / f"{session_id}.sqlite"
        if not path.exists():
            raise KeyError(session_id)
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=1")
        return db

    def next_number(self):
        """Runs of a project are numbered 1, 2, 3 …"""
        path = self.folder / "last_run.txt"
        number = int(path.read_text()) + 1 if path.exists() else 1
        self.folder.mkdir(parents=True, exist_ok=True)
        path.write_text(str(number))
        return number

    def list(self):
        return [self.info(p.stem) for p in sorted(self.folder.glob("*.sqlite"), reverse=True)]

    def info(self, session_id):
        db = self._open(session_id)
        try:
            meta = {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM meta")}
            counts = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in COLUMNS}
            end = db.execute("SELECT MAX(t) FROM (SELECT MAX(t) t FROM frames UNION SELECT MAX(t) FROM events)").fetchone()[0]
            senders = {r[0]: r[1] for r in db.execute("SELECT sender, COUNT(*) FROM frames GROUP BY sender")}
            events = {k: json.loads(d) for k, d in db.execute("SELECT kind, detail FROM events WHERE kind IN ('run_start','run_end') ORDER BY n")}
            readings = [json.loads(d) for (d,) in db.execute("SELECT detail FROM events WHERE kind='reading' ORDER BY n")]
            by_hand = db.execute("SELECT COUNT(*) FROM uds WHERE actor='human'").fetchone()[0]
            return {"id": session_id, "kind": "run" if "run_start" in events else "hand", "number": meta.get("number"), "start": events.get("run_start"),
                    "end": events.get("run_end"), "readings": readings, "by_hand": by_hand, "meta": meta, "counts": counts, "senders": senders,
                    "duration_s": round((end or meta["started"]) - meta["started"], 1)}
        finally:
            db.close()

    def rows(self, session_id, table, *, limit=500, offset=0, sender=None, can_id=None):
        if table not in COLUMNS:
            raise ValueError("Unknown table")
        where, args = [], []
        if table == "frames" and sender:
            where.append("sender=?"), args.append(sender)
        if table == "frames" and can_id is not None:
            where.append("can_id=?"), args.append(can_id)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        db = self._open(session_id)
        try:
            rows = db.execute(f"SELECT * FROM {table} {clause} ORDER BY n LIMIT ? OFFSET ?", (*args, min(limit, 5000), offset))
            return [self._row(table, r) for r in rows]
        finally:
            db.close()

    def frames(self, session_id, after=0.0, ids=None):
        """All frames after a point in time as (t, sender, origin, can_id, ext, data), one by one."""
        db = self._open(session_id)
        try:
            db.row_factory = None
            where = f" AND can_id IN ({','.join('?' * len(ids))})" if ids else ""
            yield from db.execute(f"SELECT t,sender,origin,can_id,ext,data FROM frames WHERE t>?{where} ORDER BY n", (after, *(ids or ())))
        finally:
            db.close()

    @staticmethod
    def _row(table, row):
        out = dict(row)
        if table == "frames":
            out["data"] = out["data"].hex(" ").upper()
        for key in ("result", "detail"):
            if key in out:
                out[key] = json.loads(out[key])
        return out

    def series(self, session_id, names=None, max_points=1500):
        """Signal traces for the chart, thinned to the minimum and maximum of each section."""
        db = self._open(session_id)
        try:
            data = {}
            for t, source, name, value in db.execute("SELECT t,source,name,value FROM samples ORDER BY t"):
                if not names or name in names:
                    data.setdefault(f"{name} · {source}", []).append((t, value))
        finally:
            db.close()
        return {k: thin(v, max_points) for k, v in data.items()}

    def recording(self, session_id):
        self._open(session_id).close()
        path = self.folder / f"{session_id}.wav"
        if not path.exists():
            raise KeyError(f"sound of {session_id}")
        return path

    def sound(self, session_id):
        """Evaluation of the microphone, None if it did not record."""
        db = self._open(session_id)
        try:
            data = {}
            for t, source, name, value in db.execute("SELECT t,source,name,value FROM samples WHERE source IN ('sent','microphone') ORDER BY t"):
                data.setdefault((source, name), []).append((t, value))
            notes = [json.loads(d) for (d,) in db.execute("SELECT detail FROM events WHERE kind='sound_recording' ORDER BY n")]
            started = db.execute("SELECT MIN(t) FROM events WHERE kind='run_start'").fetchone()[0]
            simulated = db.execute("SELECT value FROM meta WHERE key='simulated'").fetchone()
        finally:
            db.close()
        result = evaluate(data, notes, started)
        return result and result | {"session": session_id, "simulated": bool(simulated and json.loads(simulated[0])),
                                    "audio": str(self.folder / f"{session_id}.wav") if (self.folder / f"{session_id}.wav").exists() else None}

    def spectrum(self, session_id, at, count=8):
        """`at` in seconds of the run, like all times in the evaluation."""
        path, report = self.recording(session_id), self.sound(session_id)
        offset = report["recording_starts_s"] if report else 0
        return spectrum(path, at - offset, count) | {"at_s": at}

    def export_csv(self, session_id, table):
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";")
        writer.writerow(["n", *COLUMNS[table].split(",")])
        offset = 0
        while rows := self.rows(session_id, table, limit=5000, offset=offset):
            for r in rows:
                writer.writerow([json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for v in r.values()])
            offset += len(rows)
        return out.getvalue()


def thin(points, limit):
    if len(points) <= limit:
        return points
    step = -(-len(points) // (limit // 2))
    out = []
    for i in range(0, len(points), step):
        part = points[i:i + step]
        out += sorted({min(part, key=lambda p: p[1]), max(part, key=lambda p: p[1])})
    return out
