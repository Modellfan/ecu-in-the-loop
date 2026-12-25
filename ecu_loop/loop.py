"""One run: the vehicle emulator sends, the diagnostic manager asks, everything is logged."""
import math
import threading
import time

from .crc import tables
from .diag_script import Diag, DiagRunner
from .emulator import Emulator, idle
from .prompts import Prompts


class LoopRun:
    def __init__(self, bus, diagnostics, profile, db, rev, script, actor, note="", *, scenario=None, diagnostic=None, allowed=(), ended=None, tools=None):
        self.bus, self.diag, self.checks = bus, diagnostics, [c for c in profile.data.get("checks", []) if profile.did(c["did"])]
        self.actor, self.rev, self.script, self.scenario, self.diagnostic = actor, rev, script, scenario, diagnostic
        self.emulator = Emulator(bus, db, rev, script, scenario, tables(profile.data))
        self.tools = tools
        self.prompts, self._held_to_ask = Prompts(self._asking, self.log), False
        self.emulator.net.asker = self._ask_from_script
        self._asked = {}
        duration = self.emulator.duration = min(self.emulator.duration, float(getattr(diagnostic.module, "DURATION", math.inf)) if diagnostic else math.inf)
        self._report = {"state": "running", "actor": actor, "note": note, "script": script.name, "script_sha256": script.sha256,
                        "scenario": scenario and scenario.name, "diagnostic": diagnostic and diagnostic.name, "writes": sorted(allowed),
                        "dbc_rev": rev, "duration_s": duration if math.isfinite(duration) else None, "progress": 0.0, "t": 0.0, "held": False,
                        "activity": None, "timeline": [], "listen": None, "identify": None,
                        "overrides": {}, "muted": [], "checks": [], "sounds": [], "results": [], "prompt": None, "answers": [], "faults": None, "dtcs": None, "simulated": bus.adapter.simulated}
        self._results = {}
        self._owner = {}
        self._first = None
        self._states = {}
        self._stop = threading.Event()
        self._ended = ended
        self._runner = diagnostic and DiagRunner(diagnostic, Diag(self, allowed), self._stop.is_set)
        self._thread = threading.Thread(target=self._run, name="loop", daemon=True)

    @property
    def report(self):
        net, r = self.emulator.net, self._report
        if r["state"] == "running":
            r.update(t=round(net.t, 1), held=self.emulator.held, prompt=self.prompts.current, answers=self.prompts.answers, muted=sorted(net.muted | net.off),
                     progress=min(1.0, net.t / r["duration_s"]) if r["duration_s"] else 0.0,
                     diagnostic_error=self._runner.error if self._runner else None)
        return r

    def log(self, actor, kind, /, **detail):
        if self.bus.session:
            self.bus.session.event(actor, kind, **detail)

    def start(self):
        extra = {f"{k}_source": s.source for k, s in (("scenario", self.scenario), ("diagnostic", self.diagnostic)) if s}
        self.log(self.actor, "run_start", script=self.script.name, source=self.script.source, sha256=self.script.sha256,
                 dbc_rev=self.rev, note=self._report["note"], scenario=self._report["scenario"], diagnostic=self._report["diagnostic"],
                 writes=self._report["writes"], **extra)
        self._thread.start()

    def hold(self, actor, on):
        if self.prompts.current:
            raise ValueError("The run waits for an answer")
        self.emulator.hold(on)
        self.log(actor, "hold" if on else "continue", t=round(self.emulator.net.t, 2))
        return self.report

    def _asking(self, waiting):
        """While a question is open the time of the scripts stands still, messages keep running."""
        if waiting and self.emulator.running and not self.emulator.held:
            self.emulator.hold(True)
            self._held_to_ask = True
        elif not waiting and self._held_to_ask:
            self._held_to_ask = False
            self.emulator.hold(False)

    def ask(self, actor, text, **how):
        """For the diagnostic script: waits until the human has answered. Ends with the run."""
        question = self.prompts.ask(actor, self.emulator.net.t, text, **how)
        while not question["event"].wait(0.1):
            if self._stop.is_set():
                raise InterruptedError("The run was stopped before the answer")
        return question["answer"]

    def _ask_from_script(self, key, text, **how):
        """For emulation and scenario, which must not wait: None until the answer is there. The same question is asked once."""
        if (key, text) not in self._asked:
            self._asked[key, text] = self.prompts.ask("scenario" if key.startswith("scenario ") else "emulation script", self.emulator.net.t, text, **how)
        return self._asked[key, text].get("answer")

    def set_signals(self, actor, values):
        """Manual intervention on top of the running script. All or nothing: one bad value rejects the whole call."""
        net, before = self.emulator.net, self.emulator.net.overrides
        try:
            for key, value in values.items():
                net.override(key, value)
        except Exception:
            net.overrides = before
            raise
        self._owner |= {key: actor for key in values}
        self._report["overrides"] = net.overrides
        if self.bus.session:
            self.bus.session.event(actor, "signals_set", values=values)
        return {"overrides": net.overrides, "not_sent_by_this_run": sorted({k.partition(".")[0] for k in net.overrides} - net.messages)}

    def heard(self, t, on, now):
        """The microphone noticed that a sound started or stopped. Kept with what was sent at that moment."""
        net = self.emulator.net
        entry = {"t": round(max(0.0, net.t - max(0.0, time.time() - t)), 1), "sound": on, "tone_hz": now["tone_hz"] if on else None,
                 "above_background_db": now["above_background_db"] if on else None, "hand": dict(net.overrides), "off": sorted(net.muted | net.off),
                 "scenario": {k: round(float(v), 2) for k, v in net.scenario.items()}}
        self._report["sounds"] = (self._report["sounds"] + [entry])[-200:]
        self.log("microphone", "sound_on" if on else "sound_off", **entry)

    def set_messages(self, actor, sending):
        """Switches messages on and off to find out which ones the ECU needs. All or nothing, like set_signals."""
        net, before = self.emulator.net, self.emulator.net.muted
        try:
            for name, on in sending.items():
                net.mute(name, not on)
        except Exception:
            net.muted = before
            raise
        if self.bus.session:
            self.bus.session.event(actor, "messages_set", sending=sending)
        return {"muted": self.report["muted"]}

    def human_left(self):
        """The user interface is gone: signals set by hand fall back to their idle values, messages keep running."""
        net = self.emulator.net
        keys = [k for k in net.overrides if self._owner.get(k) == "human"]
        if keys:
            db = net._db
            self.set_signals("system", {k: idle(db.get_message_by_name(k.partition(".")[0]).get_signal_by_name(k.partition(".")[2])) for k in keys})

    @property
    def stopping(self):
        return self._stop.is_set()

    def wait(self, seconds):
        self._stop.wait(seconds)

    def activity(self, text):
        self._report["activity"] = text

    def received(self, key):
        message, _, name = key.partition(".")
        m = self.emulator.net._db.get_message_by_name(message)
        frames = [s["frame"] for (can_id, ext, _), s in self.bus.stats.copy().items() if (can_id, ext) == (m.frame_id, m.is_extended_frame) and s["frame"].dir == "rx"]
        if not frames:
            return None
        newest = max(frames, key=lambda f: f.t)
        return m.decode(newest.data, decode_choices=False, allow_truncated=True).get(name)

    def result(self, text, ok):
        self._report["results"] = [*self._report["results"], {"t": round(self.emulator.net.t, 1), "text": text, "ok": ok}]
        self.log("diagnostic script", "result", text=text, ok=ok)

    def publish(self, key, value):
        self._report[key] = value

    # Called by the diagnostic script ------------------------------------------
    def faults_read(self, answer):
        if answer["result"] != "positive":
            return
        now = {d["code"]: d for d in answer["dtcs"]}
        states = {c: "active" if d["active"] else "stored" for c, d in now.items()}
        if self._first is None:
            self._first = now
        else:  # which code changed when, and what was switched off or changed by the scenario at that moment
            net = self.emulator.net
            for code in sorted(states.keys() | self._states.keys()):
                if states.get(code) != self._states.get(code):
                    d = now.get(code) or self._known[code]
                    self._report["timeline"].append({"t": round(net.t, 1), "code": code, "sae": d.get("sae"), "text": d.get("text"), "state": states.get(code, "gone"),
                                                     "off": sorted(net.muted | net.off), "scenario": {k: round(float(v), 2) for k, v in net.scenario.items()}})
        self._states, self._known = states, getattr(self, "_known", {}) | now
        first = self._first
        self._report["faults"] = {"t": answer["t"], "first": list(first.values()), "now": list(now.values()), "untested": len(answer.get("untested", []))}
        self._report["dtcs"] = {"new": [now[c] for c in now.keys() - first.keys()], "gone": [first[c] for c in first.keys() - now.keys()],
                                "remaining": [now[c] for c in now.keys() & first.keys()]}

    def compare(self):
        for check in self.checks:
            self._check(check)

    def _run(self):
        state, error = "error", None
        try:
            if self._runner:
                self._runner.hook("start")
            self.activity(None)
            self.emulator.start()
            while self.emulator.running and not self._stop.wait(0.02):
                if self._runner:
                    self._runner.tick()
            if self._runner:
                self._runner.hook("finish")
            error = self.emulator.error or (self._runner and self._runner.error)
            state = "error" if error else "stopped" if self._stop.is_set() else "done"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            self.emulator.stop()
            self.prompts.close()
            net = self.emulator.net
            wanted = {k.partition(".")[0] for k in net.scenario} | net.off
            final = self.report | {"state": state, "error": error, "held": False, "prompt": None, "answers": self.prompts.answers, "activity": None, "timing": self.emulator.timing, "not_sent": sorted(wanted - net.messages)}
            if state == "done":
                final["progress"] = 1.0
            self.log(self.actor, "run_end", **final)
            if self._ended:
                self._ended()
            self._report = final

    def _check(self, check):
        sent = self.emulator.net.sent.get(check["signal"])
        if not sent:
            self._forget(check["signal"])
            return
        answer = self.diag.read_did("diagnostic script", check["did"])
        after = self.emulator.net.sent.get(check["signal"])
        if not after:  # switched off meanwhile
            return self._forget(check["signal"])
        r = self._results.setdefault(check["signal"], {
            "signal": check["signal"], "did": check["did"], "tolerance": check["tolerance"], "samples": 0,
            "within": 0, "worst": 0.0, "sent": None, "read": None, "ok": None, "ratio": None, "text": None, "_max": (0, 0)})
        field = next((f for f in answer.get("fields", []) if f["name"] == check["field"]), None)
        if not field or not isinstance(field.get("value"), (int, float)):
            r.update(text=answer.get("text", "Field missing"), ok=False)
        else:
            value = field["value"]
            if self.bus.session:
                self.bus.session.sample("uds", check["signal"], value)
            # During a ramp the target moves between request and response, so both limits count.
            low, high = sorted((sent[1], after[1]))
            error = max(low - value, value - high, 0.0)
            r["samples"] += 1
            r["within"] += error <= check["tolerance"]
            r.update(sent=round(after[1], 3), read=value, worst=round(max(r["worst"], error), 3), text=None,
                     ok=r["within"] / r["samples"] >= 0.95 if self._report["duration_s"] else error <= check["tolerance"])
            if abs(after[1]) > abs(r["_max"][0]):
                r["_max"] = (after[1], value)
                r["ratio"] = round(value / after[1], 4)
        self._publish()

    def _publish(self):
        self._report["checks"] = [{k: v for k, v in x.items() if k[0] != "_"} for x in self._results.values()]

    def _forget(self, signal):
        """In manual mode a comparison only makes sense while its message is sent. A script run keeps its result."""
        if not self._report["duration_s"] and self._results.pop(signal, None):
            self._publish()

    @property
    def running(self):
        return self._thread.is_alive()

    def stop(self):
        self._stop.set()
        self.emulator.stop()
        self._thread.join(5)
