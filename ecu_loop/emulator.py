"""Vehicle network emulator. An emulation script sends messages cyclically, a scenario changes signals on top.

An emulation script is a Python file with any number of functions per time raster:

    from ecu_loop.emulator import every

    DURATION = 20

    @every(10)
    def powertrain(net):
        net.send("Drive", MotorSpeed=0)

A scenario works with any emulation script that sends the messages it names:

    @every(20)
    def drive(net):
        net.set("Drive.MotorSpeed", net.ramp((0, 0), (8, 6000), (16, 0)))
        net.sending("Motion", net.t < 10)

Who wins: signals set by hand, then the scenario, then the emulation script. On hold `net.t` stands still and messages keep running.

Both kinds of script can ask the human. The time stands still until the answer, messages keep running:

    @every(20)
    def drive(net):
        if net.confirm("Press the sound button once"):      # None while waiting, then True or False
            net.set("Drive.MotorSpeed", 2000)
        amps = net.ask("Current of the power supply", unit="mA")  # None while waiting or if skipped
"""
import hashlib
import heapq
import math
import threading
import time
import types
from pathlib import Path

from .dbc_store import raw_range


def every(ms):
    if ms < 1:
        raise ValueError("The smallest time raster is 1 ms")

    def mark(function):
        function.every_ms = ms
        return function
    return mark


def idle(signal):
    """Value of a signal nobody has set: 0, or the minimum if 0 is outside the range."""
    return 0 if signal.minimum is None or signal.minimum <= 0 <= (signal.maximum or 0) else signal.minimum


def automatic(name):
    """Rolling counters and checksums are computed, not controlled by hand."""
    return name.endswith(("_BZ", "_CRC"))


class Net:
    """What a run script gets to see."""

    def __init__(self, bus, db, rev, script):
        self._bus, self._db, self._rev, self._script = bus, db, rev, script
        self._counters = {}
        self._function = ""
        self.t = 0.0
        self.asker = lambda key, text, confirm=False, unit=None, choices=None: True if confirm else choices[0] if choices else 0.0 if unit is not None else ""
        self.state = {}
        self.crc = {}
        self.sent = {}
        self.messages = set()
        self.overrides = {}
        self.muted = frozenset()
        self.scenario = {}
        self.off = frozenset()  # switched off by the scenario

    def ramp(self, *points):
        """Linear between (time in s, value), e.g. to pull the engine speed up and back down."""
        if self.t <= points[0][0]:
            return points[0][1]
        for (t0, v0), (t1, v1) in zip(points, points[1:]):
            if self.t < t1:
                return v0 + (v1 - v0) * (self.t - t0) / (t1 - t0)
        return points[-1][1]

    def step(self, *points):
        """Steps: each value holds from the given time on."""
        return [v for t, v in points if t <= self.t or t == points[0][0]][-1]

    def confirm(self, text):
        """Asks the human to do something. None while waiting, then True for done or False for not done."""
        return self.asker(self._function, text, confirm=True)

    def ask(self, text, unit=None, choices=None):
        """Asks the human for a value: a number if a unit is given, one of `choices`, otherwise a text. None while waiting or if skipped."""
        return self.asker(self._function, text, unit=unit, choices=choices)

    def counter(self, name, modulo=16):
        value = self._counters.get(name, 0)
        self._counters[name] = (value + 1) % modulo
        return value

    def override(self, key, value):
        """Manual value that wins over the script. None hands the signal back to the script."""
        message, _, name = key.partition(".")
        try:
            signal = self._db.get_message_by_name(message).get_signal_by_name(name)
        except KeyError:
            raise KeyError(f"signal {key}") from None
        if value is None:
            self.overrides = {k: v for k, v in self.overrides.items() if k != key}
            return
        low, high = raw_range(signal)
        if not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f"{key} can only carry {low:g} to {high:g}")
        self.overrides = self.overrides | {key: value}

    def set(self, key, value):
        """For scenarios: sets "Message.Signal" for all following frames. None hands it back to the emulation script."""
        message, _, name = key.partition(".")
        try:
            self._db.get_message_by_name(message).get_signal_by_name(name)
        except KeyError:
            raise KeyError(f"signal {key}") from None
        if value is None:
            self.scenario = {k: v for k, v in self.scenario.items() if k != key}
        else:
            self.scenario = self.scenario | {key: value}  # a new dict, because a diagnostic script may set values while frames are built

    def sending(self, message, on):
        """For scenarios: switches a message off and on again."""
        self.message(message)
        self.off = self.off - {message} if on else self.off | {message}

    def mute(self, message, muted):
        """A muted message is not sent, whatever the script does."""
        try:
            self._db.get_message_by_name(message)
        except KeyError:
            raise KeyError(f"message {message}") from None
        self.muted = self.muted | {message} if muted else self.muted - {message}

    def message(self, name):
        """Signal names of a message in this DBC revision."""
        return [s.name for s in self._db.get_message_by_name(name).signals]

    def send(self, message, *, crc=None, **signals):
        """Encodes with the DBC revision of this run. Signals not mentioned are 0.

        Byte 0 gets the checksum the profile knows for this message. `crc` replaces it with a function bytes -> int,
        crc=False leaves the byte as given, for example to try a wrong checksum.
        """
        m = self._db.get_message_by_name(message)
        unknown = signals.keys() - {s.name for s in m.signals}
        if unknown:
            raise KeyError(f"{message} has no signal {', '.join(sorted(unknown))}")
        self.messages.add(message)
        if message in self.muted or message in self.off:
            for s in m.signals:
                self.sent.pop(f"{message}.{s.name}", None)
            return
        manual = {k.partition(".")[2]: v for k, v in self.overrides.items() if k.partition(".")[0] == message}
        staged = {k.partition(".")[2]: v for k, v in self.scenario.items() if k.partition(".")[0] == message}
        signals = signals | staged | manual
        rest = {s.name: idle(s) for s in m.signals if s.name not in signals}
        data = bytearray(m.encode(rest | signals, strict=False, scaling=True))
        crc = self.crc.get(message) if crc is None else crc
        if crc:
            data[0] = crc(bytes(data))
        by = f" · scenario: {', '.join(sorted(staged.keys() - manual.keys()))}" if staged.keys() - manual.keys() else ""
        note = by + (f" · manual: {', '.join(sorted(manual))}" if manual else "")
        self._bus.send("emulator", m.frame_id, data, ext=m.is_extended_frame,
                       origin=f"{self._script}:{self._function} · DBC r{self._rev}{note}")
        now = time.time()
        self.sent.update({f"{message}.{name}": (now, float(value)) for name, value in rest.items() if not automatic(name)})
        for name, value in signals.items():
            key = f"{message}.{name}"
            self.sent[key] = (now, float(value))
            if self._bus.session:
                self._bus.session.sample("sent", key, value, now)

    def raw(self, can_id, data, ext=False):
        """For experiments with messages that are not in the DBC yet."""
        self._bus.send("emulator", can_id, bytes(data), ext=ext, origin=f"{self._script}:{self._function} · raw")


