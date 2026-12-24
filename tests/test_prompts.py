"""Questions of scripts and agents to the human."""
from tests.test_app import app, client, wait_for  # noqa: F401

DIAG = """
from ecu_loop.emulator import every
DURATION = 1
@every(100)
def steps(diag):
    if not diag.state.setdefault("asked", False):
        diag.state["asked"] = True
        diag.note(diag.confirm("Switch it on"))
        diag.note(diag.ask("Current", unit="mA"))
"""
SCENARIO = """
from ecu_loop.emulator import every
DURATION = 1
@every(20)
def step(net):
    if net.confirm("Press the button"):
        net.set("Motion.Speed", 50)
"""


def answer(client, value, who=None):
    q = client.get("/api/loop", headers=client.human).json()["prompt"]
    return client.post(f"/api/loop/questions/{q['id']}", json={"value": value}, headers=who or client.human)


def test_diagnostic_script_waits_for_the_human(client, app):
    app.save_script("human", "hand", DIAG, "diagnostic")
    app.start_loop("human", "vehicle", diagnostic="hand")
    assert wait_for(lambda: app.run.report["prompt"])
    assert app.run.report["held"] and app.run.report["prompt"]["kind"] == "confirm"
    before, count = app.run.report["t"], len(app.bus.recent)
    assert wait_for(lambda: len(app.bus.recent) > count + 5 or len(app.bus.recent) == 400)  # messages keep running
    assert abs(app.run.report["t"] - before) < 0.05
    assert client.post("/api/loop/hold", json={"approve": False}, headers=client.human).status_code == 400
    assert answer(client, True, client.agent).status_code == 403
    assert answer(client, "yes").status_code == 400
    assert answer(client, True).status_code == 200
    assert wait_for(lambda: (app.run.report["prompt"] or {}).get("kind") == "number")
    assert answer(client, True).status_code == 400
    assert answer(client, 12.5).status_code == 200
    assert wait_for(lambda: not app.run.running)
    app.session.flush()
    report = app.run.report
    assert report["state"] == "done" and report["prompt"] is None and [a["answer"] for a in report["answers"]] == [True, 12.5]
    kinds = [e["kind"] for e in app.store.rows(report["session"], "events")]
    assert kinds.count("question") == kinds.count("answer") == 2


def test_scenario_asks_once_and_goes_on(client, app):
    app.save_script("human", "hand", SCENARIO, "scenario")
    app.start_loop("human", "vehicle", scenario="hand", diagnostic=None)
    assert wait_for(lambda: app.run.report["prompt"])
    assert answer(client, True).status_code == 200
    assert wait_for(lambda: app.run.emulator.net.sent.get("Motion.Speed", (0, 0))[1] == 50)
    assert wait_for(lambda: not app.run.running)
    assert app.run.report["state"] == "done" and len(app.run.report["answers"]) == 1


def test_stop_ends_an_open_question(app):
    app.save_script("human", "hand", DIAG, "diagnostic")
    app.start_loop("human", "vehicle", diagnostic="hand")
    assert wait_for(lambda: app.run.report["prompt"])
    app.run.stop()
    assert app.run.report["state"] == "stopped" and app.run.report["prompt"] is None and not app.run.report["error"]


def test_agent_asks_and_human_answers(client, app):
    ask = lambda: client.post("/api/loop/questions", json={"text": "Which sound?", "choices": ["hum", "beep"]}, headers=client.agent)
    assert ask().status_code == 400
    app.start_loop("human", "manual", diagnostic=None)
    app.agent_allowed = False
    assert ask().status_code == 403
    app.agent_allowed = True
    assert ask().status_code == 200 and app.run.report["held"]
    assert answer(client, "roar").status_code == 400
    assert answer(client, "hum").status_code == 200
    assert not app.run.report["held"] and app.run.report["answers"][0]["answer"] == "hum"
    app.run.stop()
