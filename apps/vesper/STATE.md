# Vesper Project — STATE

## Now
- Setting up `~/projects/vesper/` as the project area for Vesper work.
- `tests/` sub-area created for QA/benchmark testing.

## Next
- Define the OSINT benchmark: run a passive OSINT scan on Jack + one other
  person, across each candidate model, compare quality. This is a QA test.
- Decide the two targets and their seeds (name/email/username/phone).

## Blockers
- None yet.

## Conventions
- Each model run gets its own subdir under `tests/` (e.g. `tests/<model>/<date>/`).
- Raw tool output + the report both saved; results compared in `tests/RESULTS.md`.
- Passive only unless Jack authorizes active probing.
