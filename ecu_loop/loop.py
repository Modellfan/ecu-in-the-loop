"""ECU in the loop: send vehicle messages, read back via UDS, compare, watch the fault memory."""
import math
import threading
import time

from .emulator import Emulator, idle


class LoopRun:
    def __init__(self, bus, diagnostics, profile, db, rev, script, actor, note=""):
        self.bus, self.diag, self.checks = bus, diagnostics, [c for c in profile.data.get("checks", []) if profile.did(c["did"])]
        self.actor, self.rev, self.script = actor, rev, script
        self.emulator = Emulator(bus, db, rev, script)
        self.report = {"state": "running", "actor": actor, "note": note, "script": script.name, "script_sha256": script.sha256,
                       "dbc_rev": rev, "duration_s": script.duration if math.isfinite(script.duration) else None, "progress": 0.0, "overrides": {}, "muted": [], "checks": [], "dtcs": None,
                       "simulated": bus.adapter.simulated}
        self._results = {}
        self._owner = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="loop", daemon=True)

    def start(self):
        if self.bus.session:
            self.bus.session.event(self.actor, "run_start", script=self.script.name, source=self.script.source,
                                   sha256=self.script.sha256, dbc_rev=self.rev, note=self.report["note"])
        self._thread.start()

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
        self.report["overrides"] = net.overrides
        if self.bus.session:
            self.bus.session.event(actor, "signals_set", values=values)
        return {"overrides": net.overrides, "not_sent_by_this_run": sorted({k.partition(".")[0] for k in net.overrides} - net.messages)}

    def set_messages(self, actor, sending):
        """Switches messages on and off to find out which ones the ECU needs. All or nothing, like set_signals."""
        net, before = self.emulator.net, self.emulator.net.muted
        try:
            for name, on in sending.items():
                net.mute(name, not on)
        except Exception:
            net.muted = before
            raise
        self.report["muted"] = sorted(net.muted)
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

    def _dtcs(self):
        answer = self.diag.read_dtcs("loop")
        return {d["code"]: d for d in answer["dtcs"]} if answer["result"] == "positive" else None

    def _run(self):
        try:
            before = self._dtcs()
            self.emulator.start()
            begin = time.time()
            while self.emulator.running and not self._stop.wait(0.05):
                self.report["progress"] = min(1.0, (time.time() - begin) / self.script.duration)
                for check in self.checks:
                    self._check(check)
            after = self._dtcs()
            if before is not None and after is not None:
                self.report["dtcs"] = {"new": [after[c] for c in after.keys() - before.keys()],
                                       "gone": [before[c] for c in before.keys() - after.keys()],
                                       "remaining": [after[c] for c in after.keys() & before.keys()]}
            self.report["state"] = "error" if self.emulator.error else "stopped" if self._stop.is_set() else "done"
            self.report["error"] = self.emulator.error
        except Exception as exc:
            self.report.update(state="error", error=f"{type(exc).__name__}: {exc}")
        finally:
            self.emulator.stop()
            self.report.update(progress=1.0, timing=self.emulator.timing)
            if self.bus.session:
                self.bus.session.event(self.actor, "run_end", **self.report)

    def _check(self, check):
        sent = self.emulator.net.sent.get(check["signal"])
        if not sent:
            self._forget(check["signal"])
            return
        answer = self.diag.read_did("loop", check["did"])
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
                     ok=r["within"] / r["samples"] >= 0.95 if self.report["duration_s"] else error <= check["tolerance"])
            if abs(after[1]) > abs(r["_max"][0]):
                r["_max"] = (after[1], value)
                r["ratio"] = round(value / after[1], 4)
        self._publish()

    def _publish(self):
        self.report["checks"] = [{k: v for k, v in x.items() if k[0] != "_"} for x in self._results.values()]

    def _forget(self, signal):
        """In manual mode a comparison only makes sense while its message is sent. A script run keeps its result."""
        if not self.report["duration_s"] and self._results.pop(signal, None):
            self._publish()

    @property
    def running(self):
        return self._thread.is_alive()

    def stop(self):
        self._stop.set()
        self.emulator.stop()
        self._thread.join(5)
