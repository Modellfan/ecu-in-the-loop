# Agent instructions

## Documentation sources
- `README.md`: goal, start, pages.
- `REQUIREMENTS.md`: target behaviour (`REQ-…`). `DECISIONS.md`: reasons (`DEC-…`). `OPEN_QUESTIONS.md`: decisions of the owner (`Q-…`).
- `docs/`: architecture, extraction, data policy.

Read only what the task needs. Create no further spec, plan or proposal files unless asked.

## Working rules
1. Small fixes: no RE process.
2. New or changed behaviour: use `re-refine`. Before large or risky changes: `re-review`. Never invent approvals. Implemented is not verified.
3. Tests: `python -m pytest`. Say which checks were not done, in particular anything on real hardware.
4. App, code and documents are in English.

## Limits
- **No manufacturer data in Git.** Read `docs/data-policy.md` before adding files. Never bypass the hooks.
- **Real bus:** isolated test bench only. No unattended scans. Writing services, routines, resets and clearing trouble codes only with
  the human's approval. No security access, no programming.
- **Findings:** record each one with source, confidence and, if it came from the simulation, that fact. Never overwrite a contradicting
  finding, add your own and let the conflict show. Unknown values stay null.
- Original files are read-only.
