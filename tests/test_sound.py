"""Microphone: recording on the clock of the run, evaluation, and who may do what."""
import base64
import math
import struct
import wave

import pytest

from ecu_loop.instruments import Ear, evaluate, spectrum
from tests.test_app import app, client, wait_for  # noqa: F401

RATE = 48000


def tone(hz, seconds, volume=0.3):
    return struct.pack(f"<{int(RATE * seconds)}h", *(int(32767 * volume * math.sin(2 * math.pi * hz * i / RATE)) for i in range(int(RATE * seconds))))


def follows_speed():
    """10 s: speed rises from second 2 on, the sound is on from 4 to 8 and its tone rises with the speed."""
    t0, steps = 1000.0, range(100)
    speed = lambda t: max(0.0, t - 2) * 10
    on = lambda t: 4 <= t < 8
    return {("sent", "Motion.Speed"): [(t0 + i / 10, speed(i / 10)) for i in steps], ("sent", "Motion.Speed_BZ"): [(t0 + i / 10, i % 16) for i in steps],
            ("sent", "Motion.Gear"): [(t0, 1.0)],
            ("microphone", "Sound level"): [(t0 + i / 10 + .05, -30.0 if on(i / 10) else -70.0 + i % 3) for i in steps],
            ("microphone", "Main tone"): [(t0 + i / 10 + .05, 300 + 5 * speed(i / 10)) for i in steps if on(i / 10)]}


def test_finds_the_sound_and_what_it_follows():
    r = evaluate(follows_speed(), [{"background_db": -69.0, "background_before_run": True, "device": "Test"}], 1000.0)
    assert r["heard"] and len(r["intervals"]) == 1
    part = r["intervals"][0]
    assert part["start_s"] == pytest.approx(4, abs=0.11) and part["duration_s"] == pytest.approx(4, abs=0.11)
    assert part["loudest_above_background_db"] == 39 and part["signals_at_start"] == {"Motion.Speed": pytest.approx(20, abs=1.1)}
    assert [f["signal"] for f in r["follows"]] == ["Motion.Speed"] and r["follows"][0]["tone"] > 0.99


def test_silence_is_no_sound_and_no_relation():
    data = follows_speed()
    data["microphone", "Sound level"] = [(t, -70.0 + i % 3) for i, (t, _) in enumerate(data["microphone", "Sound level"])]
    del data["microphone", "Main tone"]
    r = evaluate(data, [], 1000.0)
    assert not r["heard"] and r["intervals"] == [] and r["follows"] == [] and r["background_before_run"] is False
    assert evaluate({}, []) is None


