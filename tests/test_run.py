"""Runs made of emulation, scenario and diagnostic script, and projects."""
from types import SimpleNamespace

import time

import pytest

from ecu_loop.app import App
from ecu_loop.server import create, digest
from tests.test_app import app, client, wait_for  # noqa: F401


def finish(app, seconds=15):
    assert wait_for(lambda: not app.run.running, seconds)
    app.session.flush()
    return app.run.report


SCENARIO = """
from ecu_loop.emulator import every
DURATION = 1.5
@every(10)
def up(net):
    net.set("Motion.Speed", net.ramp((0, 0), (1.5, 150)))
"""


def test_scenario_sits_between_emulation_and_hand(app):
    app.save_script("human", "up", SCENARIO, "scenario")
    app.start_loop("human", "vehicle", scenario="up", diagnostic=None)
    speed = lambda: app.run.emulator.net.sent.get("Motion.Speed", (0, 0))[1]
    assert wait_for(lambda: speed() > 20)
    app.set_signals("human", {"Motion.Speed": 7})
    assert wait_for(lambda: speed() == 7)
    report = finish(app)
    assert report["state"] == "done" and report["scenario"] == "up" and report["not_sent"] == []
    origins = {f["origin"] for f in app.store.rows(report["session"], "frames", limit=5000)}
    assert "vehicle:motion · DBC r1 · scenario: Speed" in origins and "vehicle:motion · DBC r1 · manual: Speed" in origins


def test_hold_freezes_the_scenario_but_not_the_messages(app):
    app.save_script("human", "up", SCENARIO, "scenario")
    app.start_loop("human", "vehicle", scenario="up", diagnostic=None)
    assert wait_for(lambda: app.run.emulator.net.t > 0.4)
    assert app.hold("human", True)["held"]
    time.sleep(0.15)
    net = app.run.emulator.net
    t, value, sent = net.t, net.sent["Motion.Speed"][1], net.sent["Motion.Speed"][0]
    time.sleep(2)
    assert app.run.running and net.t == t and net.sent["Motion.Speed"][1] == value and net.sent["Motion.Speed"][0] > sent + 1.5
    app.hold("human", False)
    report = finish(app)
    assert report["state"] == "done" and 1.3 < report["t"] <= 1.6


def test_scenario_switches_a_message_off(app):
    app.save_script("human", "off", SCENARIO.replace('net.set("Motion.Speed", net.ramp((0, 0), (1.5, 150)))', 'net.sending("Drive", False)'), "scenario")
    app.start_loop("human", "vehicle", scenario="off")
    assert wait_for(lambda: app.run.report["muted"] == ["Drive"])
    report = finish(app)
    assert "U0100" in [d["sae"] for d in report["faults"]["now"] if d["active"]]


DIAG = """
from ecu_loop.emulator import every
def start(diag):
    diag.note("begin")
@every(200)
def ask(diag):
    diag.state.setdefault("seen", []).append(diag.read("0xF190"))
def finish(diag):
    diag.note(len(diag.state["seen"]))
    diag.faults()
"""


def test_diagnostic_script_asks_during_the_run(app):
    app.save_script("human", "up", SCENARIO, "scenario")
    app.save_script("human", "ask", DIAG, "diagnostic")
    app.start_loop("human", "vehicle", scenario="up", diagnostic="ask")
    report = finish(app)
    assert report["state"] == "done", report
    notes = [e["detail"]["text"] for e in app.store.rows(report["session"], "events") if e["kind"] == "note"]
    assert notes[0] == "begin" and 4 <= int(notes[1]) <= 8
    uds = app.store.rows(report["session"], "uds")
    assert {u["actor"] for u in uds} == {"diagnostic script"} and uds[-1]["request"].startswith("19 02")


def test_error_in_diagnostic_script_is_reported(app):
    app.save_script("human", "up", SCENARIO, "scenario")
    app.save_script("human", "bad", DIAG.replace('"0xF190"', "nope"), "diagnostic")
    app.start_loop("human", "vehicle", scenario="up", diagnostic="bad")
    report = finish(app)
    assert report["state"] == "error" and "ask" in report["error"] and report["t"] > 1.3  # the emulator still ran to the end


