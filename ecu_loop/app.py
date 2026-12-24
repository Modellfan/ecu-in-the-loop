"""Connects bus, diagnostics, emulator, DBC revisions and sessions. Knows neither HTTP nor the user interface."""
import re
import shutil
import threading
import time
from pathlib import Path

from .bus import Bus, SlcanAdapter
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
        self.lock = threading.RLock()
        self.bus = self.diag = self.run = self.session = None
        self.agent_allowed = False
        self._screens = 0
        self.connect("human", next(iter(self.profiles)))

    def connect(self, actor, profile_id, *, port=None, bitrate=500_000, transmit=False):
        with self.lock:
            if profile_id not in self.profiles:
                raise KeyError(profile_id)
            profile = Profile(self.profiles[profile_id])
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
            adapter = SlcanAdapter(port, bitrate, listen_only=not transmit) if port else SimAdapter(profile)
            self.bus = Bus(adapter)
            self.bus.tx_enabled = adapter.simulated or transmit
            self.diag = Diagnostics(self.bus, profile)
            self.agent_allowed = adapter.simulated
            self.new_session(actor)

    def new_session(self, actor, note=""):
        with self.lock:
            if self.run and self.run.running:
                raise ValueError("A new session cannot start during a run")
            old = self.session
            self.session = Session(self.store.folder, {
                "profile": self.profile.id, "variant": self.profile.variant, "adapter": self.bus.adapter.name,
                "simulated": self.bus.adapter.simulated, "transmit": self.bus.tx_enabled, "actor": actor, "note": note,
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
            if not self.bus.tx_enabled:
                raise PermissionError("Transmitting on the real bus is not enabled")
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

    def state(self):
        p, t = self.profile, self.profile.data["transport"]
        return {"profile": p.id, "profile_name": p.data["name"], "profiles": list(self.profiles), "variant": p.variant,
                "variants": p.data["variants"], "transport": t, "adapter": self.bus.adapter.name,
                "simulated": self.bus.adapter.simulated, "transmit": self.bus.tx_enabled, "agent_allowed": self.agent_allowed, "session": self.session.id,
                "dbc_rev": self.dbc.history()[-1]["rev"], "loop": self.run.report if self.run else None,
                "approvals": [a for a in self.diag.approvals.values()][-20:]}
