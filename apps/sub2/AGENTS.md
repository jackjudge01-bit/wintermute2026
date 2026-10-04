# Sub2 runtime boundaries

- User runs application tests. Production repair/resume of an already requested batch is separate from synthetic tests; do not inspect media, subtitle text or cached segments in tool output.
- Credentials live under `/home/jack/api-keys`: `sub2-token.txt`, `runpod.txt`, `sub2.json`. Never print their values or commit private settings.
- Current pod installation is `/workspace/sub2`, discovered and repaired on 2026-10-04. Historical `/opt/sub2` documentation is not the current runtime path.
- Discover current SSH IP/port via the provider; do not treat old host/port notes as authoritative. Reuse the existing running pod; do not create paid resources because a connection fails.
- Keep GPU serialization and upload cleanup owned by the executor worker even if the HTTP client disconnects. Stream heartbeats during queueing and model loading as well as inference.
- Preserve completed chunk caches and SRTs. Legacy cache reuse is opt-in and assumes unchanged media/task/settings.
- Do not restart unrelated services or change other projects as part of a sub2 repair.