def load_script(path):
    return parse_script(Path(path).read_text(encoding="utf-8"), path)


def parse_script(source, path):
    module = types.ModuleType(Path(path).stem)
    module.__file__ = str(path)
    exec(compile(source, str(path), "exec"), module.__dict__)
    tasks = [f for f in vars(module).values() if callable(f) and hasattr(f, "every_ms")]
    if not tasks and not hasattr(module, "start"):
        raise ValueError("The script has no function with @every(...)")
    return types.SimpleNamespace(module=module, source=source, tasks=tasks, name=Path(path).stem,
                                 duration=float(getattr(module, "DURATION", 20)), sha256=hashlib.sha256(source.encode()).hexdigest())


SILENT = '''"""Sends nothing. The ECU is only listened to and asked, so read access is enough."""
from ecu_loop.emulator import every

DURATION = float("inf")


@every(100)
def nothing(net):
    pass
'''


def preview(kind, script, db, points=160):
    """What a script will do, for drawing it. Runs it against a bus that goes nowhere."""
    net = Net(types.SimpleNamespace(session=None, send=lambda *a, **k: None), db, 0, script.name)
    duration = script.duration if math.isfinite(script.duration) else None
    out = {"name": script.name, "about": (script.module.__doc__ or "").strip(), "duration_s": duration, "tasks": [], "curves": {}, "off": {}}
    for f in script.tasks:
        before = set(net.messages)
        if kind == "emulation":
            net._function = f.__name__
            f(net)
        out["tasks"].append({"name": f.__name__, "every_ms": f.every_ms, "messages": sorted(net.messages - before)})
    if kind == "scenario":
        if setup := getattr(script.module, "setup", None):
            setup(net)
        for i in range(points + 1):
            net.t = (duration or 20) * i / points
            for f in script.tasks:
                f(net)
            for key, value in net.scenario.items():
                out["curves"].setdefault(key, []).append([round(net.t, 3), float(value)])
            for name in net.off:
                out["off"].setdefault(name, []).append(round(net.t, 3))
    if kind == "diagnostic":
        out["start"], out["finish"] = hasattr(script.module, "start"), hasattr(script.module, "finish")
    return out