def test_writing_diagnostic_script_needs_the_human(client, app):
    body = {"script": "vehicle", "diagnostic": "fresh_start"}
    for headers, extra in ((client.human, {}), (client.agent, {"confirmed": True})):
        r = client.post("/api/loop", json=body | extra, headers=headers)
        assert r.status_code == 403 and "14FFFFFF" in r.json()["detail"]
    assert client.post("/api/loop", json=body | {"confirmed": True}, headers=client.human).json()["writes"] == ["14FFFFFF"]
    assert wait_for(lambda: app.run.report["faults"])
    app.run.stop()


@pytest.mark.parametrize("source,text", [
    ('def start(diag):\n    diag.request("14FFFFFF")\n@every(1000)\ndef a(diag): pass', "not listed in WRITES"),
    ('WRITES = ["3101FF00"]\n@every(1000)\ndef a(diag): pass', "blocked")])
def test_undeclared_or_blocked_writes_are_refused(app, source, text):
    app.save_script("human", "sneaky", "from ecu_loop.emulator import every\n" + source, "diagnostic")
    if text == "blocked":
        with pytest.raises(ValueError, match=text):
            app.start_loop("human", "vehicle", diagnostic="sneaky", confirmed=True)
        return
    app.start_loop("human", "vehicle", diagnostic="sneaky", confirmed=True)
    assert wait_for(lambda: text in (app.run.report.get("diagnostic_error") or ""))
    app.run.stop()
    assert not any(f.data[1:2] == b"\x14" for f in app.bus.recent if f.dir == "tx")


def test_only_work_leaves_a_log_and_runs_are_numbered(client, app):
    logs = lambda: client.get("/api/sessions", headers=client.human).json()
    app.connect("human", "demo")
    app.connect("human", "demo")
    assert logs() == []
    app.save_script("human", "up", SCENARIO, "scenario")
    n = len(logs())
    for _ in range(2):
        app.start_loop("human", "vehicle", scenario="up", note="try")
        finish(app)
    app.uds("human", b"\x22\xf1\x90")
    out = logs()
    assert [x["number"] for x in out if x["kind"] == "run"] == [2, 1] and len(out) == n + 3
    run = next(x for x in out if x["kind"] == "run")
    assert run["end"]["state"] == "done" and run["start"]["scenario_source"] == SCENARIO and run["meta"]["note"] == "try"
    assert out[0]["kind"] == "hand" and out[0]["by_hand"] == 1


def test_reading_is_kept_with_meaning_and_compared(client, app):
    group = next(d["group"] for d in app.profile.items("dids") if d["id"] == "0x0600")
    read = lambda: [client.post("/api/uds", json={"request": "220600"}, headers=client.human), client.post("/api/readings", json={"group": group}, headers=client.human).json()][1]
    first = read()
    assert first["changed"] == [] and first["compared_with"] is None and first["values"][0]["fields"]
    app.uds("human", bytes.fromhex("2E06001234"), human=True)
    second = read()
    assert [(c["did"], c["now"]) for c in second["changed"]] == [("0x0600", "12 34")]
    assert len(client.get("/api/sessions", headers=client.human).json()[0]["readings"]) == 2
    assert "220600" in client.get("/api/answers", headers=client.human).json()


