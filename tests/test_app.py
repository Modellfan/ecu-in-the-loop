import time

import pytest
from fastapi.testclient import TestClient

from ecu_loop.app import ROOT, App
from ecu_loop.diagnostics import level
from ecu_loop.profile import decode
from ecu_loop.server import create


@pytest.fixture
def app(tmp_path):
    a = App(tmp_path, (ROOT / "profiles",))
    yield a
    a.close()


@pytest.fixture
def client(app):
    c = TestClient(create(app, "human", "agent"))
    c.human, c.agent = {"X-Token": "human"}, {"X-Token": "agent", "X-Actor": "test"}
    return c


def test_decode_scaling_sign_bits_and_short():
    f = [{"name": "t", "byte": 0, "length": 16, "kind": "int", "factor": 0.5, "offset": -40, "unit": "°C"}]
    assert decode(f, bytes.fromhex("FFFE"))[0]["value"] == -41
    assert decode([{"name": "n", "bit": 4, "length": 4, "choices": {"10": "Defective"}}], b"\xa5")[0]["label"] == "Defective"
    assert decode(f, b"\x01")[0]["error"]


@pytest.mark.parametrize("hexa,stage", [("22F190", "read"), ("1902FF", "read"), ("1003", "read"), ("1002", "blocked"), ("2701", "write"), ("2703", "write"), ("2702", "write"), ("2722", "write"),
                                        ("34", "blocked"), ("2E060001", "write"), ("14FFFFFF", "write"), ("31010205", "write"), ("1101", "write"), ("8502", "write"), ("280301", "write"), ("3101FF00", "blocked"), ("31010202", "blocked"), ("1083", "read"), ("1082", "blocked")])
def test_levels(hexa, stage):
    assert level(bytes.fromhex(hexa)) == stage


def test_uds_multiframe_nrc_and_logging(app):
    r = app.diag.read_did("human", "0xF190")
    assert r["fields"][0]["value"] == "DEMO-ECU-01"
    assert app.diag.read_did("human", "0x1234")["nrc"] == 0x31
    app.session.flush()
    frames = app.store.rows(app.session.id, "frames")
    assert {f["sender"] for f in frames} == {"diagnostics", "ecu (simulated)"}
    assert "by human" in frames[0]["origin"]
    assert len(app.store.rows(app.session.id, "uds")) == 2


def test_timeout(app):
    app.bus.adapter.rx = -1
    app.diag.timeout = 0.2
    assert app.diag.read_did("human", "0xF190")["result"] == "timeout"


def test_agent_write_waits_for_human(client):
    body = {"request": "2E 06 00 12 34", "reason": "Test"}
    asked = client.post("/api/uds", json=body | {"confirmed": True}, headers=client.agent).json()
    assert asked["result"] == "approval_required"
    read = {"request": "22 06 00"}
    assert client.post("/api/uds", json=read, headers=client.agent).json()["response"].endswith("00 01")
    url = f"/api/approvals/{asked['approval']['id']}"
    assert client.post(url, json={"approve": True}, headers=client.agent).status_code == 403
    assert client.post(url, json={"approve": True}, headers=client.human).json()["result"]["result"] == "positive"
    assert client.post("/api/uds", json=read, headers=client.agent).json()["response"].endswith("12 34")
    assert client.post(url, json={"approve": True}, headers=client.human).status_code == 400


def test_denied_and_blocked_never_reach_bus(client, app):
    asked = client.post("/api/uds", json={"request": "14FFFFFF"}, headers=client.agent).json()
    client.post(f"/api/approvals/{asked['approval']['id']}", json={"approve": False}, headers=client.human)
    assert client.post("/api/uds", json={"request": "3101FF00", "confirmed": True}, headers=client.human).status_code == 403
    assert not [f for f in app.bus.recent if f.sender == "diagnostics"]


def test_tokens(client):
    assert client.get("/api/state").status_code == 401
    assert client.post("/api/connect", json={"profile": "demo", "mode": "full"}, headers=client.agent).status_code == 403


