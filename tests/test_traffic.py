"""Evaluation of messages, the same for the live bus and for a log."""
from collections import deque

import cantools
import pytest

from ecu_loop.traffic import Decoder, Traffic, traces
from tests.test_app import app, client, wait_for  # noqa: F401

DBC = """VERSION ""
BU_: A B
BO_ 256 Mixed: 8 A
 SG_ Page M : 0|2@1+ (1,0) [0|3] "" B
 SG_ Small m0 : 4|4@1- (1,0) [-8|7] "" B
 SG_ Other m1 : 4|4@1+ (1,0) [0|15] "" B
 SG_ Motorola : 23|12@0+ (0.5,-10) [0|0] "V" B
 SG_ Late : 56|8@1+ (1,0) [0|255] "" B
VAL_ 256 Page 0 "first" 1 "second" ;
"""


def test_decoding_equals_cantools():
    db = cantools.database.load_string(DBC, "dbc")
    decoder, message = Decoder(db), db.messages[0]
    for data in (bytes(range(8)), bytes.fromhex("F0FFA5C300000080"), bytes.fromhex("81 00 7F F0 11 22 33 FF")):
        ours = {k: v[1] for k, v in decoder.values(256, False, data).items()}
        assert ours == message.decode(data, decode_choices=False)
    assert "Late" not in decoder.values(256, False, b"\x00\x00\x01\x02")


def test_range_seen_values_and_gaps():
    decoder = Decoder(cantools.database.load_string(DBC, "dbc"))
    frames = [(t, "bus", "", 256, 0, bytes([page | value << 4]) + bytes(7)) for t, page, value in ((0.0, 0, 3), (0.1, 0, 14), (0.3, 1, 9))]
    traffic = Traffic(decoder)
    traffic.add(frames[:2])
    traffic.add([*frames[2:], (0.4, "bus", "", 0x123, 0, b"\x01")])
    known, unknown = sorted(traffic.summary(), key=lambda m: m["id"] != 256)
    assert (known["count"], known["payloads"], known["gaps_ms"], known["name"]) == (3, 3, [100.0, 200.0], "Mixed")
    assert (known["signals"]["Small"]["min"], known["signals"]["Small"]["max"]) == (-2, 3)
    assert known["signals"]["Other"]["seen"] == [9] and known["signals"]["Page"]["seen"] == [0, 1]
    assert unknown["name"] is None and unknown["signals"] == {}
    course = traces(decoder, frames, ["Mixed.Small", "Mixed.Page"])
    assert [p[1] for p in course[0]["points"]] == [3, -2] and course[1]["choices"]["1.0" if "1.0" in course[1]["choices"] else "1"] == "second"
    with pytest.raises(KeyError):
        traces(decoder, frames, ["Mixed.Nothing"])


def test_live_and_log_agree(client, app):
    app.start_loop("human", "manual", diagnostic=None)
    sid = app.run.report["session"]
    assert wait_for(lambda: app.run.emulator.net.sent.get("Motion.Speed"))
    client.get("/api/traffic/live", headers=client.agent)
    app.set_signals("human", {"Motion.Speed": 80})
    assert wait_for(lambda: app.run.emulator.net.sent["Motion.Speed"][1] == 80)
    app.run.stop()
    live = client.get("/api/traffic/live", headers=client.agent).json()["messages"]
    log = client.get(f"/api/traffic/{sid}", headers=client.agent).json()["messages"]
    pick = lambda l: [(m["id"], m["sender"], m["count"], m["payloads"], m["signals"]) for m in l]
    assert pick(live) == pick(log)
    speed = next(m for m in log if m["name"] == "Motion")["signals"]["Speed"]
    assert (speed["min"], speed["max"]) == (0, 80)
    for where in ("live", sid):
        course = client.get(f"/api/traffic/{where}/signals?names=Motion.Speed", headers=client.agent).json()["signals"]
        assert course[0]["min"] == 0 and course[0]["max"] == 80
    assert client.get("/api/traffic/live/signals?names=No.Signal", headers=client.agent).status_code == 404


def test_older_frames_come_from_the_log(app):
    app.start_loop("human", "manual", diagnostic=None)
    app.bus.history = deque(app.bus.history, maxlen=20)
    before = app.bus.number
    assert wait_for(lambda: app.bus.number > before + 80)
    counted = sum(m["count"] for m in app.traffic("live")["messages"])
    app.run.stop()
    assert counted > 80


def test_codes_that_were_never_tested_are_no_faults(app):
    answer = app.diag._interpret(bytes.fromhex("1902FF"), bytes.fromhex("5902FF400002091000 0A10100001501000 0228".replace(" ", "")))
    assert [d["code"] for d in answer["dtcs"]] == ["0x400002", "0x100002"] and len(answer["untested"]) == 2
