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

A script can ask the human to do something by hand or to read off a value. It waits, messages keep running, the time stands still:

        if diag.confirm("Switch the ECU on"):               # True for done, False for not done
            amps = diag.ask("Current consumption", unit="mA")  # None if skipped

DURATION limits the run, for example 0 if everything happens in start().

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


IDENTIFY = '''"""Who is it? Reads variant, identification and coding. Writes nothing."""
DURATION = 0  # everything happens in start()


def start(diag):
    if diag.identify():  # one unanswered request ends the attempt
        diag.read_group("Identification")
        diag.read_group("Coding")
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
        # A WRITES entry authorises its own request and any request that begins with it, so a short stub
        # like "2722" (send a security key) covers a key whose bytes are only known at run time. Scripts
        # that need one exact value still declare the whole request, which then matches only itself.
        hexa = payload.hex().upper()
        if write and not any(hexa == a or hexa.startswith(a) for a in self._allowed):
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

    def codes(self):
        """Reads the fault memory as {code: "active", "stored" or "untested"}. A code the ECU supports but does not list has passed its test.
        None without an answer."""
        r = self._run.diag.read_dtcs("diagnostic script")
        self._run.faults_read(r)
        if r["result"] != "positive":
            return None
        state = lambda d: "active" if d["active"] else "untested" if d["status"] & 0x50 and not d["confirmed"] else "stored"
        return {d["code"]: state(d) for d in [*r["dtcs"], *r["untested"]]}

    def listen(self, seconds):
        """Collects what the ECU sends on its own. Nothing is sent by this script meanwhile."""
        self._run.activity(f"Listening for {seconds:g} s")
        self._run.publish("listen", self._run.tools.listen(seconds, self._run.wait))
        self._run.activity(None)

    def identify(self):
        """Reads the identifiers the variants differ in, selects the variant if exactly one fits. False without an answer."""
        self._run.activity("Identifying the ECU")
        found = self._run.tools.identify()
        self._run.publish("identify", found)
        self._run.activity(None)
        return found["reachable"]

    def read_group(self, group):
        """Reads all identifiers of a page in Diagnostics and keeps them as one record with their meaning."""
        since, dids = time.time() - 0.05, [d["id"] for d in self._run.diag.profile.items("dids") if d["group"] == group]
        for i, did in enumerate(dids, 1):
            if self._run.stopping:
                return
            self._run.activity(f"Reading {group.lower()}, {i} of {len(dids)}")
            if self._run.tools.read(did)["result"] == "timeout":
                break
        if dids:
            self._run.tools.keep(group, since)
        self._run.activity(None)

    def compare(self):
        """Reads back the signals named in the project's checks and compares them with what was sent."""
        self._run.compare()

    def confirm(self, text):
        """Asks the human to do something and waits. True for done, False for not done."""
        return self._run.ask("diagnostic script", text, confirm=True)

    def ask(self, text, unit=None, choices=None):
        """Asks for a value and waits: a number if a unit is given, one of `choices`, otherwise a text. None if skipped."""
        return self._run.ask("diagnostic script", text, unit=unit, choices=choices)

    def wait(self, seconds):
        """Waits, but ends at once when the run is stopped."""
        self._run.wait(seconds)

    @property
    def stopping(self):
        return self._run.stopping

    def signal(self, key, value):
        """Sets "Message.Signal" of the emulation like a scenario does, None hands it back. Values set by hand win."""
        self._run.emulator.net.set(key, value)

    def received(self, key):
        """Latest raw meaning of "Message.Signal" from a message the ECU sent on its own, None if it has not come in this run."""
        return self._run.received(key)

    def sending(self, message, on):
        """Switches a message of the emulation off or on. Used in start(), it is off from the very first frame."""
        self._run.emulator.net.sending(message, on)

    def progress(self, text):
        """Shows what the script is doing at the moment."""
        self._run.activity(text)

    def result(self, text, ok=None):
        """Adds a line to the result of the run. ok: True, False or None for a plain observation."""
        self._run.result(str(text), ok)

    def end(self):
        """Ends the run after this call, as done."""
        self._run.emulator.end()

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