def test_real_bus_does_not_transmit_by_default(app):
    app.bus.mode = "listen"
    with pytest.raises(PermissionError):
        app.bus.send("emulator", 0x100, b"\x00")
    with pytest.raises(PermissionError):
        app.start_loop("agent:x", "vehicle")


def test_dbc_revisions(app):
    text = app.dbc.text(1)
    app.dbc.commit(text.replace("(0.5,0)", "(0.25,0)"), "agent:x", "factor halved", base=1)
    assert "+ SG_ MotorSpeed" in app.dbc.diff(1, 2)
    with pytest.raises(ValueError):
        app.dbc.commit(text, "agent:y", "outdated", base=1)
    with pytest.raises(Exception):
        app.dbc.commit("BO_ broken", "agent:y", "invalid", base=2)
    assert app.dbc.restore(1, "human")["rev"] == 3
    assert app.dbc.text(3) == text and len(app.dbc.history()) == 3


SHORT = """
from ecu_loop.emulator import every
DURATION = 2.5
@every(10)
def powertrain(net):
    net.send("Drive", Drive_BZ=net.counter("d"), MotorSpeed=net.ramp((0, 0), (1.2, 3000), (2.4, 0)))
@every(100)
def motion(net):
    net.send("Motion", Speed=50)
"""


def loop(app, note=""):
    app.start_loop("agent:x", "short", note=note)
    end = time.time() + 10
    while app.run.running and time.time() < end:
        time.sleep(0.05)
    return app.run.report


def test_loop_finds_wrong_factor_and_confirms_fix(app):
    app.save_script("agent:x", "short", SHORT)
    first = loop(app)
    rpm = next(c for c in first["checks"] if c["signal"] == "Drive.MotorSpeed")
    assert first["state"] == "done" and not rpm["ok"] and rpm["ratio"] == pytest.approx(0.5, abs=0.02)
    app.dbc.commit(app.dbc.text(1).replace("(0.5,0)", "(0.25,0)"), "agent:x", "ratio 0.5")
    second = loop(app)
    assert all(c["ok"] and c["samples"] > 5 for c in second["checks"]), second
    app.session.flush()
    frames = app.store.rows(second["session"], "frames", limit=5000)
    sender = {f["sender"] for f in frames}
    assert {"emulator", "diagnostics", "ecu (simulated)"} == sender
    assert any(f["origin"] == "short:powertrain · DBC r2" for f in frames)
    drive = [f for f in frames if f["can_id"] == 0x100]
    assert 225 <= len(drive) <= 251
    start = next(e for e in app.store.rows(second["session"], "events") if e["kind"] == "run_start")
    end = next(e for e in app.store.rows(second["session"], "events") if e["kind"] == "run_end")
    assert end["actor"] == "agent:x" and end["detail"]["checks"] == second["checks"]
    assert start["detail"]["source"] == SHORT and start["detail"]["dbc_rev"] == 2
    assert {"Drive.MotorSpeed · sent", "Drive.MotorSpeed · uds"} <= app.store.series(second["session"]).keys()


def test_missing_message_sets_dtc(app):
    app.save_script("human", "short", SHORT.replace('net.send("Motion", Speed=50)', "pass"))
    report = loop(app)
    assert "U0121" in [d["sae"] for d in report["dtcs"]["new"]]


def test_script_error_is_reported(app):
    app.save_script("human", "short", SHORT.replace("Speed=50", "Wrong=1"))
    report = loop(app)
    assert report["state"] == "error" and "Wrong" in report["error"]


def test_sessions_and_paths(client):
    sid = client.get("/api/state", headers=client.human).json()["session"]
    client.post("/api/uds", json={"request": "22F190"}, headers=client.human)
    assert client.get("/api/sessions", headers=client.human).json()[0]["counts"]["uds"] == 1
    assert "F1 90" in client.get(f"/api/sessions/{sid}/uds/csv", headers=client.human).text
    assert client.get("/api/sessions/..%5Cx/uds", headers=client.human).status_code in (400, 404)
    assert client.put("/api/scripts/emulation/..x", json={"source": ""}, headers=client.agent).status_code == 400


