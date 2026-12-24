"""What the DBC view says about origin and checks."""
import pytest

from ecu_loop.app import ROOT, App


@pytest.fixture
def app(tmp_path):
    a = App(tmp_path, [ROOT / "profiles"])
    yield a
    a.close()


def add(app, topic, kind="dbc", confidence="high", value=None, **more):
    return app.add_finding("human", {"topic": topic, "statement": "x", "value": value, "source": {"kind": kind, "ref": "r"}, "confidence": confidence, **more})


def drive(app, rev=None):
    return next(m for m in app.evidence(rev)["messages"] if m["name"] == "Drive")


def test_message_is_as_good_as_its_weaker_part(app):
    key = f"message.0x{drive(app)['id']:03X}"
    assert drive(app)["level"] == "candidate"
    add(app, key + ".name", "file")
    assert drive(app)["level"] == "candidate"
    layout = add(app, "message.Drive.layout", method="Compared by script")
    found = drive(app)
    assert found["level"] == "source" and found["about"]["layout"]["findings"][0]["method"] == "Compared by script"
    app.review_finding("human", layout["id"], "confirmed", "Seen on the bench")
    assert drive(app)["about"]["layout"]["level"] == "verified" and drive(app)["level"] == "source"
    app.review_finding("human", layout["id"], "refuted", "Wrong")
    assert drive(app)["level"] == "candidate"


def test_simulated_results_and_comments_verify_nothing(app):
    add(app, "message.Drive.layout", "measurement")
    add(app, "message.Drive.comment", "person", "low")
    found = drive(app)
    assert found["level"] == "candidate" and found["about"]["comment"]["level"] is None


def test_conflict_is_visible(app):
    add(app, "message.Drive.name", "file", value="Drive")
    add(app, "message.Drive.name", "web", "low", value="Other")
    assert drive(app)["level"] == "conflict"


def test_check_expires_when_the_dbc_changes(app):
    done = add(app, "signal.Drive.MotorSpeed.layout")
    app.review_finding("human", done["id"], "confirmed", "Read back")
    assert drive(app)["signals"]["MotorSpeed"]["level"] == "verified"
    rev, _ = app.dbc.load()
    text = app.dbc.text(rev)
    line = next(x for x in text.splitlines() if " MotorSpeed " in x and x.strip().startswith("SG_"))
    app.dbc.commit(text.replace(line, line.replace("(", "(9", 1)), "human", "other factor")
    assert drive(app)["signals"]["MotorSpeed"]["level"] == "candidate" and drive(app)["signals"]["MotorSpeed"]["about"]["layout"]["findings"][0]["stale"]
    assert drive(app, rev)["signals"]["MotorSpeed"]["level"] == "verified"
