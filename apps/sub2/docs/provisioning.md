# Sub2 deployment

Pod allocation belongs to the separate [pod-provisioning project](../../pod-provisioning/README.md). Check for an existing suitable pod before starting or creating anything. The current pod is `3bsh7swcbockco`; discover its current SSH address through RunPod rather than copying an old address.

## Current installation

The live application is `/workspace/sub2/sub2_server.py`, listening on loopback port 8002. Preserve its existing Python environment, model cache and CUDA settings. Do not restart unrelated services or replace the shared nginx configuration. Use one server process: GPU inference and model loading are serialized inside that process.

Before replacing code, copy the existing server and launcher into a timestamped backup directory. Copy `pod/sub2_server.py` and `pod/start_sub2.py` into `/workspace/sub2`. The launcher reads `/workspace/sub2/runtime.json`, a private JSON object of string environment variables including `SUB2_TOKEN` and the installation's existing cache/CUDA settings. Set its permissions to 0600. Never commit this file or put credentials into application source.

Launch `start_sub2.py` with the existing environment's Python interpreter from `/workspace/sub2`, redirecting output to `sub2_server.log`. Stop only the identified Sub2 process when replacing it. Check authenticated `/health` until `whisper_loaded` is true. Health checking does not submit media or perform inference.

## Client configuration

Keep live configuration in `~/api-keys/sub2.json`; [local.example.json](../config/local.example.json) documents its structure. It references the RunPod API key, Sub2 bearer token and SSH key by filename. The client discovers the configured running pod and opens an encrypted SSH tunnel from local port 18002 to remote loopback port 8002. It does not create or start pods.

The default client command remains `sub2 <directory>`. Existing completed outputs are skipped. Cache reuse is automatic for matching source and settings; `--reuse-legacy-cache` is an explicit migration option only when old chunks belong to the same source and task.

An explicit `--server` or `SUB2_SERVER` overrides transport selection. `SUB2_TOKEN` or `SUB2_TOKEN_FILE` can supply authentication. The public nginx `/sub2/` route remains available as a fallback, but the SSH tunnel avoids the public proxy for long inference requests.

## Rotation and recovery

Change the local token file and remote private runtime environment together. If using the public proxy, its authentication gate must also match. For pod replacement, update the private configuration's pod ID and discover the new SSH connection. Preserve or restore the model cache as appropriate for that pod's storage.

The October 2026 repair preserved the previous server under `/workspace/sub2/backups/repair-20261004T201455Z`. See [the repair record](repair-2026-10-04.md) for the production recovery details. Leave other services and their ports untouched.
