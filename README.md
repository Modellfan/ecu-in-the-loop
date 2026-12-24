<img src="web/icon.svg" width="72" alt="">

# ECU-in-the-Loop

Understand an unknown ECU on the test bench. The tool puts the ECU between a scripted vehicle network and a UDS diagnostic
client: it sends signals on the CAN bus, reads back what the ECU made of them, and compares trouble codes before and after.
You work in a web app, an AI agent works through the same interface, and everything is logged with its sender.

> Test bench only. Never connect it to a vehicle that is being driven.

## Status

Tested against a built-in virtual ECU (`profiles/demo`, fictional). **Not yet tested with a real CAN adapter or a real ECU.**

| Page | What it does |
|---|---|
| Main | One run at a glance: vehicle emulator, ECU and diagnostic manager, drawn as a picture, with prepared runs, Run, Hold and Stop, the result and charts |
| Diagnostics | Read identifiers, trouble codes and codings, run output tests. The answer appears in the row. *Read all* saves the values with their meaning and compares them with the last time |
| Control | Set signals with sliders, switch messages on and off, and watch the fault memory react next to it. Pin what you need, note what you hear or see |
| Runs | Every run with setup, result, charts and full log, next to what was read by hand. Load the setup of an old run again, export as CSV |
| Project | Everything a run is built from: ECU definitions, interface, DBC revisions (bit layout with live values, text, history), live bus, scripts and findings with source and confidence |

Prepared runs name a goal, the scripts and what to look for. The first one always only listens and reads. A run combines three scripts. Any scenario works with any emulation script that sends the messages it names.

| Script | Task |
|---|---|
| Emulation | Sends the messages of the vehicle, each at its own cycle time |
| Scenario (optional) | Changes signals over time, for example a speed ramp. *Hold* freezes it while messages keep running |
| Diagnostic (optional) | Asks the ECU meanwhile. Requests that write have to be declared and are confirmed before the run |

## Start

Windows: double-click `start.cmd`. The first start sets everything up and needs [Python](https://www.python.org/downloads/) 3.11 or newer.
Everywhere:

```sh
python -m venv .venv
.venv/Scripts/pip install -e .[test]     # Linux and macOS: .venv/bin/pip
.venv/Scripts/python -m ecu_loop.server
```

The browser opens with the last used project and a virtual ECU. The first prepared run on the Main page identifies the ECU without writing. A real bus
(SLCAN adapter, for example CANable) always starts with listening. See [docs/bench.md](docs/bench.md).

| Access | What the app may send |
|---|---|
| Listen only | No frame |
| Read only | UDS services 0x22, 0x19 and 0x3E. Everything else is refused before it reaches the bus |
| Full access | Emulator, control and output tests. Writing UDS services ask first |

## AI agents

`ecu-loop-mcp` is an MCP server for the running app. Register it in your agent, for Claude Code:

```sh
claude mcp add ecu-loop -- /path/to/ecu-in-the-loop/.venv/Scripts/ecu-loop-mcp
```

The agent can read, revise the DBC, write scripts, start and hold runs, set signals and record findings. Writing UDS services wait for
your approval in the web app. On a real bus you also allow the agent once per connection. Security access and flash programming
are blocked for everybody.

## Your own ECU

A profile is a folder with `profile.json` (variants, DIDs, trouble codes, routines, checks; optional `known_frames`, `pins`, `tips`, `default_run`, `plan`), `start.dbc` and scripts in `scripts/emulation`, `scripts/scenario` and `scripts/diagnostic`.
A project starts as a copy of them and then has its own DBC, scripts, findings and runs.
Copy `profiles/demo` to `private/profiles/<id>`; `private/` is ignored by Git. `tools/build_catalogue.py` builds a profile
from ODX/MCD databases you already have, see [docs/extraction.md](docs/extraction.md).

## Documents

- [REQUIREMENTS.md](REQUIREMENTS.md), [DECISIONS.md](DECISIONS.md), [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md)
- [docs/architecture.md](docs/architecture.md), [docs/extraction.md](docs/extraction.md), [docs/data-policy.md](docs/data-policy.md)

This repository contains no manufacturer data. License: [GPL-3.0](LICENSE). The patch in `patches/` applies to
[mcd-diag-rs](https://github.com/bri3d/mcd-diag-rs) and stays under its BSD-3-Clause license.