def test_projects_keep_their_setup(client, app, tmp_path):
    assert client.post("/api/projects", json={"name": "Second Bench", "profile": "demo"}, headers=client.agent).status_code == 403
    key = client.post("/api/projects", json={"name": "Second Bench", "profile": "demo"}, headers=client.human).json()["id"]
    assert client.post("/api/projects", json={"name": "second bench", "profile": "demo"}, headers=client.human).status_code == 400
    client.post("/api/connect", json={"profile": key}, headers=client.human)
    assert client.patch("/api/project", json={"scenario": "nope"}, headers=client.human).status_code == 404
    s = client.patch("/api/project", json={"emulation": "vehicle", "scenario": "speed_ramp"}, headers=client.human).json()
    assert s["project"] == key and s["setup"]["scenario"] == "speed_ramp"
    app.dbc.commit(app.dbc.text(1).replace("(0.5,0)", "(0.25,0)"), "human", "only here")
    app.close()
    again = App(tmp_path, [app.profiles["demo"].parent])
    assert again.project == key and again.setup["scenario"] == "speed_ramp" and again.dbc.history()[-1]["rev"] == 2
    again.connect("human", "demo")
    assert again.setup["scenario"] is None and again.dbc.history()[-1]["rev"] == 1
    again.close()


def test_old_workspace_is_taken_over(app, tmp_path):
    app.close()
    base = tmp_path / "old" / "demo" / "runs"
    base.mkdir(parents=True)
    (base / "mine.py").write_text("x = 1", encoding="utf-8")
    old = App(tmp_path / "old", [app.profiles["demo"].parent])
    assert [s["name"] for s in old.scripts()["emulation"]] == ["silent", "manual", "mine", "vehicle"] and old.scripts()["scenario"] and (base / "mine.py").exists()
    old.close()


def test_open_tab_survives_a_restart(app):
    from fastapi.testclient import TestClient
    c = TestClient(create(app, "new", "agent", [digest("old")]))
    code = lambda t: c.get("/api/state", headers={"X-Token": t}).status_code
    assert (code("old"), code("new"), code("other"), code(digest("old"))) == (200, 200, 401, 401)


QUICK_IDENTIFY = """
DURATION = 0
def start(diag):
    diag.listen(0.2)
    if diag.identify():
        diag.read_group("Coding")
"""


def test_identify_run_needs_only_read_access_and_never_writes(app):
    app.connect("human", "demo", mode="listen")
    app.save_script("human", "who", QUICK_IDENTIFY, "diagnostic")
    with pytest.raises(PermissionError, match="read access"):
        app.start_loop("human", "silent", diagnostic="who")
    app.connect("human", "demo", mode="read")
    app.start_loop("human", "silent", diagnostic="who")
    report = finish(app)
    assert report["state"] == "done", report["error"]
    assert report["identify"]["variant"] == "DEMO_001" and report["listen"]["seconds"] == 0.2
    frames = [bytes.fromhex(f["data"].replace(" ", "")) for f in app.store.rows(report["session"], "frames") if f["sender"] != "ecu (simulated)"]
    assert {f[1] for f in frames if f[0] >> 4 == 0} == {0x22}
    entry = next(x for x in app.store.list() if x["id"] == report["session"])
    assert entry["readings"][0]["group"] == "Coding"


def test_silence_ends_the_identify_run_after_one_request(app):
    app.save_script("human", "who", QUICK_IDENTIFY, "diagnostic")
    app.bus.adapter.rx = -1
    app.diag.timeout = 0.2
    app.start_loop("human", "silent", diagnostic="who")
    report = finish(app)
    assert report["identify"]["reachable"] is False and report["dtcs"] is None
    assert len(app.store.rows(report["session"], "uds")) == 1


def test_stop_interrupts_listening(app):
    app.save_script("human", "who", QUICK_IDENTIFY.replace("0.2", "10"), "diagnostic")
    app.start_loop("human", "silent", diagnostic="who")
    assert wait_for(lambda: app.run.report["activity"] == "Listening for 10 s")
    app.run.stop()
    assert finish(app, 3)["state"] == "stopped"


def test_silent_cannot_be_replaced(app):
    with pytest.raises(ValueError):
        app.save_script("human", "silent", SCENARIO)