def test_spectrum_names_the_tones(tmp_path):
    with wave.open(str(tmp_path / "a.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        a, b = (struct.unpack("<24000h", tone(f, .5, v)) for f, v in ((440, .5), (1234, .05)))
        w.writeframes(struct.pack("<24000h", *(x + y for x, y in zip(a, b))))
    r = spectrum(tmp_path / "a.wav", 0.1, 2)
    assert [t["hz"] for t in r["tones"]] == [pytest.approx(440, abs=1), pytest.approx(1234, abs=1)]
    assert r["tones"][0]["db"] == pytest.approx(-6, abs=1.5) and r["tones"][1]["db"] == pytest.approx(-26, abs=1.5)
    with pytest.raises(ValueError):
        spectrum(tmp_path / "a.wav", 5)


def test_recording_belongs_to_the_run(app, client):
    human, agent = {"X-Token": "human"}, {"X-Token": "agent"}
    app.start_loop("human", "vehicle", diagnostic=None)
    sid = app.run.report["session"]
    start = {"session": sid, "recorder": "a", "rate": RATE, "device": "Test", "background": -70.0, "before_run": True}
    assert client.post("/api/microphone/start", json=start, headers=agent).status_code == 403
    assert client.post("/api/microphone/start", json=start, headers=human).status_code == 200
    assert client.post("/api/microphone/start", json=start | {"recorder": "b"}, headers=human).status_code == 400
    t = app.session.t0
    chunk = {"recorder": "a", "values": [[t + i / 10, -20.0, 440.0] for i in range(5)], "pcm": base64.b64encode(tone(440, .5)).decode()}
    assert client.post("/api/microphone/sound", json=chunk | {"values": [[t, None, 1.0]]}, headers=human).status_code == 400
    assert client.post("/api/microphone/sound", json=chunk, headers=human).json() == {"recording": True}
    app.run.stop()
    assert wait_for(lambda: not app.run.running)
    assert client.post("/api/microphone/sound", json=chunk, headers=human).json() == {"recording": False}
    assert client.post("/api/microphone/start", json=start | {"recorder": "c"}, headers=human).status_code == 400
    r = client.get(f"/api/sessions/{sid}/sound", headers=agent).json()
    assert r["heard"] and r["intervals"][0]["tone_hz"] == 440 and r["simulated"] and r["audio"].endswith(".wav")
    at = r["recording_starts_s"] + 0.1
    assert client.get(f"/api/sessions/{sid}/spectrum", params={"at": at}, headers=agent).json()["tones"][0]["hz"] == pytest.approx(440, abs=1)
    audio = client.get(f"/api/sessions/{sid}/audio", headers=agent)
    assert audio.content[:4] == b"RIFF" and len(audio.content) == 44 + RATE
    assert client.get(f"/api/sessions/{sid}/audio").status_code == 401
    assert client.get("/api/state", headers=agent).json()["instruments"]["microphone"]["state"] == "off"


def test_a_log_without_microphone_has_no_sound(app, client):
    app.start_loop("human", "vehicle", diagnostic=None)
    sid = app.run.report["session"]
    app.run.stop()
    assert client.get(f"/api/sessions/{sid}/sound", headers={"X-Token": "agent"}).json() is None
    assert client.get(f"/api/sessions/{sid}/audio", headers={"X-Token": "agent"}).status_code == 404


def test_ear_ignores_a_click_and_short_gaps():
    ear, levels = Ear(-70), [-70] * 5 + [-30] + [-70] * 5 + [-30] * 6 + [-70] * 3 + [-30] * 4 + [-70] * 8
    changes = [c for i, level in enumerate(levels) if (c := ear.hear(i, level, 500))]
    assert changes == [(11, True), (24, False)]


def test_ear_finds_its_own_background():
    ear = Ear(None)
    assert not any(ear.hear(i, -60.0 + i % 3, None) for i in range(20)) and ear.background == -60
    assert ear.now["sound"] is False


def test_sound_is_kept_with_what_was_set(app, client):
    human, agent = {"X-Token": "human"}, {"X-Token": "agent"}
    app.start_loop("human", "vehicle", diagnostic=None)
    sid = app.run.report["session"]
    client.post("/api/microphone/start", json={"session": sid, "recorder": "a", "rate": RATE, "background": -70.0, "before_run": True}, headers=human)
    app.set_signals("human", {"Motion.Speed": 7})
    t = app.session.t0
    hear = lambda first, level: client.post("/api/microphone/sound", json={"recorder": "a", "values": [[t + (first + i) / 10, level, 620.0] for i in range(6)]}, headers=human)
    hear(0, -30.0)
    now = client.get("/api/state", headers=agent).json()["instruments"]["microphone"]["now"]
    assert now["sound"] and now["tone_hz"] == 620 and now["above_background_db"] == 40
    hear(6, -70.0)
    on, off = client.get("/api/loop", headers=agent).json()["sounds"]
    assert on["sound"] and on["hand"] == {"Motion.Speed": 7} and on["tone_hz"] == 620 and not off["sound"]
    app.run.stop()
    assert client.get("/api/state", headers=agent).json()["instruments"]["microphone"]["now"] is None
    kinds = [e["kind"] for e in app.store.rows(sid, "events")]
    assert "sound_on" in kinds and "sound_off" in kinds
