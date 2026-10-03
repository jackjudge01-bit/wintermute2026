# sub2 pod provisioning

Application deployment steps for sub2 after the separate pod-provisioning project ensures a suitable RunPod pod is ready.

> **Current live pod**: `3bsh7swcbockco` (RTX A6000 48 GB, US-TX-1, $0.53/hr)  
> **Port**: 8002  
> **nginx path**: `/sub2/`

---

## 1. Ensure a suitable pod is ready

Use the [pod-provisioning project](../../pod-provisioning/README.md) and its [check-first workflow](../../pod-provisioning/docs/ensure-pod.md).

Supply the documented pod ID `3bsh7swcbockco` as the first lookup target; its current existence/status must be verified with the provider. Reuse it if suitable, start it if stopped, and provision only after confirming it is absent and checking for a suitable reusable pod.

Sub2 needs a CUDA-capable GPU/container, sufficient VRAM for large-v3 (the existing documentation estimates 4–10 GB), SSH access, and public proxy port 8080. Its documented deployment uses an RTX A6000 with 48 GB. Confirm current resource availability and cost when provisioning. Return the pod ID and SSH connection before continuing below.

Sub2 owns service port 8002 and nginx route `/sub2/`; its public application base is `https://<POD_ID>-8080.proxy.runpod.net/sub2`.

## 2. Copy the server code to the pod

```bash
# From laptop: scp the server file to /opt/sub2 on the pod
# (use the pod's SSH proxy — see ~/.ssh/config or pod dashboard)
ssh <pod-ssh> "mkdir -p /opt/sub2"
scp pod/sub2_server.py <pod-ssh>:/opt/sub2/sub2_server.py
```

Create `/opt/sub2/` if it doesn't exist:

```bash
ssh <pod-ssh> "mkdir -p /opt/sub2"
```

## 3. Set up the Python environment

The server can reuse an existing venv that has the required packages, or create fresh:

```bash
# Option A: reuse an existing venv (e.g. /opt/subtitler/venv)
# Already has: Python 3.12, faster-whisper 1.2.1, fastapi, uvicorn

# Option B: create a new venv
ssh <pod-ssh> "python3 -m venv /opt/sub2/venv && \
  /opt/sub2/venv/bin/pip install faster-whisper fastapi uvicorn python-multipart"
```

## 4. Configure the HF model cache

Set `HF_HOME` to the model cache path. The documented `/opt` path is on the container overlay; do not assume it survives pod replacement:

```bash
ssh <pod-ssh> "mkdir -p /opt/sub2/.hf_cache"
```

## 5. Start the server

The command below uses the reused environment. If you created `/opt/sub2/venv`, use its `bin/uvicorn` instead.

```bash
ssh <pod-ssh> "
  cd /opt/sub2 && \
  export HF_HOME=/opt/sub2/.hf_cache && \
  nohup /opt/subtitler/venv/bin/uvicorn sub2_server:app \
    --host 127.0.0.1 --port 8002 --workers 1 \
    > /opt/sub2/sub2_server.log 2>&1 &
"
```

The server schedules model loading at startup and also loads it when needed for a request. Check `/health` for `whisper_loaded` before sending media.

To **stop** the server:

```bash
ssh <pod-ssh> "pkill -f 'uvicorn sub2_server:app'"
```

## 6. Set up nginx proxy

Add a `/sub2/` location block to the pod's nginx config (usually at `/etc/nginx/sites-available/default` or under `/etc/nginx/conf.d/`):

```nginx
location /sub2/ {
    proxy_pass http://127.0.0.1:8002/;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;

    # Bearer auth gate — same token as the rest of the proxy
    if ($http_authorization != "Bearer <SUB2_BEARER_TOKEN>") {
        return 401;
    }

    # Long timeout — single beam=10 chunks can take >150 s
    proxy_read_timeout 900s;
    proxy_buffering off;
}
```

Test and reload:

```bash
ssh <pod-ssh> "nginx -t && nginx -s reload"
```

## 7. Verify the endpoint

```bash
curl -s \
  -H "Authorization: Bearer <SUB2_BEARER_TOKEN>" \
  -H "User-Agent: Mozilla/5.0" \
  "https://<POD_ID>-8080.proxy.runpod.net/sub2/health"

# Expected: {"status":"ok","whisper_loaded":true,"compute_type":"float32","vram_free_mb":...}
```

## 8. Update client config

In `client/sub2_client.py`, update two constants to match the new pod:

- **`DEFAULT_SERVER`** — set to `https://<POD_ID>-8080.proxy.runpod.net/sub2`
- **`TOKEN`** — set to the bearer token (must match the nginx gate and the server's `TOKEN`)

---

## Rotation notes

- **Bearer token**: lives in three places — `sub2_client.py` (line 36), `sub2_server.py` (line 51), and the nginx `if ($http_authorization ...)` gate. All three must match.
- **Pod replacement**: when the pod is replaced (GPU upgrade, termination, etc.), update `DEFAULT_SERVER` in `sub2_client.py` and `TOKEN` if the pod has a new gate token.
- **Port 8002** is separate from the old subtitler/dossier server on 8001 — leave 8001 untouched.
- **HF cache** lives on the pod's overlay fs, not on `/workspace` — if the pod is replaced, the model re-downloads once.
