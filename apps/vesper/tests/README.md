# Vesper QA Tests

Benchmark/QA test area for the Vesper project. Each test is a repeatable
comparison across models.

## Test 1 — OSINT benchmark (planned)
Run a passive OSINT scan on Jack + one other person, across each candidate
model, and compare report quality.

- **Baseline to beat:** the John Judge self-audit (2026-09-12) — produced by
  deepseek-v4-flash-0731 + osint-recon skill + sherlock 0.16.0 + GitHub/Keybase
  APIs + Tavily. All still on disk, unchanged.
- **Method:** passive only. sherlock, GitHub REST API, Keybase lookup, Tavily,
  curl profile fetches, whois/dig. Flag false positives; never assert
  unverifiable breach data.
- **Layout:** one subdir per model run: `tests/<model>/<date>/` holding raw
  output + the report. Compare in `tests/RESULTS.md`.

## Rules
- Passive only unless Jack authorizes active probing.
- Ground every claim in real tool output; report empty as empty.
- Record source + timestamp next to each finding.
