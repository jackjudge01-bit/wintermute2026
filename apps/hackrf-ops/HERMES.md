# hackrf-ops

Long-running HackRF work on wintermute. Chat context is disposable. These files are not.

## First action every session
1. Read `STATE.md` (current next-action).
2. Read the last ~40 lines of `NOTES.md`.
3. Load skill `hackrf-sdr` before touching the radio.
4. Do the next action. Do not re-derive the project from chat history.

## Last action before context dies (/compress, /new, or the window is full)
1. Rewrite `STATE.md`: Now / Next / Blockers / date.
2. Append 3–10 lines to `NOTES.md` (what ran, numbers, paths, failures). No essays.
3. Point `~/PENDING-TOPICS.md` at this folder if the thread is still open.

## Layout
- `STATE.md` — rewrite in place. One page max.
- `NOTES.md` — append only. Jack's build log.
- `captures/` — sweeps, waterfalls, analysis PNGs. Delete raw IQ after analysis.
- Skill `hackrf-sdr` owns CLI flags, gain, DC-spike, IQ-vs-sweep.

## Gear (wintermute)
- HackRF One + PortaPack Mayhem, 32 GB SD, 50–6000 MHz, 20 dB TX amp (floor 50 MHz).
- Antennas: Curly=70cm, Short-stuff=2m/70cm, telescopic=2m RX.
- Related: Flipper S3 GhostESP (no SD) is not this project.

## Rules
- Jack is authorization for recon/scan. No TX / no destructive RF without his nod.
- Default capture: LNA=20 VGA=20. IQ waterfall over sweep for anything you will actually identify.
- `hackrf_sweep -f` is MHz (`88:174`), not Hz.
- Mask ±~150 kHz around center before calling a peak real (DC spike).
- Never print CJK/Cyrillic. Never suggest clearing browser cache.
- No Docker. Native tools only.
- Memory tool is not the project brain — 2k char budget, standing facts only.