def wait_for(condition, seconds=4):
    end = time.time() + seconds
    while not condition() and time.time() < end:
        time.sleep(0.05)
    return condition()


def test_manual_signals_reach_ecu_and_are_logged(client, app):
    assert client.post("/api/signals", json={"values": {"Motion.Speed": 80}}, headers=client.human).status_code == 400
    assert client.post("/api/loop", json={"script": "manual"}, headers=client.human).json()["duration_s"] is None
    r = client.post("/api/signals", json={"values": {"Motion.Speed": 80, "Mode.DriveMode": 1}}, headers=client.human)
    assert r.json()["overrides"] == {"Motion.Speed": 80, "Mode.DriveMode": 1}
    assert wait_for(lambda: app.diag.read_did("human", "0x2002")["fields"][0]["value"] == 80)
    assert wait_for(lambda: any(c["signal"] == "Motion.Speed" and c["ok"] and c["read"] == 80 for c in app.run.report["checks"]))
    client.post("/api/signals", json={"values": {"Motion.Speed": None}}, headers=client.agent)
    assert wait_for(lambda: app.diag.read_did("human", "0x2002")["fields"][0]["value"] == 0)
    sid = app.run.report["session"]
    report = client.delete("/api/loop", headers=client.human).json()
    assert report["state"] == "stopped"
    app.session.flush()
    events = [e for e in app.store.rows(sid, "events") if e["kind"] == "signals_set"]
    assert [(e["actor"], e["detail"]["values"]) for e in events] == [("human", {"Motion.Speed": 80, "Mode.DriveMode": 1}), ("agent:test", {"Motion.Speed": None})]
    frames = app.store.rows(sid, "frames", limit=5000)
    assert any(f["origin"] == "manual:Motion · DBC r1 · manual: Speed" for f in frames)
    counters = [int(f["data"][3:5], 16) & 15 for f in frames if f["can_id"] == 0x100]
    assert len(counters) >= 5 and counters == [i % 16 for i in range(len(counters))]


@pytest.mark.parametrize("values,code", [({"Motion.Speed": 1e6}, 400), ({"Motion.Speed": -1}, 400), ({"Motion.Nope": 1}, 404), ({"Nope.Speed": 1}, 404)])
def test_bad_manual_value_changes_nothing(client, app, values, code):
    app.start_loop("human", "manual")
    r = client.post("/api/signals", json={"values": {"Mode.DriveMode": 1} | values}, headers=client.human)
    assert r.status_code == code
    assert app.run.emulator.net.overrides == {} and app.run.running


def test_override_wins_over_script_and_ends_with_run(app):
    app.save_script("human", "short", SHORT)
    app.start_loop("human", "short")
    app.set_signals("human", {"Motion.Speed": 20})
    assert wait_for(lambda: app.run.emulator.net.sent.get("Motion.Speed", (0, 0))[1] == 20)
    app.run.stop()
    app.start_loop("human", "short")
    assert app.run.emulator.net.overrides == {}


def test_manual_signals_go_idle_when_ui_disappears(client, app):
    app.start_loop("human", "manual")
    with client.websocket_connect("/api/live") as ws:
        ws.send_text("human")
        ws.receive_text()
        app.set_signals("human", {"Motion.Speed": 80})
        app.set_signals("agent:x", {"Mode.DriveMode": 1})
        time.sleep(0.5)
        assert app.run.emulator.net.overrides["Motion.Speed"] == 80
    assert wait_for(lambda: app.run.emulator.net.overrides["Motion.Speed"] == 0, 6)
    assert app.run.emulator.net.overrides["Mode.DriveMode"] == 1 and app.run.running


