"""Vehicle network emulator: runs a script and sends its messages cyclically.

A run script is a Python file with any number of functions per time raster:

    from ecu_loop.emulator import every

    DURATION = 20

    @every(10)
    def powertrain(net):
        net.send("Drive", MotorSpeed=net.ramp((0, 0), (8, 6000), (16, 0)))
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
        self.state = {}
        self.sent = {}
        self.messages = set()
        self.overrides = {}
        self.muted = frozenset()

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

        `crc` is an optional function bytes -> int that fills byte 0.
        """
        m = self._db.get_message_by_name(message)
        unknown = signals.keys() - {s.name for s in m.signals}
        if unknown:
            raise KeyError(f"{message} has no signal {', '.join(sorted(unknown))}")
        self.messages.add(message)
        if message in self.muted:
            for s in m.signals:
                self.sent.pop(f"{message}.{s.name}", None)
            return
        manual = {k.partition(".")[2]: v for k, v in self.overrides.items() if k.partition(".")[0] == message}
        signals = signals | manual
        rest = {s.name: idle(s) for s in m.signals if s.name not in signals}
        data = bytearray(m.encode(rest | signals, strict=False, scaling=True))
        if crc:
            data[0] = crc(bytes(data))
        note = f" · manual: {', '.join(sorted(manual))}" if manual else ""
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
    source = Path(path).read_text(encoding="utf-8")
    module = types.ModuleType(Path(path).stem)
    module.__file__ = str(path)
    exec(compile(source, str(path), "exec"), module.__dict__)
    tasks = [f for f in vars(module).values() if callable(f) and hasattr(f, "every_ms")]
    if not tasks:
        raise ValueError("The script has no function with @every(...)")
    return types.SimpleNamespace(module=module, source=source, tasks=tasks, name=Path(path).stem,
                                 duration=float(getattr(module, "DURATION", 20)), sha256=hashlib.sha256(source.encode()).hexdigest())


def manual_script(db):
    """Keeps every message of the DBC alive with idle values until stopped. Only the manual controls change them.

    Checksums stay 0 here. If the ECU verifies them, provide a run script named "manual" instead.
    """
    def task(m):
        values = {s.name: idle(s) for s in m.signals if not automatic(s.name)}
        counters = {s.name: 1 << s.length for s in m.signals if s.name.endswith("_BZ")}

        @every(m.cycle_time or 100)
        def function(net):
            net.send(m.name, **values, **{name: net.counter(f"{m.name}.{name}", size) for name, size in counters.items()})
        function.__name__ = m.name
        return function
    source = "# Generated: every DBC message at its cycle time, idle values, manual controls on top"
    return types.SimpleNamespace(module=types.ModuleType("manual"), source=source, tasks=[task(m) for m in db.messages],
                                 name="manual", duration=math.inf, sha256=hashlib.sha256(source.encode()).hexdigest())


class Emulator:
    def __init__(self, bus, db, rev, script):
        self.net = Net(bus, db, rev, script.name)
        self.script, self.bus = script, bus
        self.error = None
        self.timing = {f.__name__: {"every_ms": f.every_ms, "calls": 0, "worst_late_ms": 0.0} for f in script.tasks}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="emulator", daemon=True)

    def start(self):
        if setup := getattr(self.script.module, "setup", None):
            setup(self.net)
        self._thread.start()

    def _loop(self):
        start = time.perf_counter()
        heap = [(start, i, f) for i, f in enumerate(self.script.tasks)]
        heapq.heapify(heap)
        try:
            while not self._stop.is_set():
                due, i, function = heapq.heappop(heap)
                if due - start >= self.script.duration:
                    break
                if self._wait(due):
                    break
                now = time.perf_counter()
                row = self.timing[function.__name__]
                row["calls"] += 1
                row["worst_late_ms"] = round(max(row["worst_late_ms"], (now - due) * 1000), 2)
                self.net.t, self.net._function = due - start, function.__name__
                function(self.net)
                period = function.every_ms / 1000
                missed = max(0, int((time.perf_counter() - due) / period))
                heapq.heappush(heap, (due + period * (1 + missed), i, function))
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
