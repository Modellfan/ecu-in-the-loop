"""Local interface for the user interface and AI agents. Both use the same endpoints.

Two tokens separate the roles: the human token only appears in the browser link. The agent token
is stored in private/agent.json and can neither approve requests nor enable transmitting. Of earlier
human tokens only hashes are kept, so that open browser tabs survive a restart.
"""
import argparse
import asyncio
import base64
import hashlib
import json
import secrets
import socket
import sys
import threading
import webbrowser
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool, StrictFloat, StrictInt

from .app import ROOT, App
from .bus import serial_ports
from .diagnostics import level


class Uds(BaseModel):
    request: str
    reason: str = ""
    confirmed: bool = False


class Connect(BaseModel):
    profile: str
    port: str | None = None
    bitrate: int | None = None
    mode: str | None = None
    remember: bool = True


class Bench(BaseModel):
    seconds: float = 5.0
    read: bool = True


class Decision(BaseModel):
    approve: bool


class Question(BaseModel):
    text: str
    confirm: bool = False
    unit: str | None = None
    choices: list[str] | None = None


class Answer(BaseModel):
    value: StrictBool | StrictInt | StrictFloat | str | None = None


class Commit(BaseModel):
    text: str
    message: str
    base: int


class Setup(BaseModel):
    emulation: str | None = None
    scenario: str | None = None
    diagnostic: str | None = None


class Project(BaseModel):
    name: str
    profile: str


class Reading(BaseModel):
    group: str
    since: float = 0.0


class Script(BaseModel):
    source: str


class Start(BaseModel):
    script: str
    scenario: str | None = None
    diagnostic: str | None = "standard"
    confirmed: bool = False
    dbc_rev: int | None = None
    note: str = ""


class Signals(BaseModel):
    values: dict[str, float | None]


class Messages(BaseModel):
    sending: dict[str, bool]


class Source(BaseModel):
    kind: str
    ref: str


class Finding(BaseModel):
    topic: str
    statement: str
    value: str | None = None
    source: Source
    confidence: str
    method: str | None = None
    session: str | None = None
    dbc_rev: int | None = None


class Review(BaseModel):
    status: str
    reason: str


class Recording(BaseModel):
    session: str
    recorder: str
    rate: int
    device: str = ""
    background: float | None = None
    before_run: bool = False


class Sound(BaseModel):
    recorder: str
    values: list[list[float | None]] = Field(max_length=600)
    pcm: str = Field("", max_length=8_000_000)  # 16 bit mono, base64


class Instrument(BaseModel):
    state: str = Field(max_length=20)
    device: str | None = Field(None, max_length=200)
    text: str | None = Field(None, max_length=300)


