# Architecture

```
web/ (PWA) ──HTTP, WebSocket──┐
                              ├─ server.py ─ app.py ─┬─ emulator.py     run scripts, manual signals
AI agent ─ mcp_server.py ─HTTP┘                      ├─ diagnostics.py  ISO-TP, UDS, approvals
                                                     ├─ loop.py         run = emulator + readback + comparison
                                                     ├─ dbc_store.py    DBC revisions
                                                     ├─ findings.py     log of findings
                                                     ├─ bench.py        first contact, reading only
                                                     └─ session.py      SQLite log per session
                                                            │
                                    bus.py ─ SLCAN adapter or virtual ECU (sim_ecu.py)
```

CAN simulation, diagnostics, run scripts and measurement logging are separate modules. They only meet in `loop.py`.

- **Sender:** every frame passes through `bus.py` with a sender: `emulator`, `diagnostics`, `ecu (simulated)` or `bus` for
  received frames. The origin names script, function, DBC revision and signals set by hand.
- **Actors:** `human`, `agent:<name>` or `system`. The human token is only in the link printed at start, the agent token is in
  `private/agent.json`. Both are new at every start.
- **Access:** each connection has one of the levels `listen`, `read` or `full`. `bus.py` checks the sender, `diagnostics.py` the service.
  A higher level needs a new connection by the human.
- **Service levels:** reading services run at once. Writing services need an approval. Everything else is blocked,
  including erase and programming routines.
- **Manual signals:** a value set by hand wins over the script. If the last browser disappears, those signals return to
  their idle values after 3 seconds and the messages keep running.
- **Findings:** an append-only JSON Lines file per profile. Entries on the same topic with different values are marked as a
  conflict until one of them is refuted.
- **Run scripts are Python code** and run with the rights of the app. Only connect agents you trust with that.

## Checksums

`ecu_loop/crc.py` has the CRC-8 with one constant per counter value that public projects describe for VAG messages.
The constants per message belong into the run script.
