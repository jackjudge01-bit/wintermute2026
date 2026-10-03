# STATE — hackrf-ops

Last updated: 2026-09-23 17:04 PDT
Session: this chat (Bifrost + HackRF setup)

## Now
- Bifrost server running on :8080 with MCP toolset (sdr, ghostesp, devicedb, kali, web-search)
- HackRF One detected (Board ID 2, FW n_260809, r10, SN 301864dc2c658707)
- Merged hackrf-elk into hackrf-ops/tools/ (PortaPack Mayhem driver + recon suite)
- Built hackrf_ingest.py: 40-freq Looking Glass sweep → ES directly (no Postgres). ES index devicedb-rf-000001 template written.

## Next
Create the ES index and template (blocked on user approval for the ES PUT request). Then test a single sweep pass.

## Blockers
None yet.

## Do not
- Do not store project state in Hermes memory (budget full; standing facts only).
- Do not keep IQ captures after analysis (~40 MB/s at 20 MSPS).
- Do not TX without Jack's nod (HackRF has a 20 dB amp, floor 50 MHz).