def test_agent_needs_bus_access_on_real_bus(client, app):
    app.agent_allowed = False  # state after connecting to a real adapter
    assert client.post("/api/loop", json={"script": "manual"}, headers=client.agent).status_code == 403
    assert client.post("/api/agent-access", json={"approve": True}, headers=client.agent).status_code == 403
    client.post("/api/agent-access", json={"approve": True}, headers=client.human)
    assert client.post("/api/loop", json={"script": "manual"}, headers=client.agent).status_code == 200
    client.post("/api/agent-access", json={"approve": False}, headers=client.human)
    assert not app.run.running
    app.start_loop("human", "manual")
    assert client.post("/api/signals", json={"values": {"Motion.Speed": 1}}, headers=client.agent).status_code == 403


def test_contradicting_findings_stay_side_by_side(client, app):
    new = {"topic": "signal.Drive.MotorSpeed.factor", "statement": "UDS reads half of what was sent", "value": "0.25",
           "source": {"kind": "measurement", "ref": "run speed_ramp, ratio 0.5"}, "confidence": "high"}
    added = client.post("/api/findings", json=new, headers=client.agent).json()
    assert added["author"] == "agent:test" and added["session"] == app.session.id and added["simulated"]
    assert added["conflicts_with"] == ["P2"]
    client.post("/api/findings/P2/review", json={"status": "refuted", "reason": "see F1"}, headers=client.human)
    log = {f["id"]: f for f in client.get("/api/findings", headers=client.agent).json()}
    assert log["P2"]["status"] == "refuted" and log["P2"]["value"] == "0.5" and log["P2"]["reviews"][0]["author"] == "human"
    assert log["F1"]["conflicts_with"] == []
    assert len(app.findings.path.read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.parametrize("change", [{"source": {"kind": "file", "ref": " "}}, {"source": {"kind": "rumour", "ref": "x"}}, {"confidence": "sure"}, {"topic": ""}])
def test_finding_without_traceable_source_is_rejected(client, change):
    good = {"topic": "a", "statement": "b", "source": {"kind": "web", "ref": "https://example.org"}, "confidence": "low"}
    assert client.post("/api/findings", json=good | change, headers=client.agent).status_code == 400
    assert client.post("/api/findings/F9/review", json={"status": "open", "reason": "x"}, headers=client.agent).status_code == 404


def test_idle_values_count_as_sent(app):
    app.save_script("human", "bare", 'from ecu_loop.emulator import every\n\n@every(10)\ndef a(net):\n    net.send("Motion")\n')
    app.start_loop("human", "bare")
    assert wait_for(lambda: app.run.emulator.net.sent.get("Motion.Speed", (0, None))[1] == 0)


def test_profile_marks_blocked_routines(client, app):
    app.profile.data["routines"].append(app.profile.data["routines"][0] | {"id": "0xFF00", "actions": [{"label": "Start", "request": "31 01 FF 00", "fields": []}]})
    routines = client.get("/api/profile", headers=client.human).json()["routines"]
    assert [r["actions"][0]["blocked"] for r in routines] == [False, True]
    assert app.diag.read_did("human", "0x2001")["simulated"] is True


def test_switching_messages_shows_what_the_ecu_needs(client, app):
    assert client.post("/api/messages", json={"sending": {"Drive": False}}, headers=client.human).status_code == 400
    app.start_loop("human", "manual")
    active = lambda: {d["message_id"] for d in app.diag.read_dtcs("human")["dtcs"] if d["active"]}
    assert wait_for(lambda: active() == set())
    assert client.post("/api/messages", json={"sending": {"Drive": False}}, headers=client.human).json() == {"muted": ["Drive"]}
    assert wait_for(lambda: active() == {"0x100"})
    assert "Drive.MotorSpeed" not in app.run.emulator.net.sent and "Motion.Speed" in app.run.emulator.net.sent
    assert wait_for(lambda: "Drive.MotorSpeed" not in {c["signal"] for c in app.run.report["checks"]})
    client.post("/api/messages", json={"sending": {"Drive": True}}, headers=client.human)
    assert wait_for(lambda: active() == set())


def test_unknown_message_changes_nothing(client, app):
    app.start_loop("human", "manual")
    assert client.post("/api/messages", json={"sending": {"Drive": False, "Nope": False}}, headers=client.human).status_code == 404
    assert app.run.emulator.net.muted == frozenset()