def test_timeline_names_the_missing_message(app):
    source = SCENARIO.replace("1.5\n", "3\n").replace('net.set("Motion.Speed", net.ramp((0, 0), (1.5, 150)))', 'net.sending("Drive", not 0.5 < net.t < 2)')
    app.save_script("human", "gap", source, "scenario")
    app.save_script("human", "fast", DIAG.replace("diag.read(\"0xF190\")", "diag.faults()").replace('diag.note("begin")', "pass"), "diagnostic")
    app.start_loop("human", "vehicle", scenario="gap", diagnostic="fast")
    line = [x for x in finish(app)["timeline"] if x["sae"] == "U0100"]
    active = next(x for x in line if x["state"] == "active" and x["off"])
    assert active["off"] == ["Drive"] and 0.9 < active["t"] < 1.7
    assert line[-1]["state"] == "stored" and line[-1]["off"] == []


def test_new_project_starts_with_identification(app):
    assert (app.setup["emulation"], app.setup["scenario"], app.setup["diagnostic"]) == ("silent", None, "identify")
    app.connect("human", "demo", mode="read")
    app.start_loop("human", "silent", diagnostic="identify")
    report = finish(app)
    assert report["identify"]["variant"] == "DEMO_001" and report["listen"] is None and report["dtcs"] is None


def test_preview_shows_what_the_scripts_do(client):
    client.patch("/api/project", json={"emulation": "vehicle", "scenario": "message_dropout"}, headers=client.human)
    show = client.get("/api/preview", headers=client.human).json()
    assert show["scenario"]["off"]["Drive"][0] == pytest.approx(3, abs=0.1) and {"name": "motion", "every_ms": 100, "messages": ["Motion"]} in show["emulation"]["tasks"]
    client.patch("/api/project", json={"scenario": "speed_ramp"}, headers=client.human)
    assert max(p[1] for p in client.get("/api/preview", headers=client.human).json()["scenario"]["curves"]["Drive.MotorSpeed"]) == 6000


def test_preview_shows_a_broken_script_instead_of_failing(client, app):
    app.save_script("human", "bad", SCENARIO.replace("Motion.Speed", "Motion.Nope"), "scenario")
    app.configure("human", scenario="bad")
    assert "Motion.Nope" in client.get("/api/preview", headers=client.human).json()["scenario"]["error"]


def test_every_run_starts_clean(app):
    app.start_loop("human", "vehicle", diagnostic=None)
    app.set_signals("human", {"Motion.Speed": 7})
    first = app.run.report["session"]
    assert wait_for(lambda: app.bus.overview())
    app.run.stop()
    app.start_loop("human", "silent", diagnostic=None)
    second = app.run.report
    assert second["session"] != first and second["overrides"] == {} and second["muted"] == []
    assert not [m for m in app.bus.overview() if m["sender"] == "emulator"]
    app.run.stop()
    assert not [f for f in app.store.rows(second["session"], "frames") if f["sender"] == "emulator"]
    assert app.store.rows(first, "frames")


ECU_MESSAGE = """
BO_ 513 Status: 2 Demo
 SG_ Long M : 7|1@1+ (1,0) [0|1] "" Vehicle
 SG_ Kind m0 : 0|3@1+ (1,0) [0|7] "" Vehicle

"""


def test_messages_of_the_ecu_are_shown_but_not_sent(app, client):
    text = app.dbc.text(1)
    app.dbc.commit(text.replace("BO_ 257 ", ECU_MESSAGE.lstrip() + "BO_ 257 ", 1), "human", "The ECU sends its status")
    shown = {m["name"]: m for m in client.get("/api/dbc", headers=client.agent).json()["messages"]}
    assert shown["Status"]["from_ecu"] and not shown["Motion"]["from_ecu"]
    assert {s["name"]: s["mux"] for s in shown["Status"]["signals"]} == {"Long": None, "Kind": ["Long", [0]]}
    app.start_loop("human", "manual", diagnostic=None)
    assert wait_for(lambda: {"Drive", "Motion", "Mode"} <= app.run.emulator.net.messages)
    assert "Status" not in app.run.emulator.net.messages
    app.run.stop()