class Note(BaseModel):
    note: str = ""


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create(app, human_token, agent_token, earlier=()):
    """`earlier`: hashes of human tokens from previous starts."""
    @asynccontextmanager
    async def life(_):
        yield
        app.close()

    api = FastAPI(title="ECU-in-the-Loop", lifespan=life)

    def role(token, name="agent"):
        if secrets.compare_digest(token.encode(), human_token.encode()) or any(secrets.compare_digest(digest(token), x) for x in earlier):
            return "human"
        if secrets.compare_digest(token.encode(), agent_token.encode()):
            return "agent:" + "".join(c for c in name if c.isalnum() or c in "-_ .")[:40]
        return None

    def actor(x_token: str = Header(""), x_actor: str = Header("agent")):
        who = role(x_token, x_actor)
        if not who:
            raise HTTPException(401, "Token missing or wrong. Open the link from the start window.")
        return who

    def human(who: str = Depends(actor)):
        if who != "human":
            raise HTTPException(403, "Only the human in the user interface may do this")
        return who

    @api.exception_handler(Exception)
    @api.exception_handler(ValueError)
    @api.exception_handler(KeyError)
    @api.exception_handler(PermissionError)
    async def failed(_: Request, exc: Exception):
        code = 403 if isinstance(exc, PermissionError) else 404 if isinstance(exc, KeyError) else 400 if isinstance(exc, (ValueError, SyntaxError)) else 500
        return JSONResponse({"detail": f"Not found: {exc.args[0]}" if code == 404 and exc.args else str(exc) or type(exc).__name__}, code)

    @api.get("/api/state")
    def state(_=Depends(actor)):
        return app.state()

    @api.get("/api/profile")
    def profile(_=Depends(actor)):
        routines = [r | {"actions": [a | {"blocked": level(bytes.fromhex(a["request"])) == "blocked"} for a in r["actions"]]}
                    for r in app.profile.items("routines")]
        return {"dids": app.profile.items("dids"), "dtcs": app.profile.items("dtcs"), "routines": routines}

    @api.post("/api/variant/{variant}")
    def variant(variant: str, who=Depends(actor)):
        app.select_variant(who, variant)
        return app.state()

    @api.get("/api/findings")
    def findings(_=Depends(actor)):
        return app.findings.list()

    @api.post("/api/findings")
    def finding_add(body: Finding, who=Depends(actor)):
        return app.add_finding(who, body.model_dump())

    @api.post("/api/findings/{number}/review")
    def finding_review(number: str, body: Review, who=Depends(actor)):
        return app.review_finding(who, number, body.status, body.reason)

    @api.post("/api/projects")
    def project_new(body: Project, who=Depends(human)):
        return {"id": app.create_project(who, body.name, body.profile)}

    @api.patch("/api/project")
    def project_setup(body: Setup, who=Depends(actor)):
        app.configure(who, **body.model_dump(exclude_unset=True))
        return app.state()

    @api.get("/api/preview")
    def preview(_=Depends(actor)):
        return app.preview()

    @api.get("/api/answers")
    def answers(_=Depends(actor)):
        return app.answers

    @api.post("/api/readings")
    def reading(body: Reading, who=Depends(actor)):
        return app.reading(who, body.group, body.since)

    @api.get("/api/ports")
    def ports(_=Depends(actor)):
        return serial_ports()

    @api.post("/api/connect")
    def connect(body: Connect, who=Depends(human)):
        app.connect(who, body.profile, port=body.port, bitrate=body.bitrate, mode=body.mode, remember=body.remember)
        return app.state()

    @api.post("/api/agent-access")
    def agent_access(body: Decision, _=Depends(human)):
        app.allow_agent(body.approve)
        return app.state()

    @api.post("/api/uds")
    def uds(body: Uds, who=Depends(actor)):
        return app.uds(who, bytes.fromhex(body.request), reason=body.reason, human=who == "human" and body.confirmed)

    @api.post("/api/bench-check")
    def bench_check(body: Bench, who=Depends(actor)):
        return app.bench_check(who, body.seconds, body.read)

    @api.get("/api/approvals")
    def approvals(_=Depends(actor)):
        return list(app.diag.approvals.values())

    @api.post("/api/approvals/{number}")
    def decide(number: int, body: Decision, _=Depends(human)):
        return app.diag.decide(number, body.approve)

    @api.get("/api/bus")
    def bus(_=Depends(actor)):
        return {"messages": app.bus.overview(), "recent": [f.json() for f in list(app.bus.recent)[-100:]]}

    # The live bus and every log are evaluated the same way: sid is "live" or the ID of a log
    @api.get("/api/traffic/{sid}")
    def traffic(sid: str, _=Depends(actor)):
        return app.traffic(sid)

    @api.get("/api/traffic/{sid}/signals")
    def traffic_signals(sid: str, names: str, last: float | None = None, points: int = 1500, _=Depends(actor)):
        return app.traces(sid, [n for n in names.split(",") if n], last, max(10, min(points, 5000)))

    @api.get("/api/dbc")
    def dbc(_=Depends(actor)):
        return {"history": app.dbc.history(), **app.dbc.describe()}

    @api.get("/api/dbc/{rev}")
    def dbc_text(rev: int, _=Depends(actor)):
        return {"rev": rev, "text": app.dbc.text(rev), "diff": app.dbc.diff(rev - 1, rev) if rev > 1 else ""}

    @api.get("/api/dbc/{rev}/evidence")
    def dbc_evidence(rev: int, _=Depends(actor)):
        return app.evidence(rev)

    @api.post("/api/dbc")
    def dbc_commit(body: Commit, who=Depends(actor)):
        entry = app.dbc.commit(body.text, who, body.message, base=body.base)
        app.session.event(who, "dbc_revision", **entry)
        return entry

    @api.post("/api/dbc/{rev}/restore")
    def dbc_restore(rev: int, who=Depends(actor)):
        entry = app.dbc.restore(rev, who)
        app.session.event(who, "dbc_revision", **entry)
        return entry

    @api.get("/api/scripts")
    def scripts(_=Depends(actor)):
        return app.scripts()

    @api.put("/api/scripts/{kind}/{name}")
    def save(kind: str, name: str, body: Script, who=Depends(actor)):
        app.save_script(who, name, body.source, kind)
        return {"saved": name}

    @api.post("/api/loop")
    def loop(body: Start, who=Depends(actor)):
        return app.start_loop(who, body.script, body.dbc_rev, body.note, scenario=body.scenario, diagnostic=body.diagnostic, confirmed=body.confirmed)

    @api.get("/api/loop")
    def loop_state(_=Depends(actor)):
        return app.run.report if app.run else None

    @api.post("/api/loop/hold")
    def loop_hold(body: Decision, who=Depends(actor)):
        return app.hold(who, body.approve)

    @api.post("/api/loop/questions")
    def question(body: Question, who=Depends(actor)):
        return app.ask(who, body.text, body.unit, body.choices, body.confirm)

    @api.post("/api/loop/questions/{number}")
    def answer(number: int, body: Answer, _=Depends(human)):
        return app.answer(number, body.value)

    @api.delete("/api/loop")
    def loop_stop(_=Depends(actor)):
        if app.run:
            app.run.stop()
        return app.run.report if app.run else None

    @api.get("/api/signals")
    def signal_list(rev: int | None = None, _=Depends(actor)):
        out, checked = app.dbc.describe(rev), app.profile.data.get("pins") or [c["signal"] for c in app.profile.data.get("checks", [])]
        known = {f"{m['name']}.{s['name']}" for m in out["messages"] for s in m["signals"]}
        out["suggested"] = [s for s in checked if s in known]
        return out

    @api.post("/api/signals")
    def signals(body: Signals, who=Depends(actor)):
        return app.set_signals(who, body.values)

    @api.post("/api/messages")
    def messages(body: Messages, who=Depends(actor)):
        return app.set_messages(who, body.sending)

    @api.get("/api/sessions")
    def sessions(_=Depends(actor)):
        app.session.flush()
        return app.store.list()

    @api.post("/api/sessions")
    def session_new(body: Note, who=Depends(actor)):
        return {"id": app.new_session(who, body.note)}

    @api.get("/api/sessions/{sid}/series")
    def series(sid: str, _=Depends(actor)):
        if sid == app.session.id:
            app.session.flush()
        return app.store.series(sid)

    # The microphone belongs to the browser of the human. Agents get the evaluation, they cannot switch it on.
    @api.post("/api/microphone")
    def microphone(body: Instrument, _=Depends(human)):
        app.microphone.report(body.state, body.device, body.text)
        return app.microphone.status

    @api.post("/api/microphone/start")
    def microphone_start(body: Recording, _=Depends(human)):
        app.record(body.session, body.recorder, body.rate, body.device, body.background, body.before_run)
        return {"recording": True}

    @api.post("/api/microphone/sound")
    def microphone_sound(body: Sound, _=Depends(human)):
        return {"recording": app.microphone.add(body.recorder, body.values, base64.b64decode(body.pcm))}

    @api.get("/api/sessions/{sid}/sound")
    def sound(sid: str, _=Depends(actor)):
        if sid == app.session.id:
            app.session.flush()
        return app.store.sound(sid)

    @api.get("/api/sessions/{sid}/spectrum")
    def tones(sid: str, at: float, count: int = 8, _=Depends(actor)):
        return app.store.spectrum(sid, at, count)

    @api.get("/api/sessions/{sid}/audio")
    def audio(sid: str, _=Depends(actor)):
        return FileResponse(app.store.recording(sid), media_type="audio/wav")

    @api.get("/api/sessions/{sid}/{table}")
    def rows(sid: str, table: str, limit: int = 500, offset: int = 0, sender: str | None = None, can_id: str | None = None, _=Depends(actor)):
        return app.store.rows(sid, table, limit=limit, offset=offset, sender=sender, can_id=int(can_id, 16) if can_id else None)

    @api.get("/api/sessions/{sid}/{table}/csv")
    def export(sid: str, table: str, _=Depends(actor)):
        return Response("\ufeff" + app.store.export_csv(sid, table), media_type="text/csv")

    @api.websocket("/api/live")
    async def live(ws: WebSocket):
        await ws.accept()
        screen = False
        try:
            who = role(await asyncio.wait_for(ws.receive_text(), 5))
            if not who:
                return await ws.close(4401)
            if screen := who == "human":
                app.screen(+1)
            while True:
                sent = dict(app.run.emulator.net.sent) if app.run and app.run.running else {}
                await ws.send_text(json.dumps({"state": app.state(), "messages": app.bus.overview(),
                                               "sent": {k: v[1] for k, v in sent.items()}}))
                await asyncio.sleep(0.25)
        except Exception:  # browser closed or reloaded
            pass
        finally:
            if screen:
                app.screen(-1)

    @api.middleware("http")
    async def revalidate(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-cache"  # otherwise browsers keep an old user interface after an update
        return response

    api.mount("/", StaticFiles(directory=ROOT / "web", html=True))
    return api


def main():
    import uvicorn
    parser = argparse.ArgumentParser(prog="ecu-loop", description="Start ECU-in-the-Loop")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", args.port)) == 0:
            parser.error(f"Port {args.port} is in use. Choose another one with --port.")
    human_token, agent_token = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    private = ROOT / "private"
    private.mkdir(exist_ok=True)
    url = f"http://127.0.0.1:{args.port}"
    known = private / "browser_tokens.json"
    earlier = json.loads(known.read_text(encoding="utf-8")) if known.exists() else []
    known.write_text(json.dumps((earlier + [digest(human_token)])[-10:]), encoding="utf-8")
    (private / "agent.json").write_text(json.dumps({"url": url, "token": agent_token}), encoding="utf-8")
    print(f"User interface: {url}/#token={human_token}", flush=True)
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, [f"{url}/#token={human_token}"]).start()
    uvicorn.run(create(App(), human_token, agent_token, earlier), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
