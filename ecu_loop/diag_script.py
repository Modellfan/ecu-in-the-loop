"""Diagnostic manager: runs a script that asks the ECU while the vehicle emulator sends.

    from ecu_loop.emulator import every

    WRITES = []                     # requests that change something, e.g. ["14FFFFFF"]; the human confirms them before the run

    def start(diag):                # before the first message
        diag.faults()

    @every(3000)
    def watch(diag):                # while the run is active, also on hold
        diag.faults()
        diag.read("0xF190")

    def finish(diag):               # after the last message
        diag.faults()

Requests run one after the other. If an answer takes longer than the raster, the missed calls are skipped.
"""
import time

from .diagnostics import level

STANDARD = '''"""Fault memory before, during and after the run. Compares sent signals with what the ECU reads back."""
from ecu_loop.emulator import every


def start(diag):
    diag.faults()


@every(50)
def compare(diag):
    diag.compare()


@every(3000)
def faults(diag):
    diag.faults()


def finish(diag):
    diag.faults()
'''


def clean(request):
    return bytes.fromhex(request.replace(" ", ""))


def writes(script):
    """Declared writing requests as hex. Blocked services cannot be declared."""
    out = []
    for text in getattr(script.module, "WRITES", []):
        payload = clean(text)
        if not payload or level(payload) == "blocked":
            raise ValueError(f"WRITES: {text} is blocked")
        out.append(payload.hex().upper())
    return out


class Diag:
    """What a diagnostic script gets to see."""

    def __init__(self, run, allowed=()):
        self._run, self._allowed = run, frozenset(allowed)
        self.state = {}

    def request(self, request):
        """Any UDS request as hex. Writing ones only if they are listed in WRITES and were confirmed."""
        payload = clean(request)
        write = level(payload) != "read"
        if write and payload.hex().upper() not in self._allowed:
            raise PermissionError(f"{request} changes the ECU and is not listed in WRITES")
        return self._run.diag.request("diagnostic script", payload, human=write)

    def read(self, did):
        """Reads one identifier. Returns {field name: value}, empty without a positive answer."""
        r = self.request("22" + f"{int(str(did), 16):04X}")
        return {f["name"]: f.get("label", f.get("value")) for f in r.get("fields", [])}

    def faults(self):
        """Reads the fault memory and compares it with the first reading of this run."""
        r = self._run.diag.read_dtcs("diagnostic script")
        self._run.faults_read(r)
        return r.get("dtcs")

    def compare(self):
        """Reads back the signals named in the project's checks and compares them with what was sent."""
        self._run.compare()

    def note(self, text):
        """Writes a line into the log of the run."""
        self._run.log("diagnostic script", "note", text=str(text))


class DiagRunner:
    def __init__(self, script, diag, stopped):
        self.script, self.diag, self.stopped = script, diag, stopped
        self.error = None
        self._due = {f: time.perf_counter() + f.every_ms / 1000 for f in script.tasks}

    def call(self, function):
        if self.error or not function:
            return
        try:
            function(self.diag)
        except Exception as exc:
            if not self.stopped():
                self.error = f"{type(exc).__name__} in diagnostic script, {function.__name__}: {exc}"

    def hook(self, name):
        self.call(getattr(self.script.module, name, None))

    def tick(self):
        for function, due in list(self._due.items()):
            if time.perf_counter() >= due and not self.stopped():
                self.call(function)
                self._due[function] = max(due + function.every_ms / 1000, time.perf_counter())
