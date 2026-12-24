"""Connects bus, diagnostics, emulator, DBC revisions and sessions. Knows neither HTTP nor the user interface."""
import json
import re
import shutil
import threading
import time
from pathlib import Path

from . import bench
from .bus import MODES, Bus, SlcanAdapter
from .dbc_store import DbcStore
from .diagnostics import Diagnostics
from .emulator import load_script, manual_script
from .findings import Findings
from .loop import LoopRun
from .profile import Profile
from .session import Session, SessionStore
from .sim_ecu import SimAdapter

ROOT = Path(__file__).resolve().parent.parent


class App:
    def __init__(self, workspace=ROOT / "private" / "workspace", profile_dirs=(ROOT / "profiles", ROOT / "private" / "profiles")):
        self.workspace = Path(workspace)
        self.profiles = {p.parent.name: p.parent for d in profile_dirs for p in sorted(Path(d).glob("*/profile.json"))}
        data = {k: json.loads((f / "profile.json").read_text(encoding="utf-8")) for k, f in self.profiles.items()}
        self.names = {k: d["name"] for k, d in data.items()}
        self.fictional = [k for k, d in data.items() if d["transport"].get("status") == "simulated"]
        self.lock = threading.RLock()
        self.bus = self.diag = self.run = self.session = None
        self.agent_allowed = False
        self._screens = 0
        self._bench = threading.Lock()
        self.port, self.bench = None, {}
        self._last = self.workspace / "last_profile.txt"
        last = self._last.read_text(encoding="utf-8").strip() if self._last.exists() else None
        self.picked = False  # True once somebody has chosen a connection
        self.connect("human", last if last in self.profiles else next(iter(self.profiles)))
        self.picked = False

    def connect(self, actor, profile_id, *, port=None, bitrate=None, mode=None):
        """`mode` limits what may be sent (bus.MODES). A real bus only listens unless told otherwise."""
        mode = mode or ("listen" if port else "full")
        if mode not in MODES:
            raise ValueError(f"Access must be one of {', '.join(MODES)}")
        with self.lock:
            if profile_id not in self.profiles:
                raise KeyError(profile_id)
            profile = Profile(self.profiles[profile_id])
            if port and profile_id in self.fictional:
                raise ValueError("This ECU is fictional, its CAN IDs are made up. Choose another profile for a real bus.")
            self._disconnect()
            self.profile = profile
            base = self.workspace / profile_id
            self.dbc = DbcStore(base / "dbc")
            if not self.dbc.history():
                self.dbc.commit((profile.folder / "start.dbc").read_text(encoding="utf-8"), "system", "Starting point from the profile")
            self.runs = base / "runs"
            if not self.runs.exists():
                shutil.copytree(profile.folder / "runs", self.runs, ignore=shutil.ignore_patterns("__pycache__"))
            self.store = SessionStore(base / "sessions")
            self.findings = Findings(base / "findings.jsonl", profile.data.get("findings", []))
            adapter = SlcanAdapter(port, bitrate or profile.data["transport"].get("bitrate", 500_000), listen_only=mode == "listen") if port else SimAdapter(profile)
            self.bus = Bus(adapter, mode)
            self.diag = Diagnostics(self.bus, profile)
            self.agent_allowed = adapter.simulated
            if (port, profile_id) != (self.port, getattr(self, "_connected", None)):
                self.bench = {}
            self.port, self._connected, self.picked = port, profile_id, True
            self._last.parent.mkdir(parents=True, exist_ok=True)
            self._last.write_text(profile_id, encoding="utf-8")
            self.new_session(actor)

    def new_session(self, actor, note=""):
        with self.lock:
            if self.run and self.run.running:
                raise ValueError("A new session cannot start during a run")
            old = self.session
            self.session = Session(self.store.folder, {
                "profile": self.profile.id, "variant": self.profile.variant, "adapter": self.bus.adapter.name,
                "simulated": self.bus.adapter.simulated, "mode": self.bus.mode, "actor": actor, "note": note,
                "dbc_rev": self.dbc.history()[-1]["rev"]})
            self.bus.session = self.session
            if old:
                old.close()
            return self.session.id

    def _disconnect(self):
        if self.run:
            self.run.stop()
            self.run = None
        if self.diag:
            self.diag.close()
        if self.bus:
            self.bus.close()
        if self.session:
            self.session.close()
            self.session = None

    close = _disconnect

    def select_variant(self, actor, variant):
        self.profile.select(variant)
        self.session.event(actor, "variant", id=variant)

    def uds(self, actor, payload, **options):
        self._check_agent(actor)
        return self.diag.request(actor, payload, **options)

    # First contact ------------------------------------------------------------
    def bench_check(self, actor, seconds=5.0, read=True):
        """Listens, then identifies the ECU and reads its fault memory as far as the connection allows. Never writes."""
        if not 0 <= seconds <= 60:
            raise ValueError("Listen between 0 and 60 seconds")
        if self.run and self.run.running:
            raise ValueError("Stop the run first")
        if not self._bench.acquire(blocking=False):
            raise ValueError("A bench check is already running")
        try:
            read = read and self.bus.mode != "listen"
            if read:
                self._check_agent(actor)
            bus, diag, session = self.bus, self.diag, self.session
            report = {"t": time.time(), "mode": bus.mode, "simulated": bus.adapter.simulated, "adapter": bus.adapter.name, "session": session.id,
                      "listen": bench.listen(bus, self.dbc.load()[1], seconds, self.profile.data.get("known_frames", [])), "identify": None, "dtcs": None, "findings": []}
            if bus.adapter.error:
                raise ValueError(bus.adapter.error)
            if read:
                found = report["identify"] = bench.identify(diag, actor)
                if found["variant"]:
                    self.select_variant(actor, found["variant"])
                if found["reachable"]:
                    report["dtcs"] = diag.read_dtcs(actor)
                report["findings"] = self._bench_findings(actor, report)
            if seconds:
                self.bench = self.bench | {"listen": report["listen"] | {"simulated": report["simulated"]}}
            if read:
                self.bench = self.bench | {"read": {k: report[k] for k in ("t", "simulated", "identify", "dtcs", "findings")}}
            session.event(actor, "bench_check", **{k: v for k, v in report.items() if k != "t"})
            return report
        finally:
            self._bench.release()

    def _bench_findings(self, actor, report):
        """Results from real hardware go into the evidence log. Practising on the virtual ECU does not."""
        found, t, dtcs = report["identify"], self.profile.data["transport"], (report["dtcs"] or {}).get("dtcs")
        if report["simulated"] or not found["reachable"]:
            return []
        rows = [("transport.can_ids", f"{t['request_id']}/{t['response_id']}", "The ECU answers UDS requests on this pair of CAN IDs.", "high")]
        if found["variant"]:
            rows.append(("variant", found["variant"], "The identifiers read from the ECU fit exactly this variant.", "high"))
        if dtcs:
            known = sum(d["definition"] != "unknown" for d in dtcs)
            rows.append(("dtc.wire_format", None, f"{known} of {len(dtcs)} trouble codes read are in the catalogue of the variant when the wire bytes are used as key.",
                         "medium" if known == len(dtcs) else "low"))
        old = {(f["topic"], f["value"], f["statement"]) for f in self.findings.list() if f["source"]["kind"] == "measurement"}
        ref = f"Bench check in session {report['session']}, " + ", ".join(a["did"] for a in found["answers"])
        return [self.add_finding(actor, {"topic": topic, "value": value, "statement": text, "confidence": confidence, "source": {"kind": "measurement", "ref": ref}})["id"]
                for topic, value, text, confidence in rows if (topic, value, text) not in old]

    # Evidence log -----------------------------------------------------------
    def add_finding(self, actor, entry):
        """Measurements get the current session as evidence. In the simulation they are marked as such."""
        if (entry.get("source") or {}).get("kind") in ("measurement", "can_log"):
            entry = entry | {"session": entry.get("session") or self.session.id, "simulated": self.bus.adapter.simulated}
        finding = self.findings.add(actor, entry)
        self.session.event(actor, "finding", **{k: finding[k] for k in ("id", "topic", "statement", "value", "source", "confidence")})
        return finding

    def review_finding(self, actor, finding, status, reason):
        out = self.findings.review(actor, finding, status, reason)
        self.session.event(actor, "finding_review", id=finding, status=status, reason=reason)
        return out

    # Run scripts ------------------------------------------------------------
    def _script(self, name):
        if not re.fullmatch(r"[a-z0-9_]{1,60}", name):
            raise ValueError("Script name: lowercase letters, digits and _ only")
        return self.runs / f"{name}.py"

    def scripts(self):
        return [{"name": p.stem, "source": p.read_text(encoding="utf-8")} for p in sorted(self.runs.glob("*.py"))]

    def save_script(self, actor, name, source):
        path = self._script(name)
        compile(source, path.name, "exec")
        if path.exists():
            history = self.runs / "history"
            history.mkdir(exist_ok=True)
            shutil.copy2(path, history / f"{name}_{time.time_ns()}.py")
        path.write_text(source, encoding="utf-8")
        self.session.event(actor, "script_saved", name=name)

    def allow_agent(self, allowed):
        """One approval per connection: afterwards agents may start runs and change signals on the real bus."""
        self.agent_allowed = allowed
        self.session.event("human", "agent_bus_access", allowed=allowed)
        if not allowed and self.run and self.run.running and self.run.actor.startswith("agent"):
            self.run.stop()

    def _check_agent(self, actor):
        if actor.startswith("agent") and not self.agent_allowed:
            raise PermissionError("The human has not enabled agent bus access for this connection")

    def screen(self, change, grace=3.0):
        """Counts open user interfaces. When the last one disappears, manual signals go to idle after a short grace period."""
        with self.lock:
            self._screens += change
        if change < 0 and not self._screens:
            timer = threading.Timer(grace, self._left)
            timer.daemon = True
            timer.start()

    def _left(self):
        with self.lock:
            if not self._screens and self.run and self.run.running:
                self.run.human_left()

    def start_loop(self, actor, name, rev=None, note=""):
        with self.lock:
            if self.run and self.run.running:
                raise ValueError("A run is already active")
            self._check_agent(actor)
            if self.bus.mode != "full":
                raise PermissionError("Runs need a connection with full access")
            rev, db = self.dbc.load(rev)
            script = manual_script(db) if name == "manual" and not self._script(name).exists() else load_script(self._script(name))
            self.new_session(actor, note or f"Run {name}")
            self.run = LoopRun(self.bus, self.diag, self.profile, db, rev, script, actor, note)
            self.run.report["session"] = self.session.id
            self.run.start()
            return self.run.report

    def set_signals(self, actor, values):
        with self.lock:
            if not self.run or not self.run.running:
                raise ValueError("Start manual mode or a run first")
            self._check_agent(actor)
            return self.run.set_signals(actor, values)

    def set_messages(self, actor, sending):
        with self.lock:
            if not self.run or not self.run.running:
                raise ValueError("Start manual mode or a run first")
            self._check_agent(actor)
            return self.run.set_messages(actor, sending)

    def state(self):
        p, t = self.profile, self.profile.data["transport"]
        return {"port": self.port, "picked": self.picked, "bench": self.bench, "profile": p.id, "profile_name": p.data["name"], "profiles": self.names, "fictional": self.fictional, "variant": p.variant,
                "variants": p.data["variants"], "transport": t, "tips": p.data.get("tips", {}), "default_run": p.data.get("default_run"), "adapter": self.bus.adapter.name,
                "simulated": self.bus.adapter.simulated, "mode": self.bus.mode, "adapter_note": self.bus.adapter.note, "adapter_error": self.bus.adapter.error, "agent_allowed": self.agent_allowed, "session": self.session.id,
                "dbc_rev": self.dbc.history()[-1]["rev"], "loop": self.run.report if self.run else None,
                "approvals": [a for a in self.diag.approvals.values()][-20:]}
