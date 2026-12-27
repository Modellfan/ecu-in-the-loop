# Decisions

"Owner" means decided by the owner of the repository. "Proposed" means chosen during development and open to objection.

### DEC-001 – Local Python backend with a web app
Owner, 2026-12. A backend on the PC owns the CAN adapter and the timing, the PWA is only the view. Alternative: Web Serial in the browser,
rejected because timers in background tabs are throttled and agents would have no access. Consequence: Python must be installed.

### DEC-002 – One interface for humans and agents
Owner, 2026-12. The MCP server calls the same HTTP API as the web app. Roles differ by token. Everything is logged with its actor.

### DEC-003 – Agents need approval
Owner, 2026-12. Writing UDS services: approval for each request. Transmitting on a real bus: approval once per connection.
The simulation needs none for the bus.

### DEC-004 – Idle values when the user interface disappears
Owner, 2026-12. Signals set by hand return to idle, messages keep running. A stopped bus would only produce timeouts. Grace period of 3 s: proposed.

### DEC-005 – Rust only for extraction, patch instead of fork
Proposed. mcd-diag-rs is pinned to a commit, our changes are a patch file. Consequence: the patch has to be adapted when the pin moves.

### DEC-006 – Findings are append-only
Owner (goal), proposed (form). Contradicting statements stay side by side with source and confidence. Reviews are added, nothing is edited.

### DEC-007 – No manufacturer data, checked with allow lists
Owner, 2026-12. See `docs/data-policy.md`. Allow lists fail safe when new file types appear.

### DEC-008 – Run scripts are Python
Proposed. Ramps, state and checksums need a language, and agents write it well. Consequence: scripts have the rights of the app, and the export
to a microcontroller (REQ-013) needs a defined subset or generated code.

### DEC-009 – GPL-3.0
Proposed, same license as the owner's other public projects.

### DEC-010 – Access levels per connection
Owner (listen first, then read, write nothing), 2026-12; three levels: proposed. The limit sits below the user interface and the agent interface, so
neither can bypass it. Agents also need the approval from DEC-003 for reading on a real bus.

### DEC-011 – Own opening sequence for CANable
Proposed. python-can opens listen-only channels with `L`, which the CANable firmware does not know: the channel would stay closed and the bus look dead.
Known CANable USB IDs get `M1` or `M0` and `O`. Consequence: whether the adapter is really silent depends on its firmware, the app says so.

### DEC-012 – The fault memory is the main feedback
Proposed. Not every ECU variant can read its input signals back. Trouble codes for missing messages exist more often, so the Control page reads the fault
memory every 3 s while sending and compares it with the first reading. It only uses service 0x19 and can be switched off.

### DEC-013 – Five pages, a run in the middle
Owner, 2026-12 (fewer pages, no start page, Loop becomes Main, projects as frame, answers in the row); the split into Main, Diagnostics, Control, Runs and
Project: proposed and accepted. "Run" replaces "session": one run is one pass with fixed versions of scripts and DBC.

### DEC-014 – Hold freezes only the scenario
Proposed and accepted by the owner, 2026-12. If the messages stopped too, the ECU would report timeouts that have nothing to do with the test.

### DEC-015 – Earlier browser links stay valid
Owner wish (link survives a restart), 2026-12. Only hashes of the last ten human tokens are stored. The server listens on this computer only.

### DEC-016 – Main shows the bus as a picture and nothing else
Owner, 2026-12: ECU on top, CAN bus, emulator and diagnostic manager below, scripts drawn. Live bus moved to Project, older entries to Runs. The guided first
contact is gone.

### DEC-017 – DBC layout as a bit grid
Owner wish, 2026-12. Bytes as rows and bits 7 to 0 as columns like the NI-XNET Database Editor and the SavvyCAN signal editor, because the DBC numbers bits that way.
Editing stays in the text view for now.

### DEC-018 – No wizard and no list of prepared runs
Owner, 2026-12: a run is only emulation, scenario and diagnostic script. The first one sends nothing and reads the identification. It replaces the prepared runs
that were added shortly before.

### DEC-019 – Two kinds of ticks in the DBC view
Owner wants ticks on verified messages. A filled tick needs a measurement on the ECU or a review, an outlined tick means a manufacturer file states it (proposed).

### DEC-020 – Run, Hold, Stop and the connection live in the header
Owner, 2026-12. They are symbols and in reach on every page. The connection symbol shows simulation or real hardware and opens the choice of the interface.

### DEC-021 – Checksum tables belong to the profile
Asked for by the owner, 2026-12: every emulation script gets counter and checksum. The emulator fills byte 0 from `crc` in the profile, a script can replace it or
switch it off with `crc=False` to try a wrong one.

### DEC-022 – Instruments, with the microphone as the first one
Owner, 2026-12: more bench hardware, first the microphone to record and evaluate the sound, also for the AI agent. It starts with Play and has a test of its own.
Proposed: the name Instruments; the switch stays with the human, because a microphone also hears the room; agents get values, evaluation and the file.

### DEC-023 – Coding field editor reads its options from the profile
Proposed, 2026-12: the coding page renders each bitfield of a coding identifier as a control. Field layout (byte, bit, length) and the named values come from the profile's field definitions, not from code, so the editor is generic and the manufacturer labels stay in the private profile. A one-bit field becomes a checkbox, a field with several named values a dropdown; the result is shown as hex and written through the existing confirmed path. Alternative: a fixed per-ECU form in code, rejected because it would hard-code vendor labels and would not generalise.

### DEC-024 – Coding precondition is an in-session SecurityAccess activation write
Proposed, 2026-12: for the eSound variant the coding write to identifier 0x0600 is gated by writing the SecurityAccess activation identifier 0x02D1 to `aktiviert` (value 01) first, in the same unlocked session, after 27 21/22. This was reconstructed from the resolved service catalogue (0x02D1 is the first item of the coding dataset; its own state set includes `Codierung`) and the ZDC ConfigData order, not observed on the bus. It supersedes the earlier guess that the precondition was a RoutineControl 0x31 01 (refuted: the catalogue holds no RoutineControl service). A bench order-test writes 0x02D1 01 explicitly rather than writing back the current value, so the arming step is deterministic even if 0x02D1 ever reads 00. Alternatives rejected: blind write-back of the read value (ambiguous when the stored value is 00). (The claim that no RoutineControl service exists was wrong — see F111; the variant has several 0x31 routines. A routine-based precondition is re-opened.) Consequence: unverified on hardware; the hypothesis stands or falls on whether 0x0600 still returns NRC 24 after the 0x02D1 write. See findings F104–F109. **Outcome (2026-12-27, run 36, real bus): REFUTED.** After a clean unlock (27 21/22 accepted) the arming write `2E 02D1 01` itself returns NRC 24, as does `2E 0600 84`; nothing was written (F110). The precondition gates 0x02D1 too, so it precedes 0x02D1 and is not the 02D1 write. A new DEC should capture the real precondition once it is found.
