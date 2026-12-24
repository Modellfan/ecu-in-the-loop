"""MCP server for AI agents. Forwards calls to the running local interface."""
import json
import os

import httpx
from mcp.server import MCPServer

from .app import ROOT

mcp = MCPServer("ecu-in-the-loop", instructions=(
    "Tools for an ECU on the test bench. Writing services wait for approval by the human. "
    "A project holds the DBC, scripts and logs. A run combines an emulation script (cyclic messages), an optional scenario (changes over time) and a "
    "diagnostic script (what is asked meanwhile). Loop: change one of them and say why, start run_loop, evaluate loop_report and, if a microphone recorded, sound, use dbc_restore if it got worse."))


def call(method, path, body=None, **params):
    config = json.loads((ROOT / "private" / "agent.json").read_text(encoding="utf-8"))
    r = httpx.request(method, config["url"] + "/api" + path, json=body, params={k: v for k, v in params.items() if v is not None},
                      headers={"X-Token": config["token"], "X-Actor": os.environ.get("ECU_LOOP_AGENT", "mcp")}, timeout=30)
    if r.is_error:
        return {"error": r.json().get("detail", r.text)}
    return r.json()


@mcp.tool()
def status() -> dict:
    """Connection, profile, variant, active run and pending approvals."""
    return call("GET", "/state")


@mcp.tool()
def definitions() -> dict:
    """All DIDs, trouble codes and routines of the selected variant."""
    return call("GET", "/profile")


@mcp.tool()
def uds_request(request_hex: str, reason: str) -> dict:
    """UDS request as hex, e.g. '22 F1 9E'. Writing services return approval_required and wait for the human."""
    return call("POST", "/uds", {"request": request_hex, "reason": reason})


@mcp.tool()
def approvals() -> list | dict:
    """State and result of the requested approvals."""
    return call("GET", "/approvals")


@mcp.tool()
def bus_messages() -> dict:
    """Messages on the bus with sender, origin and cycle time."""
    return call("GET", "/bus")


@mcp.tool()
def bus_summary(session: str = "live") -> dict:
    """Every message of the live bus or of a log with count, cycle and, read with the DBC, the smallest and largest value of each signal.
    session: "live" or the ID of a log. Start here to see what changed during a run."""
    return call("GET", f"/traffic/{session}")


@mcp.tool()
def signal_course(names: list[str], session: str = "live", last_s: float | None = None) -> dict:
    """Course of signals over time from the recorded frames, e.g. ["AGA_01.AGA_Verstaerker_Mute"]. Thinned to at most 200 points per signal."""
    return call("GET", f"/traffic/{session}/signals", names=",".join(names), last=last_s, points=200)


@mcp.tool()
def dbc_read(rev: int | None = None) -> dict:
    """DBC revisions and signals. With rev: the full text and the diff to its predecessor."""
    return call("GET", f"/dbc/{rev}" if rev else "/dbc")


@mcp.tool()
def dbc_commit(text: str, message: str, base_rev: int) -> dict:
    """New DBC revision. message: hypothesis and evidence. base_rev: the revision you edited."""
    return call("POST", "/dbc", {"text": text, "message": message, "base": base_rev})


@mcp.tool()
def dbc_restore(rev: int) -> dict:
    """Brings an old revision back as a new revision."""
    return call("POST", f"/dbc/{rev}/restore")


@mcp.tool()
def run_scripts() -> dict:
    """All scripts of the project with source, by kind: emulation, scenario, diagnostic."""
    return call("GET", "/scripts")


@mcp.tool()
def run_script_save(kind: str, name: str, source: str) -> dict:
    """Saves a script. kind: emulation (net.send), scenario (net.set, net.sending) or diagnostic (diag.read, diag.faults). All use @every(ms) functions."""
    return call("PUT", f"/scripts/{kind}/{name}", {"source": source})


@mcp.tool()
def run_loop(script: str, note: str, scenario: str | None = None, diagnostic: str = "standard", dbc_rev: int | None = None) -> dict:
    """Starts a run: send vehicle messages, let the diagnostic script ask the ECU, compare the fault memory. script 'silent' sends nothing, 'manual' keeps all DBC messages alive until loop_stop."""
    return call("POST", "/loop", {"script": script, "scenario": scenario, "diagnostic": diagnostic, "note": note, "dbc_rev": dbc_rev})


@mcp.tool()
def loop_report() -> dict | None:
    """Result of the active or last run. sounds: when a sound started or stopped and what was sent at that moment, while a microphone records.
    prompt: a question waiting for the human. answers: what the human answered."""
    return call("GET", "/loop")