def manual_script(db, ecu=None):
    """Keeps every message of the DBC alive with idle values until stopped, except those the ECU itself sends. Only the manual controls change them.

    Checksums are filled in for the messages the profile has a table for.
    """
    def task(m):
        values = {s.name: idle(s) for s in m.signals if not automatic(s.name)}
        counters = {s.name: 1 << s.length for s in m.signals if s.name.endswith("_BZ")}

        @every(m.cycle_time or 100)
        def function(net):
            net.send(m.name, **values, **{name: net.counter(f"{m.name}.{name}", size) for name, size in counters.items()})
        function.__name__ = m.name
        return function
    source = "# Generated: every DBC message for the ECU at its cycle time, idle values, manual controls on top"
    return types.SimpleNamespace(module=types.ModuleType("manual"), source=source, tasks=[task(m) for m in db.messages if ecu not in m.senders],
                                 name="manual", duration=math.inf, sha256=hashlib.sha256(source.encode()).hexdigest())


class Emulator:
    def __init__(self, bus, db, rev, script, scenario=None, crc=None):
        self.net = Net(bus, db, rev, script.name)
        self.net.crc = crc or {}
        self.script, self.scenario, self.bus = script, scenario, bus
        self.duration = (scenario or script).duration
        # the scenario comes first, so that a frame due at the same moment already carries its values
        self.tasks = [(f, f"scenario {f.__name__}") for f in scenario.tasks] if scenario else []
        self.tasks += [(f, f.__name__) for f in script.tasks]
        self._clock, self._held, self._since = threading.Lock(), 0.0, None
        self.error = None
        self.timing = {name: {"every_ms": f.every_ms, "calls": 0, "worst_late_ms": 0.0} for f, name in self.tasks}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="emulator", daemon=True)

    def start(self):
        for script in filter(None, (self.script, self.scenario)):
            if setup := getattr(script.module, "setup", None):
                setup(self.net)
        self._thread.start()

    def end(self):
        """Ends the run regularly, for scripts that know when they are through."""
        self.duration = 0.0

    @property
    def held(self):
        return self._since is not None

    def hold(self, on):
        """Freezes the time of the scripts. Messages keep running with the values of this moment."""
        with self._clock:
            now = time.perf_counter()
            if on and self._since is None:
                self._since = now
            elif not on and self._since is not None:
                self._held += now - self._since
                self._since = None

    def _time(self, due, start):
        with self._clock:
            return max(self.net.t, (due if self._since is None else min(due, self._since)) - start - self._held)

    def _loop(self):
        start = time.perf_counter()
        heap = [(start, i, *task) for i, task in enumerate(self.tasks)]
        heapq.heapify(heap)
        try:
            while not self._stop.is_set():
                due, i, function, name = heapq.heappop(heap)
                if self._time(due, start) >= self.duration:
                    break
                if self._wait(due):
                    break
                now = time.perf_counter()
                row = self.timing[name]
                row["calls"] += 1
                row["worst_late_ms"] = round(max(row["worst_late_ms"], (now - due) * 1000), 2)
                self.net.t, self.net._function = self._time(due, start), name
                function(self.net)
                period = function.every_ms / 1000
                missed = max(0, int((time.perf_counter() - due) / period))
                heapq.heappush(heap, (due + period * (1 + missed), i, function, name))
        except Exception as exc:
            self.error = f"{type(exc).__name__} in {self.net._function}: {exc}"
            if self.bus.session:
                self.bus.session.event("emulator", "error", text=self.error)

    def _wait(self, due):
        """Waits until `due`, True if the run was stopped meanwhile.

        Event.wait can be off by 16 ms on Windows, time.sleep uses a precise timer. So only the coarse part waits on the event.
        """
        while (left := due - time.perf_counter()) > 0:
            if left > 0.05:
                self._stop.wait(left - 0.03)
            else:
                time.sleep(left)
            if self._stop.is_set():
                return True
        return self._stop.is_set()

    @property
    def running(self):
        return self._thread.is_alive()

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(2)
