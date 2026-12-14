#!/usr/bin/env python3
"""Local web UI for ESP32 Marauder over USB serial.

Serves a browser UI on 0.0.0.0:8099 with buttons for the firmware's CLI
commands and a live console pane. Talks to the board at 115200 8N1 with CR
line endings (Marauder ignores LF).

Run as root (the tty node is root:dialout and we are not in dialout):
    sudo -n /opt/espflash/bin/python webui.py
"""
import glob
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import serial

PORT_GLOB = "/dev/ttyACM*"
BAUD = 115200
HTTP_PORT = int(os.environ.get("WEBUI_PORT", "8099"))

MAX_BUF = 400_000
_buffer = bytearray()
_cond = threading.Condition()
_state = {"port": None, "connected": False, "since": 0, "error": None, "writes": 0}
_ser_lock = threading.Lock()
_ser = None


def _port_now():
    for cand in sorted(glob.glob(PORT_GLOB)):
        return cand
    return None


def reader():
    """Keep the serial port open and append bytes to the shared buffer."""
    global _ser, _buffer
    while True:
        port = _state["port"] or _port_now()
        if not port:
            _state.update(connected=False, port=None)
            time.sleep(0.3)
            continue
        try:
            s = serial.Serial(port, BAUD, timeout=0.2)
        except Exception as exc:  # busy / vanished / not yet created
            _state.update(connected=False, port=port, error=str(exc))
            time.sleep(0.3)
            continue
        with _ser_lock:
            _ser = s
        _state.update(connected=True, port=port, error=None)
        try:
            while True:
                chunk = s.read(4096)
                if chunk:
                    with _cond:
                        _buffer.extend(chunk)
                        if len(_buffer) > MAX_BUF:
                            del _buffer[: len(_buffer) - MAX_BUF]
                        _state["since"] += len(chunk)
                        _cond.notify_all()
        except Exception as exc:
            _state.update(connected=False, error=str(exc))
        finally:
            with _ser_lock:
                _ser = None
            try:
                s.close()
            except Exception:
                pass
            # node renumbers on reset; drop the cached port
            _state["port"] = None


def send(cmd: str) -> dict:
    with _ser_lock:
        if _ser is None:
            return {"ok": False, "error": "serial not connected"}
        try:
            _ser.write((cmd.rstrip("\r\n") + "\r").encode())
            _ser.flush()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        _state["writes"] += 1
    return {"ok": True, "sent": cmd}


def log_since(since: int) -> dict:
    with _cond:
        total = _state["since"]
        if since >= total:
            return {"ok": True, "since": total, "text": ""}
        start = len(_buffer) - (total - since)
        if start < 0:
            start = 0
        data = bytes(_buffer[start:])
    return {"ok": True, "since": total,
            "text": data.decode("utf-8", "replace")}


# --- command catalogue (verbatim from CommandLine.h of the running build) ---
BUTTONS = [
    ("Scan", [
        ("Scan AP", "scanap"), ("Scan Stations", "scansta"), ("Scan All", "scanall"),
        ("Stop", "stopscan"),
    ]),
    ("Sniff", [
        ("Beacons", "sniffbeacon"), ("Probes", "sniffprobe"), ("Deauth", "sniffdeauth"),
        ("PMKID", "sniffpmkid"), ("SAE", "sniffsae"), ("Pwnagotchi", "sniffpwn"),
    ]),
    ("Attack", [
        ("Deauth", "attack -t deauth"), ("Beacon random", "attack -t beacon -r"),
        ("Beacon list", "attack -t beacon -l"), ("Rickroll", "attack -t rickroll"),
        ("Probe flood", "attack -t probe"), ("Bad msg", "attack -t badmsg"),
        ("Sleep", "attack -t sleep"), ("CSA", "attack -t csa"), ("SAE flood", "attack -t sae"),
        ("Quiet", "attack -t quiet"),
    ]),
    ("Portal / Karma", [
        ("Portal start", "evilportal -c start"), ("Portal stop", "evilportal -c stop"),
        ("Karma #0", "karma -p 0"),
    ]),
    ("Bluetooth", [
        ("BLE spam all", "blespam -t all"), ("Sour Apple", "blespam -t sourapple"),
        ("Apple Juice", "blespam -t applejuice"), ("Google", "blespam -t google"),
        ("Samsung", "blespam -t samsung"), ("Windows", "blespam -t windows"),
        ("Flipper", "blespam -t flipper"), ("Spoof AirTag #0", "spoofat -t 0"),
    ]),
    ("Device", [
        ("Info", "info"), ("Help", "help"), ("List APs", "list -a"), ("Settings", "settings"),
        ("Channel 6", "channel -s 6"), ("Clear list", "clearlist -a"), ("Reboot", "reboot"),
    ]),
]