def test_progress_text_ends_with_the_reading(app):
    """It used to stay at "Reading coding, 13 of 13" until the run ended."""
    app.save_script("human", "who", QUICK_IDENTIFY.replace("DURATION = 0", "DURATION = 20").replace("def start", "@every(50)\ndef go").replace(
        "    diag.listen(0.2)", '    if diag.state.get("done"):\n        return\n    diag.state["done"] = True\n    diag.listen(0.2)').replace(
        "\nDURATION", "\nfrom ecu_loop.emulator import every\nDURATION", 1), "diagnostic")
    app.start_loop("human", "silent", diagnostic="who")
    assert wait_for(lambda: app.run.report["identify"])
    assert wait_for(lambda: app.run.report["activity"] is None and any(r["group"] == "Coding" for x in app.store.list() for r in x["readings"]))
    assert app.run.report["state"] == "running"
    app.run.stop()


CHECK = """
from ecu_loop.emulator import every
def start(diag):
    diag.sending("Motion", False)
@every(50)
def go(diag):
    if diag.state.get("done"):
        return
    diag.state["done"] = True
    diag.wait(0.3)
    diag.state["quiet"] = diag._run.emulator.net.sent.get("Motion.Speed")
    diag.sending("Motion", True)
    diag.signal("Motion.Speed", 42)
    diag.wait(0.4)
    diag.result(f"quiet {diag.state['quiet']}, now {diag._run.emulator.net.sent['Motion.Speed'][1]:g}", True)
    diag.end()
"""


def test_script_controls_messages_reports_and_ends_the_run(app):
    app.save_script("human", "check", CHECK, "diagnostic")
    app.start_loop("human", "manual", diagnostic="check")
    report = finish(app)
    assert report["state"] == "done", report
    assert [(r["text"], r["ok"]) for r in report["results"]] == [("quiet None, now 42", True)]


def test_codes_tell_untested_from_passed(app):
    from ecu_loop.diag_script import Diag
    answer = app.diag._interpret(bytes.fromhex("1902FF"), bytes.fromhex("5902FF 400002 09 10000A 10 100001 50 100002 28".replace(" ", ""))) | {"t": 0}
    run = SimpleNamespace(diag=SimpleNamespace(read_dtcs=lambda actor: answer), faults_read=lambda r: None)
    assert Diag(run).codes() == {"0x400002": "active", "0x100002": "stored", "0x10000A": "untested", "0x100001": "untested"}


def test_script_reads_what_the_ecu_sends(app):
    app.start_loop("human", "manual", diagnostic=None)
    run = app.run
    assert run.received("Motion.Speed") is None  # our own frames do not count
    m = run.emulator.net._db.get_message_by_name("Motion")
    signals = {s.name: s.minimum or 0 for s in m.signals} | {"Speed": 33}
    app.bus._received(m.frame_id, m.is_extended_frame, m.encode(signals, strict=False))
    assert run.received("Motion.Speed") == 33
    run.stop()


def test_state_holds_the_last_read_fault_memory(app):
    app.diag.fault_memory = None
    r = app.diag.read_dtcs("human")
    memory = app.state()["fault_memory"]
    assert memory["t"] == r["t"] and memory["untested"] == len(r["untested"])
    assert [(d["code"], d["active"]) for d in memory["codes"]] == [(d["code"], d["active"]) for d in r["dtcs"]]
    app.diag.request("human", b"\x19\x02\x01")  # another mask lists only a part
    assert app.state()["fault_memory"]["t"] == r["t"]


def test_writes_stub_authorises_only_requests_that_begin_with_it():
    """A short WRITES entry like "2722" covers a key whose bytes are known only at run time, nothing else."""
    from ecu_loop.diag_script import Diag
    sent = []
    run = SimpleNamespace(diag=SimpleNamespace(request=lambda who, payload, human: sent.append(payload.hex().upper())))
    diag = Diag(run, allowed=["2722", "2E060084"])
    diag.request("2722D4503E62")  # a security key: allowed by the stub
    diag.request("2E060084")      # exact value: allowed
    assert sent == ["2722D4503E62", "2E060084"]
    for refused in ("2723AABB", "2E0600C5", "2724"):  # other sub-function, other value, a key stub not declared
        with pytest.raises(PermissionError):
            diag.request(refused)
