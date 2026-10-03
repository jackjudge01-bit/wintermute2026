# Vesper Project — NOTES (append-only)

## 2026-09-20
- Project area `~/projects/vesper/` created with `tests/` sub-area.
- Purpose: QA/benchmark testing of models. First planned test: OSINT scan on
  Jack + one other person, run across each model, compare quality.
- The reference-quality OSINT report (John Judge self-audit, 2026-09-12) was
  produced by: deepseek-v4-flash-0731 driving the osint-recon skill + sherlock
  0.16.0 + GitHub/Keybase APIs + Tavily. All those skills/tools are still on
  disk unchanged — that's the baseline to beat.

## 2026-09-20 — NO fallback models, ever (Jack's standing order)
- Vesper will NEVER have backup/fallback models. Only the primary, or nothing.
  No fallback chain, no failover. If the primary is down, she is down — she
  does not silently route to a lesser model.
- This is a hard rule, not a preference. Applies to all agents/subagents.
- Enforced in: ~/.openclaw/openclaw.json (fallbacks removed), persona files.
