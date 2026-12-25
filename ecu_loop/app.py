"""Connects project, bus, diagnostics, emulator, DBC revisions and logs. Knows neither HTTP nor the user interface."""
import json
import re
import shutil
import threading
import time
import types
from pathlib import Path

from . import bench
from .diag_script import IDENTIFY, STANDARD, writes
from .bus import MODES, Bus, SlcanAdapter
from .dbc_store import DbcStore
from .diagnostics import Diagnostics
from .traffic import Decoder, Traffic, traces, wanted
from .emulator import SILENT, load_script, manual_script, parse_script, preview
from .evidence import evidence
from .findings import Findings
from .instruments import Microphone
from .loop import LoopRun
from .profile import Profile
from .session import Session, SessionStore
from .sim_ecu import SimAdapter

ROOT = Path(__file__).resolve().parent.parent
KINDS = ("emulation", "scenario", "diagnostic")  # what a run is made of
BUILTIN = {("diagnostic", "standard"): STANDARD, ("diagnostic", "identify"): IDENTIFY}
START = {"emulation": "silent", "scenario": None, "diagnostic": "identify", "port": None}  # a new project starts by asking who the ECU is


class App:
    def __init__(self, workspace=ROOT / "private" / "workspace", profile_dirs=(ROOT / "profiles", ROOT / "private" / "profiles")):
        self.workspace = Path(workspace)
        self.profiles = {p.parent.name: p.parent for d in profile_dirs for p in sorted(Path(d).glob("*/profile.json"))}
        data = {k: json.loads((f / "profile.json").read_text(encoding="utf-8")) for k, f in self.profiles.items()}
        self.names = {k: d["name"] for k, d in data.items()}
        self.fictional = [k for k, d in data.items() if d["transport"].get("status") == "simulated"]
        self.lock, self._logs = threading.RLock(), threading.Lock()
        self.bus = self.diag = self.run = self.session = None
        self.microphone = Microphone()
        self.agent_allowed = False
        self._traffic, self._traffic_lock = None, threading.Lock()
        self._screens = 0
        self._bench = threading.Lock()
        self.port, self.bench = None, {}
        self.answers = {}
        self._last = self.workspace / "last_profile.txt"
        last = self._last.read_text(encoding="utf-8").strip() if self._last.exists() else None
        self.projects = {k: {"name": n, "profile": k} for k, n in self.names.items()}
        for f in sorted(self.workspace.glob("*/project.json")):
            p = json.loads(f.read_text(encoding="utf-8"))
            if p["profile"] in self.profiles:
                self.projects[f.parent.name] = p
        self.picked = False  # True once somebody has chosen a connection
        self.connect("human", last if last in self.projects else next(iter(self.projects)), remember=False)
        self.picked = False

    # Projects ---------------------------------------------------------------
    @property
    def setup(self):
        """What the next run uses, and the interface the project was last used with."""
        saved = self.projects[self.project].get("setup", {})
        return START | {k: v for k, v in saved.items() if k in START}

    def preview(self):
        """What the chosen scripts will do. A script with an error says so instead of blocking the page."""
        rev, db = self.dbc.load()
        out = {}
        for kind in KINDS:
            if name := self.setup[kind]:
                try:
                    out[kind] = preview(kind, self._load(kind, name, db), db)
                except Exception as exc:
                    out[kind] = {"name": name, "error": f"{type(exc).__name__}: {exc}"}
        return out | {"messages": len(db.messages)}

    def _save_project(self, project, **setup):
        p = self.projects[project]
        p["setup"] = p.get("setup", {}) | setup
        path = self.workspace / project / "project.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")

    def configure(self, actor, **setup):
        for kind in KINDS:
            if setup.get(kind):
                self._load(kind, setup[kind], self.dbc.load()[1])
        if "emulation" in setup and not setup["emulation"]:
            raise ValueError("A run needs an emulation script")
        self._save_project(self.project, **setup)

    def create_project(self, actor, name, profile_id):
        name = name.strip()
        key = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40]
        if not key:
            raise ValueError("The project needs a name with letters or digits")
        if profile_id not in self.profiles:
            raise KeyError(profile_id)
        if key in self.projects or (self.workspace / key).exists():
            raise ValueError("A project with this name already exists")
        self.projects[key] = {"name": name, "profile": profile_id}
        self._save_project(key)
        return key

    def connect(self, actor, project, *, port=None, bitrate=None, mode=None, remember=True):
        """`mode` limits what may be sent (bus.MODES). A real bus only listens unless told otherwise.

        `remember`: this interface becomes the one of the project. Opening a project never touches its real bus by itself.
        """
        mode = mode or ("listen" if port else "full")
        if mode not in MODES:
            raise ValueError(f"Access must be one of {', '.join(MODES)}")
        with self.lock:
            if project not in self.projects:
                raise KeyError(project)
            profile_id = self.projects[project]["profile"]
            profile = Profile(self.profiles[profile_id])
            if port and profile_id in self.fictional:
                raise ValueError("This ECU is fictional, its CAN IDs are made up. Choose another profile for a real bus.")
            self._disconnect()
            if project != getattr(self, "project", None):
                self.answers = {}
            self.profile, self.project = profile, project
            base = self.workspace / project
            self.dbc = DbcStore(base / "dbc", profile.data.get("node"))
            if not self.dbc.history():
                self.dbc.commit((profile.folder / "start.dbc").read_text(encoding="utf-8"), "system", "Starting point from the profile")
            self._scripts = base / "scripts"
            if not self._scripts.exists():
                old = base / "runs"  # versions before scenarios: one folder with emulation scripts
                if old.exists():
                    shutil.copytree(old, self._scripts / "emulation", ignore=shutil.ignore_patterns("__pycache__"))
            # scripts that came with the ECU definitions later are added, existing ones stay as they are
            for path in sorted((profile.folder / "scripts").glob("*/*.py")):
                target = self._scripts / path.parent.name / path.name
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)
            self.store = SessionStore(base / "sessions")
            self.findings = Findings(base / "findings.jsonl", profile.data.get("findings", []))
            try:
                adapter = SlcanAdapter(port, bitrate or profile.data["transport"].get("bitrate", 500_000), listen_only=mode == "listen") if port else SimAdapter(profile)
            except Exception as exc:
                if not port:
                    raise
                self.connect(actor, project, remember=False)  # the app needs some connection to stay usable
                raise ValueError(f"{port} could not be opened: {exc}. Is another program using it? The virtual ECU is connected instead.") from exc
            self.bus = Bus(adapter, mode)
            self.diag = Diagnostics(self.bus, profile)
            self.agent_allowed = adapter.simulated
            if (port, project) != (self.port, getattr(self, "_connected", None)):
                self.bench, self.answers = {}, {}
            if remember:
                self._save_project(project, port=port)
            self.port, self._connected, self.picked = port, project, True
            self._last.parent.mkdir(parents=True, exist_ok=True)
            self._last.write_text(project, encoding="utf-8")
            self._new_log(actor)

    def new_session(self, actor, note=""):
        """Starts a new log for work by hand. Runs open and close their own."""
        if self.run and self.run.running:
            raise ValueError("The active run writes its own log")
        return self._new_log(actor, note)

    def _new_log(self, actor, note="", number=None):
        with self._logs:
            old = self.session
            self.microphone.finish()
            self.session = Session(self.store.folder, {
                "project": self.project, "number": number, "profile": self.profile.id, "variant": self.profile.variant, "adapter": self.bus.adapter.name,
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
            self.diag = None
        if self.bus:
            self.bus.close()
            self.bus = None
        self.microphone.finish()
        if self.session:
            self.session.close()
            self.session = None

    close = _disconnect

    def select_variant(self, actor, variant):
        self.profile.select(variant)
        self.session.event(actor, "variant", id=variant)

    def uds(self, actor, payload, **options):
        self._check_agent(actor)
        r = self.diag.request(actor, payload, **options)
        if "response" in r:
            self.answers[r["request"].replace(" ", "")] = r
        return r

    def reading(self, actor, group, since=0.0):
        """Keeps what was just read as one named record with its interpretation, compared with the previous record of the same kind."""
        values = []
        for d in self.profile.items("dids"):
            r = self.answers.get(f"22{int(d['id'], 16):04X}")
            if d["group"] == group and r and r["t"] >= since:
                fields = [{"name": f["name"], "value": f.get("label", f.get("value")), "unit": f.get("unit", ""), "status": f.get("status")} for f in r.get("fields", [])]
                values.append({"did": d["id"], "name": d["name"], "result": r["result"], "raw": (r["response"] or "")[9:] if r["result"] == "positive" else None,
                               "text": r.get("text"), "fields": fields})
        if not values:
            raise ValueError("Nothing was read yet")
        path = self.workspace / self.project / "readings.jsonl"
        old = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        simulated = self.bus.adapter.simulated
        last = next((x for x in reversed(old) if (x["group"], x["variant"], x["simulated"]) == (group, self.profile.variant, simulated)), None)
        before = {v["did"]: v["raw"] for v in last["values"]} if last else {}
        changed = [{"did": v["did"], "name": v["name"], "before": before[v["did"]], "now": v["raw"]} for v in values if v["did"] in before and before[v["did"]] != v["raw"]]
        record = {"t": time.time(), "actor": actor, "group": group, "variant": self.profile.variant, "simulated": simulated, "session": self.session.id,
                  "compared_with": last and last["session"], "changed": changed, "values": values}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.session.event(actor, "reading", **{k: v for k, v in record.items() if k != "actor"})
        return record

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
            session.event(actor, "bench_check_start", seconds=seconds, read=read)  # opens the log before the first frame arrives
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
        rev = entry.get("dbc_rev") or self.dbc.history()[-1]["rev"]
        finding = self.findings.add(actor, entry | {"dbc_rev": rev})
        self.session.event(actor, "finding", **{k: finding[k] for k in ("id", "topic", "statement", "value", "source", "method", "confidence")})
        return finding

    def review_finding(self, actor, finding, status, reason):
        out = self.findings.review(actor, finding, status, reason, self.dbc.history()[-1]["rev"])
        self.session.event(actor, "finding_review", id=finding, status=status, reason=reason)
        return out

    def evidence(self, rev=None):
        """Origin and check of every message and signal in a DBC revision."""
        known, cache = {r["rev"] for r in self.dbc.history()}, {}

        def revision(number):
            if number in known and number not in cache:
                cache[number] = self.dbc.describe(number)["messages"]
            return cache.get(number)
        shown = self.dbc.describe(rev)
        return {"rev": shown["rev"], "messages": evidence(shown["messages"], self.findings.list(), revision)}

    # Messages of the live bus or of a log ---------------------------------------
    def _decoder(self, rev=None):
        rev, db = self.dbc.load(rev)
        return rev, Decoder(db)

    def traffic(self, sid="live"):
        """Every message with count, cycle and the range of its signals, read with the current DBC revision."""
        if sid != "live":
            rev, decoder = self._decoder()
            traffic = Traffic(decoder)
            if sid == self.session.id:
                self.session.flush()
            traffic.add(self.store.frames(sid))
            return {"session": sid, "rev": rev, "messages": traffic.summary()}
        with self._traffic_lock:
            bus, rev = self.bus, self.dbc.history()[-1]["rev"]
            key = (id(bus), bus.epoch, rev)
            if not self._traffic or self._traffic["key"] != key:
                self._traffic = {"key": key, "number": 0, "t": 0.0, "traffic": Traffic(self._decoder(rev)[1])}
            kept, (new, gap) = self._traffic, bus.after(self._traffic["number"])
            if gap and self.session.opened and new:  # not asked for a while, so the older ones only exist in the log
                self.session.flush()
                kept["traffic"].add(f for f in self.store.frames(self.session.id, kept["t"]) if f[0] < new[0][1].t)
            kept["traffic"].add((f.t, f.sender, f.origin, f.can_id, f.ext, f.data) for _, f in new)
            if new:
                kept["number"], kept["t"] = new[-1][0], new[-1][1].t
            return {"session": None, "rev": rev, "messages": kept["traffic"].summary()}

    def traces(self, sid, names, last=None, max_points=1500):
        """Course of chosen signals over time. `last`: only so many seconds before the newest frame."""
        rev, decoder = self._decoder()
        ids = [i for i, _ in wanted(decoder, names)]
        if sid == "live":
            memory = [(f.t, f.sender, f.origin, f.can_id, f.ext, f.data) for _, f in self.bus.after(0)[0]]
            frames = memory
            if self.session.opened:
                self.session.flush()
                start = memory[0][0] if memory else float("inf")
                frames = [f for f in self.store.frames(self.session.id, 0.0, ids) if f[0] < start] + memory
        else:
            if sid == self.session.id:
                self.session.flush()
            frames = list(self.store.frames(sid, 0.0, ids))
        if last and frames:
            frames = [f for f in frames if f[0] >= frames[-1][0] - last]
        return {"rev": rev, "signals": traces(decoder, frames, names, max_points)}

    # Run scripts ------------------------------------------------------------
    def _script(self, kind, name):
        if kind not in KINDS:
            raise ValueError(f"Kind of script must be one of {', '.join(KINDS)}")
        if not re.fullmatch(r"[a-z0-9_]{1,60}", name):
            raise ValueError("Script name: lowercase letters, digits and _ only")
        return self._scripts / kind / f"{name}.py"

    def _load(self, kind, name, db):
        path = self._script(kind, name)
        if not path.exists() and (kind, name) == ("emulation", "manual"):
            return manual_script(db, self.dbc.node)
        if (kind, name) == ("emulation", "silent"):
            return parse_script(SILENT, "silent.py")
        if not path.exists() and (kind, name) in BUILTIN:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(BUILTIN[kind, name], encoding="utf-8")
        if not path.exists():
            raise KeyError(f"{kind} script {name}")
        return load_script(path)

    def scripts(self):
        """All scripts of the project by kind. `builtin` ones are generated and cannot be edited."""
        out = {k: [{"name": p.stem, "source": p.read_text(encoding="utf-8")} for p in sorted((self._scripts / k).glob("*.py"))] for k in KINDS}
        for kind, name, source in (("emulation", "manual", manual_script(self.dbc.load()[1]).source), ("emulation", "silent", SILENT), *((k, n, s) for (k, n), s in BUILTIN.items())):
            if not any(s["name"] == name for s in out[kind]):
                out[kind].insert(0, {"name": name, "source": source, "builtin": kind == "emulation"})
        return out

    def save_script(self, actor, name, source, kind="emulation"):
        path = self._script(kind, name)
        if (kind, name) == ("emulation", "silent"):
            raise ValueError("silent always sends nothing, please choose another name")
        compile(source, path.name, "exec")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            history = path.parent / "history"
            history.mkdir(exist_ok=True)
            shutil.copy2(path, history / f"{name}_{time.time_ns()}.py")
        path.write_text(source, encoding="utf-8")
        self.session.event(actor, "script_saved", kind=kind, name=name)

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

    def start_loop(self, actor, name, rev=None, note="", *, scenario=None, diagnostic="standard", confirmed=False):
        """`confirmed`: the human has seen and allowed the writing requests the diagnostic script declares."""
        with self.lock:
            if self.run and self.run.running:
                raise ValueError("A run is already active")
            self._check_agent(actor)
            if name != "silent" and self.bus.mode != "full":
                raise PermissionError("Runs that send messages need a connection with full access")
            if diagnostic and self.bus.mode == "listen":
                raise PermissionError("Asking the ECU needs a connection with read access")
            rev, db = self.dbc.load(rev)
            parts = {k: self._load(k, n, db) if n else None for k, n in zip(KINDS, (name, scenario, diagnostic))}
            allowed = writes(parts["diagnostic"]) if parts["diagnostic"] else []
            if allowed and not (confirmed and actor == "human"):
                raise PermissionError(f"The diagnostic script {diagnostic} changes the ECU ({', '.join(allowed)}). The human has to confirm that when starting the run.")
            if allowed and self.bus.mode != "full":
                raise PermissionError("Writing needs a connection with full access")
            number = self.store.next_number()
            self._new_log(actor, note, number)
            self.bus.forget()
            self.run = LoopRun(self.bus, self.diag, self.profile, db, rev, parts["emulation"], actor, note, scenario=parts["scenario"],
                               diagnostic=parts["diagnostic"], allowed=allowed, ended=lambda: self._new_log("human"),
                               tools=self._run_tools())
            self.run._report["number"] = number
            self.run._report["session"] = self.session.id
            self.run.start()
            return self.run.report

    def _run_tools(self):
        """What diagnostic scripts may use beyond single requests."""
        who = "diagnostic script"

        def identify():
            found = bench.identify(self.diag, who)
            if found["variant"]:
                self.select_variant(who, found["variant"])
            found["findings"] = self._bench_findings(who, {"simulated": self.bus.adapter.simulated, "identify": found, "dtcs": None, "session": self.session.id})
            return found

        def read(did):
            r = self.diag.read_did(who, did)
            self.answers[r["request"].replace(" ", "")] = r
            return r
        return types.SimpleNamespace(identify=identify, read=read, keep=lambda group, since: self.reading(who, group, since),
                                     listen=lambda seconds, wait: bench.listen(self.bus, self.dbc.load()[1], seconds, self.profile.data.get("known_frames", []), wait))

    # Instruments ------------------------------------------------------------
    def record(self, session_id, recorder, rate, device, background, before_run):
        """The microphone of the browser joins the active run."""
        with self._logs:
            if not self.run or not self.run.running or session_id != self.session.id or self.run.report.get("session") != session_id:
                raise ValueError("This run is over")
            self.microphone.start(self.session, recorder, rate, device, background, before_run, self.run.heard)

    def hold(self, actor, on):
        with self.lock:
            if not self.run or not self.run.running:
                raise ValueError("No run is active")
            return self.run.hold(actor, on)

    def ask(self, actor, text, unit=None, choices=None, confirm=False):
        """A question of an agent to the human during a run. Does not wait, the answer appears in the report."""
        with self.lock:
            if not self.run or not self.run.running:
                raise ValueError("Start a run first")
            self._check_agent(actor)
            q = self.run.prompts.ask(actor, self.run.emulator.net.t, text, confirm=confirm, unit=unit, choices=choices)
            return {"id": q["id"], "waiting": True}

    def answer(self, number, value):
        if not self.run or not self.run.running:
            raise ValueError("No run is active")
        return self.run.prompts.answer(number, value)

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
        return {"port": self.port, "picked": self.picked, "bench": self.bench, "profile": p.id, "profile_name": self.projects[self.project]["name"], "ecu_name": p.data["name"], "profiles": self.names, "fictional": self.fictional, "variant": p.variant,
                "variants": p.data["variants"], "transport": t, "watch": self.profile.data.get("watch", []), "tips": p.data.get("tips", {}), "project": self.project, "projects": self.projects, "setup": self.setup, "folder": str(self.workspace / self.project), "profile_folder": str(p.folder), "adapter": self.bus.adapter.name,
                "simulated": self.bus.adapter.simulated, "mode": self.bus.mode, "adapter_note": self.bus.adapter.note, "adapter_error": self.bus.adapter.error, "agent_allowed": self.agent_allowed, "session": self.session.id,
                "dbc_rev": self.dbc.history()[-1]["rev"], "loop": self.run.report if self.run else None, "fault_memory": self.diag.fault_memory, "instruments": {"microphone": self.microphone.status},
                "approvals": [a for a in self.diag.approvals.values()][-20:]}
