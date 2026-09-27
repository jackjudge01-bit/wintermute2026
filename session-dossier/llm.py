#!/usr/bin/env python3
"""
llm.py — thin stdlib-only CLI around the pod's OpenAI-compatible endpoint.

Usage:
    llm.py --pattern NAME [--model M] [--max-tokens N] [--temperature T] < input.txt

Reads stdin, prepends prompts/<NAME>.md as the system prompt, POSTs to
/v1/chat/completions with the bearer token, prints assistant content to stdout.

Model discovery: GET /v1/models (cached in-process), first model id used.
--model overrides discovery. Non-200 or empty completion -> exit 1, error on stderr.
"""

import argparse
import json
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

API_BASE = "https://1zf8hs8aewguml-8080.proxy.runpod.net"
BEARER = "c3b059432cefd530e0531d1cdf14e13ef506440cda268e55b377e1817f5b2e58"

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

# Default to the pod's 27B abliterated Qwen — best quality for dossier work.
# NOTE: model ids containing ':' need URL-unsafe chars handled by the API fine.
DEFAULT_MODEL = "hf.co/mradermacher/Huihui-Qwen3.6-27B-abliterated-GGUF:Q4_K_M"
DEFAULT_MAX_TOKENS = 8192
DEFAULT_TEMPERATURE = 0.1
HTTP_TIMEOUT = 600  # generous; the pod can be slow on first token

_model_cache: str | None = None  # in-process cache for /v1/models


# RunPod's edge proxy blocks Python-urllib/* user agents (403). Impersonate a browser.
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"

# --------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------

def _request(method: str, url: str, payload: dict | None, timeout: int) -> tuple[int, bytes]:
    """Single HTTP call. Returns (status, body_bytes). Raises on transport error."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {BEARER}",
            "User-Agent": USER_AGENT,
        },
        method=method,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read()


def _request_retry(method: str, url: str, payload: dict | None,
                   timeout: int = HTTP_TIMEOUT, retries: int = 1) -> tuple[int, bytes]:
    """One retry on transport failure or 5xx."""
    last_err: Exception | None = None
    for attempt in range(1 + retries):
        try:
            status, body = _request(method, url, payload, timeout)
            if status >= 500 and attempt < retries:
                time.sleep(2)
                continue
            return status, body
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_err = e
            if attempt < retries:
                time.sleep(2)
                continue
            raise
    # unreachable, but keeps type-checkers happy
    raise last_err if last_err else RuntimeError("request failed")


# --------------------------------------------------------------------------
# Model discovery
# --------------------------------------------------------------------------

def discover_model() -> str:
    """GET /v1/models, return the first model id. Cached per-process."""
    global _model_cache
    if _model_cache:
        return _model_cache
    status, body = _request_retry("GET", f"{API_BASE}/v1/models", None, timeout=60)
    if status != 200:
        raise RuntimeError(f"GET /v1/models returned HTTP {status}: {body[:300]!r}")
    data = json.loads(body.decode("utf-8"))
    models = data.get("data") or []
    if not models:
        raise RuntimeError("GET /v1/models returned empty model list")
    mid = models[0].get("id")
    if not mid:
        raise RuntimeError(f"GET /v1/models first entry has no id: {models[0]!r}")
    _model_cache = str(mid)
    return _model_cache


# --------------------------------------------------------------------------
# Chat completion
# --------------------------------------------------------------------------

def chat(system_prompt: str, user_text: str, model: str,
         max_tokens: int, temperature: float) -> str:
    """Streamed chat completion.

    The pod is fronted by Cloudflare, whose origin timeout is ~100s: a
    non-streaming request that generates for longer than that gets a hard
    HTTP 524 (this is what killed the dossier calls). Streaming keeps the
    connection producing bytes from the first token, so the edge never times
    out. Deltas are accumulated; `reasoning` is used as a fallback for
    Qwen3-style models that emit thinking separately from content.
    """
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
        # Disable the model's thinking. Without this the 27B emits its
        # chain-of-thought as `content` (Ollama's OpenAI shim does not split
        # it out for this GGUF), then degenerates into a repetition loop
        # ("Very good. Very good. ...") until it hits max_tokens — ~24s and a
        # garbage answer per call, which is why a run took 15 min and the
        # speaker map came out unparseable. With reasoning_effort=none the
        # same call returns the clean answer in ~2s.
        "reasoning_effort": "none",
    }
    req = urllib.request.Request(
        f"{API_BASE}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {BEARER}",
            "User-Agent": USER_AGENT,
            "Accept": "text/event-stream",
        },
        method="POST",
    )

    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                chunk = line[len("data:"):].strip()
                if chunk == "[DONE]":
                    break
                try:
                    obj = json.loads(chunk)
                except json.JSONDecodeError:
                    continue
                choices = obj.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                if delta.get("content"):
                    content_parts.append(delta["content"])
                if delta.get("reasoning"):
                    reasoning_parts.append(delta["reasoning"])
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"POST /v1/chat/completions HTTP {e.code}: {detail}") from e

    content = "".join(content_parts).strip()
    if not content and reasoning_parts:
        content = "".join(reasoning_parts).strip()
    if not content:
        raise RuntimeError("completion returned empty content")
    return content


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="LLM CLI for the session-dossier pipeline")
    ap.add_argument("--pattern", required=True,
                    help="Prompt pattern name; loads prompts/<NAME>.md as system prompt")
    ap.add_argument("--model", default=None, help="Override model id (default: auto-discover)")
    ap.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS,
                    help=f"max_tokens (default: {DEFAULT_MAX_TOKENS})")
    ap.add_argument("--temperature", type=float, default=DEFAULT_TEMPERATURE,
                    help=f"temperature (default: {DEFAULT_TEMPERATURE})")
    args = ap.parse_args()

    prompt_path = PROMPTS_DIR / f"{args.pattern}.md"
    if not prompt_path.is_file():
        print(f"llm.py: prompt not found: {prompt_path}", file=sys.stderr)
        return 1
    system_prompt = prompt_path.read_text(encoding="utf-8")

    user_text = sys.stdin.read()
    if not user_text.strip():
        print("llm.py: empty stdin", file=sys.stderr)
        return 1

    try:
        model = args.model or DEFAULT_MODEL
    except Exception as e:
        print(f"llm.py: model selection failed: {e}", file=sys.stderr)
        return 1

    try:
        out = chat(system_prompt, user_text, model, args.max_tokens, args.temperature)
    except Exception as e:
        print(f"llm.py: completion failed: {e}", file=sys.stderr)
        return 1

    sys.stdout.write(out)
    if not out.endswith("\n"):
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