@mcp.tool()
def loop_hold(on: bool) -> dict:
    """on=True freezes the scenario while messages keep running, on=False continues."""
    return call("POST", "/loop/hold", {"approve": on})


@mcp.tool()
def ask_human(text: str, confirm: bool = False, unit: str | None = None, choices: list[str] | None = None) -> dict:
    """Asks the human at the bench during a run, in a dialog. confirm=True: to do something by hand ("Press the button"), answered with done or not done.
    unit: a number is wanted, e.g. "mA". choices: one of these. Otherwise a text. Returns at once: the answer appears under answers in loop_report.
    Until then the time of the scripts stands still, messages keep running."""
    return call("POST", "/loop/questions", {"text": text, "confirm": confirm, "unit": unit, "choices": choices})


@mcp.tool()
def loop_stop() -> dict | None:
    """Stops the active run."""
    return call("DELETE", "/loop")


@mcp.tool()
def set_signals(values: dict[str, float | None]) -> dict:
    """Overrides signals of the active run, e.g. {"Drive.MotorSpeed": 3000}. None hands a signal back to the script.

    To hear the effect, wait a second and read status()["instruments"]["microphone"]["now"]: sound yes or no, main tone, dB above the background.
    """
    return call("POST", "/signals", {"values": values})


@mcp.tool()
def findings() -> list | dict:
    """Evidence log: findings with source, confidence, reviews and conflicts_with. Read it before you state something."""
    return call("GET", "/findings")


@mcp.tool()
def finding_add(topic: str, statement: str, source_kind: str, source_ref: str, confidence: str, value: str | None = None, method: str | None = None) -> dict:
    """Logs a finding. topic: stable key such as 'signal.Drive.MotorSpeed.factor'; the same topic with another value shows up as a conflict.
    For the DBC use message.<ID or name>.name, .layout, .cycle_ms, .crc or .comment, and signal.<message>.<signal>.layout. method: how it was checked.

    source_kind: file, can_log, measurement, web, dbc, inference or person. source_ref: file and position, link, session. confidence: high, medium or low.
    """
    return call("POST", "/findings", {"topic": topic, "statement": statement, "value": value, "confidence": confidence, "method": method,
                                      "source": {"kind": source_kind, "ref": source_ref}})


@mcp.tool()
def dbc_evidence(rev: int) -> dict:
    """For every message and signal of a DBC revision: verified, source, candidate or conflict, with the findings behind it."""
    return call("GET", f"/dbc/{rev}/evidence")


@mcp.tool()
def finding_review(finding_id: str, status: str, reason: str) -> dict:
    """Marks a finding as confirmed, refuted or open. The old state stays in the log."""
    return call("POST", f"/findings/{finding_id}/review", {"status": status, "reason": reason})


@mcp.tool()
def sessions() -> list | dict:
    """All logs of the project: runs and work by hand."""
    return call("GET", "/sessions")


@mcp.tool()
def session_rows(session_id: str, table: str, limit: int = 200, offset: int = 0, sender: str | None = None, can_id_hex: str | None = None) -> list | dict:
    """Rows of a session. table: frames, uds, events or samples."""
    return call("GET", f"/sessions/{session_id}/{table}", limit=limit, offset=offset, sender=sender, can_id=can_id_hex)


@mcp.tool()
def sound(session_id: str) -> dict | None:
    """What the microphone heard during a run: when there was sound, how loud, which main tone, the signals sent at its start and the signals it follows.

    None: no recording. status()["instruments"] tells whether the browser of the human can record. The virtual ECU makes no sound, such recordings are the room.
    Level and main tone over time are in session_rows(table="samples") as "Sound level" (dBFS) and "Main tone" (Hz). "audio" is the WAV file on this computer.
    """
    return call("GET", f"/sessions/{session_id}/sound")


@mcp.tool()
def sound_spectrum(session_id: str, at_s: float, count: int = 8) -> dict:
    """The strongest tones in Hz and dBFS at a time of the run, for example at_s=12.5. Shows the harmonics behind the main tone."""
    return call("GET", f"/sessions/{session_id}/spectrum", at=at_s, count=count)


@mcp.tool()
def bench_check(seconds: float = 5.0) -> dict:
    """First contact: listens, then identifies the variant and reads the fault memory. Never writes. A connection that only listens skips the reading."""
    return call("POST", "/bench-check", {"seconds": seconds})


@mcp.tool()
def set_messages(sending: dict[str, bool]) -> dict:
    """Switches messages of the active run on or off, e.g. {"Drive": false}, to find out which ones the ECU needs."""
    return call("POST", "/messages", {"sending": sending})


def main():
    mcp.run()


if __name__ == "__main__":
    main()
