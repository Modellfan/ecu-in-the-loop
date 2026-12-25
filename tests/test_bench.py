"""First contact with an ECU, without hardware: virtual ECU and a fake serial port."""
import shutil
import time

import pytest

from ecu_loop import bus as bus_module
from ecu_loop.app import ROOT, App
from ecu_loop.bus import SlcanAdapter
from ecu_loop.sim_ecu import SimAdapter


@pytest.fixture
def app(tmp_path):
    a = App(tmp_path, (ROOT / "profiles",))
    yield a
    a.close()


def sent(app):
    return [f for f in app.bus.recent if f.dir == "tx"]


def test_listening_sends_nothing(app):
    app.connect("human", "demo", mode="listen")
    r = app.bench_check("human", 0.2)
    assert r["identify"] is None and r["dtcs"] is None and r["listen"]["hint"]
    for call in (lambda: app.uds("human", b"\x22\xf1\x89"), lambda: app.start_loop("human", "vehicle"), lambda: app.bus.send("emulator", 1, b"")):
        with pytest.raises(PermissionError):
            call()
    time.sleep(0.1)
    assert sent(app) == []


def test_reading_finds_variant_and_dtcs(app):
    app.connect("human", "demo", mode="read")
    r = app.bench_check("human", 0.7)
    assert r["identify"]["variant"] == "DEMO_001" and r["dtcs"]["result"] == "positive" and r["dtcs"]["dtcs"]
    assert r["findings"] == []  # practising proves nothing about a device
    assert {f.data[1] for f in sent(app) if f.data[0] >> 4 == 0} == {0x22, 0x19}


@pytest.mark.parametrize("request_hex", ["14FFFFFF", "2E06001234", "31010205", "2F0A0403", "1101", "1003", "2701"])
def test_read_connection_refuses_everything_else(app, request_hex):
    app.connect("human", "demo", mode="read")
    with pytest.raises(PermissionError):
        app.uds("human", bytes.fromhex(request_hex), human=True)
    with pytest.raises(PermissionError):
        app.diag._exchange("human", bytes.fromhex(request_hex)) if request_hex != "2701" else app.uds("human", b"\x27\x01")
    with pytest.raises(PermissionError):
        app.start_loop("human", "vehicle")
    assert sent(app) == [] and not app.diag.approvals


class Real(SimAdapter):
    simulated = False


class Silent(Real):
    def send(self, frame):
        pass


def real(app, monkeypatch, kind, mode="read"):
    app.fictional = []  # the demo stands in for a real device here
    monkeypatch.setattr("ecu_loop.app.SlcanAdapter", lambda *a, **k: kind(app.profile))
    app.connect("human", "demo", port="COM_TEST", mode=mode)


def test_results_from_hardware_are_logged_once(app, monkeypatch):
    real(app, monkeypatch, Real)
    first = app.bench_check("human", 0.7)
    logged = [f for f in app.findings.list() if f["id"] in first["findings"]]
    assert {f["topic"] for f in logged} == {"transport.can_ids", "variant", "dtc.wire_format"}
    assert all(f["session"] == first["session"] and not f["simulated"] for f in logged)
    assert app.bench_check("human", 0)["findings"] == []


def test_silent_ecu_gets_one_request_and_no_scan(app, monkeypatch):
    real(app, monkeypatch, Silent)
    r = app.bench_check("human", 0)
    assert not r["identify"]["reachable"] and r["dtcs"] is None and r["findings"] == [] and len(sent(app)) == 1


def test_unknown_answers_leave_the_variant_alone(app):
    app.profile.data["variants"].append({"id": "OTHER", "name": "Other", "match": [{"0xF189": "9999"}]})
    app.select_variant("human", "OTHER")
    app.profile.data["variants"][0]["match"] = [{"0xF189": "7777"}]
    r = app.bench_check("human", 0)
    assert r["identify"]["variant"] is None and app.profile.variant == "OTHER"


def test_agent_needs_approval_to_read_on_a_real_bus(app, monkeypatch):
    real(app, monkeypatch, Real)
    with pytest.raises(PermissionError):
        app.bench_check("agent:x", 0)
    with pytest.raises(PermissionError):
        app.uds("agent:x", b"\x22\xf1\x89")
    app.allow_agent(True)
    assert app.uds("agent:x", b"\x22\xf1\x89")["result"] == "positive"


class FakeSerial:
    def __init__(self, reply=b""):
        self.written, self.reply = b"", reply

    in_waiting = property(lambda self: len(self.reply))

    def write(self, data):
        self.written += data

    def read(self, size=1):
        out, self.reply = self.reply[:size], self.reply[size:]
        if not out:
            time.sleep(0.001)
        return out

    def flush(self): pass
    def close(self): pass


@pytest.mark.parametrize("usb,listen_only,commands", [
    ((0x16D0, 0x117E), True, [b"M1", b"O"]), ((0x16D0, 0x117E), False, [b"M0", b"O"]), (None, True, [b"L"]), (None, False, [b"O"])])