PAGE = """<!doctype html><meta charset=utf-8><title>Marauder</title>
<meta name=viewport content="width=device-width,initial-scale=1">
<style>
:root{--bg:#0b0f14;--pan:#141b24;--fg:#d7e2ee;--dim:#7d8b9c;--acc:#3ea8ff;--warn:#ff5d5d}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.4 ui-monospace,Menlo,Consolas,monospace}
header{display:flex;gap:12px;align-items:center;padding:10px 14px;background:var(--pan);
border-bottom:1px solid #22303f;position:sticky;top:0;z-index:5}
#dot{width:10px;height:10px;border-radius:50%;background:var(--warn)}
#dot.on{background:#35d07f}
#stat{color:var(--dim);font-size:13px}
main{display:grid;grid-template-columns:1fr 1fr;gap:14px;padding:14px}
@media(max-width:820px){main{grid-template-columns:1fr}}
section{background:var(--pan);border:1px solid #22303f;border-radius:10px;padding:10px}
h2{margin:4px 0 8px;font-size:13px;letter-spacing:.08em;text-transform:uppercase;color:var(--dim)}
.b{display:flex;flex-wrap:wrap;gap:8px}
button{background:#1d2836;color:var(--fg);border:1px solid #2d3d50;border-radius:8px;
padding:11px 14px;font:inherit;font-size:14px;cursor:pointer;min-height:44px}
button:active{background:var(--acc);color:#04121f;border-color:var(--acc)}
button.danger{border-color:#5a2a2a}
#log{background:#080c11;border:1px solid #22303f;border-radius:10px;padding:10px;
height:52vh;overflow:auto;white-space:pre-wrap;word-break:break-word;font-size:13px;color:#bfe3c8}
#cmd{width:100%;padding:12px;background:#1d2836;color:var(--fg);border:1px solid #2d3d50;
border-radius:8px;font:inherit;margin-top:8px}
</style>
<header><div id=dot></div><b>Marauder</b><span id=stat>connecting…</span></header>
<main>
<div id=btns></div>
<section style="grid-column:1/-1">
  <h2>console</h2>
  <div id=log></div>
  <input id=cmd placeholder="type a command, Enter sends CR" autocomplete=off autocorrect=off autocapitalize=off spellcheck=false>
</section>
</main>
<script>
const CATS = __CATS__;
let since = 0, logEl = document.getElementById('log');
function el(t, a, txt){const e=document.createElement(t); Object.assign(e,a||{}); if(txt) e.textContent=txt; return e;}
const wrap = document.getElementById('btns');
CATS.forEach(([name, items])=>{
  const s = el('section'); s.appendChild(el('h2',{},name));
  const b = el('div',{className:'b'});
  items.forEach(([label, cmd])=>{
    const btn = el('button',{},label);
    if(/reboot|stopscan/.test(cmd)) btn.className='danger';
    btn.onclick = ()=>send(cmd);
    b.appendChild(btn);
  });
  s.appendChild(b); wrap.appendChild(s);
});
async function send(cmd){
  await fetch('/api/cmd?c='+encodeURIComponent(cmd), {method:'POST'});
}
document.getElementById('cmd').addEventListener('keydown', e=>{
  if(e.key==='Enter'){ send(e.target.value); e.target.value=''; }
});
async function poll(){
  try{
    const r = await fetch('/api/log?since='+since);
    const j = await r.json();
    if(j.text){
      const atBottom = logEl.scrollTop + logEl.clientHeight >= logEl.scrollHeight - 40;
      logEl.textContent += j.text;
      if(atBottom) logEl.scrollTop = logEl.scrollHeight;
      if(logEl.textContent.length > 200000) logEl.textContent = logEl.textContent.slice(-120000);
      since = j.since;
    }
    const s = await (await fetch('/api/status')).json();
    document.getElementById('dot').className = s.connected ? 'on' : '';
    document.getElementById('stat').textContent =
      (s.connected ? s.port : 'disconnected') + ' · ' + s.bytes + ' bytes' + (s.error? ' · '+s.error : '');
  }catch(e){}
  setTimeout(poll, 600);
}
poll();
</script>
"""


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/":
            body = PAGE.replace("__CATS__", json.dumps(BUTTONS)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/log":
            q = parse_qs(u.query)
            self._json(log_since(int(q.get("since", ["0"])[0])))
        elif u.path == "/api/status":
            self._json({"connected": _state["connected"], "port": _state["port"],
                        "bytes": _state["since"], "writes": _state["writes"],
                        "error": _state["error"]})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/cmd":
            q = parse_qs(u.query)
            cmd = q.get("c", [""])[0]
            self._json(send(cmd) if cmd else {"ok": False, "error": "empty"})
        else:
            self._json({"error": "not found"}, 404)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    threading.Thread(target=reader, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), H)
    print(f"web ui on http://0.0.0.0:{HTTP_PORT}/  (port glob {PORT_GLOB})", flush=True)
    srv.serve_forever()
