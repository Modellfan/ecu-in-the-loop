# Requirements

Status: `draft` (not confirmed by the owner), `approved`, `implemented` (built, checked in simulation), `verified` (acceptance criteria met on real hardware
or fully testable without it). All wishes come from the owner, the wording and criteria are proposals.

| ID | Requirement | Acceptance | Status |
|---|---|---|---|
| REQ-001 | The app connects to a CAN bus through a USB adapter (SLCAN) and only transmits after explicit permission. | Listen-only by default; frames of a real bus appear with ID, data and cycle time | implemented, no hardware test |
| REQ-002 | Every known UDS function of the selected variant is available by button and shows the decoded answer with raw bytes. | DIDs, trouble codes, routines and output tests of a profile are listed; NRC and timeout are shown | implemented |
| REQ-003 | Variants are never merged. Every definition shows its evidence. | Changing the variant changes the lists; status visible per entry | implemented |
| REQ-004 | A vehicle network emulator sends messages in time rasters from 1 ms, driven by scripts with ramps and steps. | Rasters 10, 100 and 1000 ms run at once; worst delay is reported | implemented, timing on real bus open |
| REQ-005 | Signals can be controlled by slider, number and button while messages keep running. | Value appears in the next frame; invalid values are refused and change nothing; release returns to the script | implemented |
| REQ-006 | The sender and origin of every message are traceable. | Log and live view name sender, script, DBC revision and manual signals | implemented |
| REQ-007 | The DBC is revised with a reason and can be restored. | Each revision has author, reason, diff; restoring creates a new revision | implemented |
| REQ-008 | A run compares sent signals with UDS readback and trouble codes before and after. | Report names deviation, ratio, new and vanished codes; chart shows both lines | implemented |
| REQ-009 | Runs and work by hand are stored, shown, filtered and exported. | Connecting alone leaves no entry; a reopened entry shows all frames, UDS and events; CSV export | implemented |
| REQ-010 | Agents can use all functions through an interface, with approval for writing. | MCP tools cover the pages; writing request waits for the human | implemented |
| REQ-011 | Findings are logged with source, confidence, author and time. Contradictions are visible. | Entry without source is refused; two values on one topic are marked until one is refuted | implemented |
| REQ-012 | If the user interface disappears, manual signals go to idle values. | Test closes the last connection and sees idle values | implemented |
| REQ-013 | The understood network emulation can be exported to run on a microcontroller in the vehicle conversion. | Open, see Q-002 and Q-005 | draft |
| REQ-014 | CAN logs of a vehicle can be imported, played back and compared with the DBC. | Open: formats, which bus, which messages to leave out | draft |
| REQ-015 | Existing DBC files and web sources can serve as references for signals. | Findings name them as source (done); comparison view open | draft |
| REQ-017 | First contact with an ECU is guided and cannot write. | The script `identify` does it; only identifiers are read; other services are refused below the user interface; silence ends the attempt after one request | implemented, no hardware test |
| REQ-018 | The user sees what the connection allows before clicking. | Locked functions are greyed out with the reason and a way to unlock them | implemented |
| REQ-019 | Changing something and seeing the reaction of the ECU happen on one page. | Control shows the fault memory next to the signals, marks changes and names the missing message; single messages can be switched off; an observation is saved with the setup it was made with | implemented |
| REQ-020 | Knowledge from outside helps at the step where it is needed. | A profile can name expected messages, tips and warnings per identifier; the run result and Control show them | implemented |
| REQ-021 | A project holds definitions, interface, DBC, scripts, findings and logs. | Two projects with the same ECU do not influence each other; setup survives a restart; a real bus is never opened without a click | implemented |
| REQ-022 | A run combines emulation, scenario and diagnostic script and can be held. | Hand wins over scenario, scenario over emulation; on hold values stand still and messages keep running | implemented |
| REQ-023 | A diagnostic script works during the run and cannot write unnoticed. | Undeclared or blocked writing requests are refused; declared ones need the human before each run | implemented |
| REQ-024 | Values read in one go are documented with their meaning. | Read all stores name, value, unit and raw bytes and names changes since the last record of the same variant | implemented |
| REQ-025 | The first run of a project identifies the ECU. | Emulation `silent` and diagnostic script `identify` are preselected; only reading services are sent | implemented |
| REQ-026 | The DBC is shown as a picture. | Bytes as rows, bits as columns, signals as named blocks with live values; unknown messages of the bus appear with the bits that change; text and history remain | implemented |
| REQ-027 | A run shows when the fault memory changed. | Time, code, state, switched off messages and scenario values are listed | implemented |
| REQ-028 | The DBC view shows where each message and signal comes from and how it was checked. | Tick, source, method, confidence, reviews and comments per message; documented and verified on the ECU look different; simulated results verify nothing | implemented |
| REQ-029 | The app records and evaluates the sound the ECU makes. | Play switches the microphone on, the end of the run switches it off; start, loudness, tone and related signals are in the result; works for runs of agents; a missing microphone does not stop a run | implemented, tested with an artificial tone |
| REQ-030 | The microphone can be tested without a run. | Test shows level and spectrum, says what was heard and plays it back | implemented |
| REQ-031 | While signals are changed the app shows whether the ECU makes a sound. | Control shows sound or quiet, main tone and the values set when it last changed; the same is in the report of the run and open to agents | implemented, tested with an artificial tone |
| REQ-032 | A script or an agent can ask the human to do something by hand or to enter a value during a run. | Dialog with done/not done, number, choice or text; the time of the scripts waits, messages keep running; question and answer are in the log and the report | verified by tests |
| REQ-033 | The header shows at a glance whether a run is active and whether the AI agent may use the bus. | Tinted header during a run, other tint on hold; agent symbol free or behind bars, a click changes it | implemented |
| REQ-034 | Messages on the live bus and in the log can be opened to see their signals. | Each message known to the DBC shows signal, value with its text, and meaning, updated live; messages the ECU itself sends are marked in the DBC by its node and never sent by the generated script | verified by tests |
| REQ-035 | Main shows next to emulator and diagnostics what matters on the live bus. | CAN logger with the key signals the ECU reports, its messages with cycle time, silent and unknown ones | implemented |
| REQ-036 | The live bus and the messages of a log are evaluated in the same view. | Both list each message with count, cycle and signals; each signal shows its value and the range or the values seen, computed from every frame | verified by tests |
| REQ-037 | Signals of recorded messages can be plotted. | One or more signals ticked in the list appear below each other on one time axis, live and for a log | implemented |
| REQ-038 | A diagnostic script can check whether the ECU accepts what is sent. | It switches messages on, tells untested codes from passed and active ones, changes signals step by step, states its results and ends the run | verified by tests |
| REQ-039 | Main shows in the diagnostic manager what the ECU reports about itself. | Signals the ECU sends on its own, and a list to unfold with every active trouble code and the time it was read, whoever read it. The CAN logger only shows messages | verified by tests, display checked in the browser |
| REQ-016 | The repository contains no manufacturer data. | Check blocks forbidden folders, types, archives, object names and VINs in the whole history | verified by tests |
| REQ-040 | Coding is edited field by field, not only as raw hex. | For a coding identifier whose fields carry named values, each field is a dropdown (named options) or a checkbox (one bit), preset to the value last read; the resulting bytes are shown in hex and update live; writing uses the confirmed write path and shows the identifier's warning; a read is needed first to preselect, and raw hex entry stays available. | implemented |