def test_adapter_opens_with_the_right_commands(monkeypatch, usb, listen_only, commands):
    port, frames = FakeSerial(b"t0FD2AB01\r"), []
    monkeypatch.setattr(bus_module, "usb_id", lambda _: usb)
    monkeypatch.setattr("can.interfaces.slcan.serial.serial_for_url", lambda *a, **k: port)
    a = SlcanAdapter("COM_TEST", 500_000, listen_only)
    a.start(lambda *f: frames.append(f))
    time.sleep(0.2)
    a.close()
    lines = [x for x in port.written.split(b"\r") if x]
    assert lines[:2 + len(commands)] == [b"C", b"S6", *commands]
    assert b"L" not in lines or usb is None
    assert not [x for x in lines if x[:1] in b"tTrR"]
    assert frames == [(0x0FD, False, b"\xab\x01")]


def test_start_page_keeps_results_when_reading_is_allowed(app, monkeypatch):
    real(app, monkeypatch, Real, mode="listen")
    app.bench_check("human", 0.1, read=False)
    app.connect("human", "demo", port="COM_TEST", mode="read")
    app.bench_check("human", 0)
    assert set(app.state()["bench"]) == {"listen", "read"}
    app.connect("human", "demo")
    assert app.state()["bench"] == {}


def test_last_profile_opens_again_but_never_the_real_bus(tmp_path, monkeypatch):
    for name in ("a", "b"):
        (tmp_path / "p" / name).mkdir(parents=True)
        shutil.copytree(ROOT / "profiles/demo", tmp_path / "p" / name, dirs_exist_ok=True)
    first = App(tmp_path / "w", (tmp_path / "p",))
    real_adapter = lambda *a, **k: Real(first.profile)
    monkeypatch.setattr("ecu_loop.app.SlcanAdapter", real_adapter)
    first.fictional = []
    first.connect("human", "b", port="COM_TEST")
    assert first.state()["mode"] == "listen"
    first.close()
    again = App(tmp_path / "w", (tmp_path / "p",))
    assert not again.picked and again._connected == "b" and again.port is None and again.state()["simulated"]
    again.close()


def test_fictional_ecu_never_reaches_a_real_bus(app):
    with pytest.raises(ValueError):
        app.connect("human", "demo", port="COM_TEST")
    assert app.state()["simulated"] and app.uds("human", b"\x22\xf1\x89")["result"] == "positive"


def test_listening_says_which_known_messages_are_missing(app, monkeypatch):
    app.profile.data["known_frames"] = [{"id": "0x67C", "name": "Status"}, {"id": "0x17F00064", "ext": True, "name": "Status 2"}]
    from ecu_loop import bench
    listen = bench.listen(app.bus, app.dbc.load()[1], 0, app.profile.data["known_frames"])
    assert [(e["id"], e["seen"]) for e in listen["expected"]] == [("0x67C", False), ("0x17F00064", False)]
    assert app.bench_check("human", 0, read=False)["listen"]["expected"] == listen["expected"]


def test_variant_is_found_when_the_identifier_has_several_fields(app):
    did = next(d for d in app.profile.data["dids"] if d["id"] == "0xF189")
    did["fields"].append({"name": "Rest", "kind": "hex", "byte": 2, "status": "simulated"})
    found = app.bench_check("human", 0)["identify"]
    assert found["variant"] == "DEMO_001" and [f["name"] for f in found["answers"][0]["fields"]][-1] == "Rest"


def test_port_that_cannot_be_opened_leaves_the_app_usable(app, monkeypatch):
    real(app, monkeypatch, Real)
    assert app.setup["port"] == "COM_TEST"

    def busy(*a, **k):
        raise OSError("Access is denied")
    monkeypatch.setattr("ecu_loop.app.SlcanAdapter", busy)
    with pytest.raises(ValueError, match="COM_TEST could not be opened"):
        app.connect("human", "demo", port="COM_TEST")
    assert app.state()["simulated"] and app.uds("human", b"\x22\xf1\x89")["result"] == "positive"
    assert app.setup["port"] == "COM_TEST"  # still the interface of the project


def test_adapter_writes_one_frame_at_a_time():
    import threading
    import time
    from types import SimpleNamespace

    import can
    a = SlcanAdapter.__new__(SlcanAdapter)
    a.listen_only, a._can, a._sending = False, can, threading.Lock()
    busy, clashes, sent = [], [], []

    def write(message):
        clashes.extend(busy)
        busy.append(1)
        time.sleep(0.002)
        busy.pop()
        sent.append(message.arbitration_id)
    a._bus = SimpleNamespace(send=write)
    frame = SimpleNamespace(can_id=1, ext=False, data=b"\0")
    threads = [threading.Thread(target=lambda: [a.send(frame) for _ in range(20)]) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(sent) == 40 and not clashes
