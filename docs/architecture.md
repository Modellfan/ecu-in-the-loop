# Architecture

```
web/ (PWA) ──HTTP, WebSocket──┐
                              ├─ server.py ─ app.py ─┬─ emulator.py     emulation script, scenario, manual signals
AI agent ─ mcp_server.py ─HTTP┘                      ├─ diagnostics.py  ISO-TP, UDS, approvals
                                                     ├─ loop.py         run = emulator + diagnostic script + comparison
                                                     ├─ diag_script.py  what the ECU is asked during a run
                                                     ├─ dbc_store.py    DBC revisions
                                                     ├─ findings.py     log of findings
                                                     ├─ bench.py        first contact, reading only
                                                     └─ session.py      SQLite log per run or work by hand
                                                            │
                                    bus.py ─ SLCAN adapter or virtual ECU (sim_ecu.py)
```

CAN simulation, diagnostics, run scripts and measurement logging are separate modules. They only meet in `loop.py`.

- **Sender:** every frame passes through `bus.py` with a sender: `emulator`, `diagnostics`, `ecu (simulated)` or `bus` for
  received frames. The origin names script, function, DBC revision and signals set by hand.
- **Actors:** `human`, `agent:<name>` or `system`. The human token is only in the link printed at start, the agent token is in
  `private/agent.json`. Both are new at every start. Hashes of the last ten human tokens
  are kept in `private/browser_tokens.json`, so that open browser tabs and bookmarks survive a restart. Delete the file to lock them out.
- **Access:** each connection has one of the levels `listen`, `read` or `full`. `bus.py` checks the sender, `diagnostics.py` the service.
  A higher level needs a new connection by the human.
- **Service levels:** reading services run at once. Writing services need an approval. Everything else is blocked,
  including erase and programming routines.
- **Who sets a signal:** the hand wins over the scenario, the scenario over the emulation script. On hold the time of the scripts stands still, but
  the cyclic calls go on, so counters and checksums stay valid.
- **Diagnostic scripts** run in their own thread and never delay the emulator. Writing requests outside `WRITES` are refused, and the human confirms
  `WRITES` at the start of each run.
- **Messages on the bus** are evaluated by `traffic.py`, for the live bus and for a log alike: count, cycle, range of every signal. The live bus keeps its last 20,000
  frames in memory and is evaluated step by step, older ones come from the log.
- **Checks by a diagnostic script**: `diag.codes()` tells passed, active and untested codes apart, `diag.received` gives a signal the ECU sent, `diag.sending` and `diag.signal` change what is sent,
  `diag.result` adds a line to the result, `diag.end` ends the run.
- **Questions to the human** come from `prompts.py`. Diagnostic scripts wait with `diag.confirm` and `diag.ask`. Emulation and scenario scripts must not wait, there
  `net.confirm` and `net.ask` return None until the answer is there. Agents use `ask_human`. Only the human can answer. While a question is open the run is on hold.
- **Projects** live in `private/workspace/<project>`: `project.json`, `dbc`, `scripts`, `sessions`, `readings.jsonl`, findings. The remembered interface is only offered,
  a real bus is never opened without a click. A `runs` folder of earlier versions is copied to `scripts/emulation` and left in place.
- **Pictures on the Main page** come from `emulator.preview`, which runs the scripts against a bus that goes nowhere. The emulation script `silent` sends
  nothing, so such runs only need read access.
- **Evidence in the DBC view** comes from `evidence.py`. A finding belongs to a message or signal if its topic names it, for example `message.0x0A8.layout`.
  Only a review or a measurement on real hardware gives the filled tick. A check of an older revision expires when that part of the DBC changes.
- **Instruments** measure next to the CAN bus. The browser owns the microphone, measures level and main tone every 0.1 s (`web/sound.js`) and sends both with the
  audio to `instruments.py`. Values go into the samples of the run, audio into `<log>.wav` beside it, at most 30 minutes. Only the page of the human can switch it
  on, agents read the evaluation. The filters for speech are off. The reference is the silence measured just before the run, sound starts 10 dB above it.
- **Logs** appear with the first action, so connecting alone leaves nothing behind.
- **Manual signals:** a value set by hand stays until it is released. If the last browser disappears, those signals return to
  their idle values after 3 seconds and the messages keep running.
- **Findings:** an append-only JSON Lines file per project. Entries on the same topic with different values are marked as a
  conflict until one of them is refuted.
- **All scripts are Python code** and run with the rights of the app. Only connect agents you trust with that.

## Checksums

`ecu_loop/crc.py` has the CRC-8 with one constant per counter value that public projects describe for VAG messages.
The constants per message are in `crc` of the profile, 16 bytes in hex per message, and every emulation script uses them.
