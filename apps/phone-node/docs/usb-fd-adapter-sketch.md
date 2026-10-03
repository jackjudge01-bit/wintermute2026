# USB-FD adapter sketch — GhostESP over OTG from an unrooted phone (Termux)

**Status:** design sketch + web research. Nothing built, nothing installed, no hardware
touched. Written 2026-09-24 by a subagent.

## Problem

On an unrooted Android phone, `termux-usb` hands out a **raw USB file descriptor**, not a
`/dev/ttyACM*` node. pyserial and the existing MCP server
(`/home/jack/mcp-kit/servers/ghostesp.py`, which does `serial.Serial("/dev/ttyACM0", 115200)`)
both need a tty path, so they cannot open the OTG-connected ESP32-S3. We need an adapter
that speaks USB directly on top of that fd, reproduces CDC-ACM (or the native USB-Serial/JTAG)
serial framing, and reuses GhostESP's existing command surface, then drops the results into
the phone-node spool (`spool/outbox/*.jsonl`) so they ride the existing store-and-forward path.

This is the "USB-OTG sensors" item under *Not built yet* in the phone-node README, which
already names the fix: `termux-usb` gives an fd, so it "would need an fd shim
(`libusb_wrap_sys_device`)."

---

## 1. The access chain

```
termux-usb -e  ──►  fd (int, in TERMUX_USB_FD)  ──►  libusb_wrap_sys_device(ctx, fd, &devh)
                                                           │
                                        ┌──────────────────┴───────────────────┐
                                        ▼                                       ▼
                          CDC-ACM path (bridge OR native)            (both are CDC-ACM here,
                          control: SET_LINE_CODING (0x21,0x20)        see §"which port")
                                   SET_CONTROL_LINE_STATE (0x21,0x22, DTR|RTS)
                          data:    bulk OUT (write cmd)  /  bulk IN (drain reply)
```

### Step A — get the fd (Termux:API `termux-usb`)

`termux-usb` is part of Termux:API. Its Android side calls `UsbManager.openDevice()` (which
pops the system permission dialog), and passes the resulting **already-open** fd down to a
child process. The relevant flags (verified against the Termux wiki and two working projects):

- `termux-usb -l` — list connected devices as `/dev/bus/usb/BUS/DEV` paths.
- `termux-usb -r <dev>` — request permission (shows the Android dialog).
- `termux-usb -e <prog> <dev>` — open the device and **exec** `<prog>`, exposing the fd.
  The fd number is placed in the environment variable **`TERMUX_USB_FD`** for the child.

There is also first-class libusb integration: Termux's libusb package was patched so that
**when `TERMUX_USB_FD` is set, libusb uses that fd and skips its normal `/dev/bus/usb`
discovery** (that discovery needs root on Android). So the plumbing already exists in the
Termux libusb build; see termux-packages PR #21620.

Practical invocation:

```bash
DEV=$(termux-usb -l | head -1)      # or grep for the ESP32 VID:PID (see §which port)
termux-usb -r "$DEV"                # one-time-per-connection permission tap
termux-usb -e "$DEV" python adapter.py
```

### Step B — adopt the fd with libusb (no root)

The libusb sequence for an adopted fd (from libusb's own `unrooted_android.c` example):

```c
libusb_set_option(NULL, LIBUSB_OPTION_NO_DEVICE_DISCOVERY, NULL); // don't scan /dev/bus/usb
libusb_init(&ctx);
libusb_wrap_sys_device(ctx, (intptr_t)fd, &devh);                 // adopt the open fd
// devh is now a normal libusb_device_handle
```

`libusb_wrap_sys_device()` "wraps a platform-specific system device handle and obtains a
libusb device handle for the underlying device" — on Android that handle is exactly the fd
from `UsbDeviceConnection.getFileDescriptor()`, which is what `termux-usb` gives us.

### Step C — CDC-ACM serial over the raw handle

Once we have `devh`, serial is just USB. From the tytouf/libusb-cdc-example reference:

```c
// Claim both CDC interfaces (comm + data). Detach kernel driver if attached (N/A on Termux).
for (if_num = 0; if_num < 2; if_num++) libusb_claim_interface(devh, if_num);

// SET_LINE_CODING  -> 115200 8N1
// bmRequestType=0x21 (host->device, class, interface), bRequest=0x20 (SET_LINE_CODING)
// payload = {baud32 little-endian, stop_bits, parity, data_bits}
// 115200 = 0x0001C200 -> bytes 00 C2 01 00, stop=0(1bit), parity=0(none), data=8
unsigned char lc[7] = {0x00,0xC2,0x01,0x00, 0x00, 0x00, 0x08};
libusb_control_transfer(devh, 0x21, 0x20, 0, 0, lc, sizeof(lc), 0);

// SET_CONTROL_LINE_STATE -> assert DTR|RTS
// bmRequestType=0x21, bRequest=0x22, wValue = DTR(0x01)|RTS(0x02)
libusb_control_transfer(devh, 0x21, 0x22, 0x03, 0, NULL, 0, 0);

// data endpoints (typical CDC-ACM addresses; read them from the descriptor, don't hardcode):
//   bulk OUT ep 0x02  (write commands to)
//   bulk IN  ep 0x83  (read replies from)
libusb_bulk_transfer(devh, 0x02, cmd, cmd_len, &n, 1000);   // send
libusb_bulk_transfer(devh, 0x83, buf, sizeof(buf), &n, 200); // drain
```

Endpoint addresses **must be discovered** from the config descriptor, not hardcoded —
0x02/0x83 are the common case but differ between the native controller and a CH34x bridge.

---

## Which port is GhostESP's console on? (this determines endpoints)

Two enumeration cases, and the adapter must handle whichever the board presents:

**Case 1 — Native ESP32-S3 USB-Serial/JTAG (VID `303a`, PID `1001`).**
This is what GhostESP uses on *this project's own boards* (console on the native-USB port).
Good news: per ESP-IDF docs and the in-flight Linux `ttyACM` driver for it, the native
controller's serial half **is a standard CDC-ACM device** — on a PC it enumerates as
`/dev/ttyACM*`. So the exact CDC control-transfer + bulk-endpoint recipe in §C applies
unchanged; there is *no* vendor-specific serial protocol to reverse. Caveats specific to
native USB-JTAG:
- **Baud rate is virtual.** The link is USB, not a real UART, so SET_LINE_CODING's baud
  value is effectively ignored end-to-end. We still send 115200 for form's sake, but the
  115200 in `ghostesp.py` is a UART-era detail that does not gate throughput here.
- **DTR/RTS carry reset/boot semantics.** esptool drives DTR/RTS on this controller to enter
  download mode / reset the chip. Asserting them for a *console* session is normal (a plain
  serial monitor asserts DTR), but the exact safe combination is **unverified** — see Risks.
  A conservative first cut can try leaving DTR/RTS deasserted and see if the console still
  talks, since native USB doesn't need DTR to move data.

**Case 2 — External USB-UART bridge (e.g. CH34x, VID `1a86`; CP210x `10c4`; FTDI `0403`).**
Some third-party ESP32-S3 boards route the console through a bridge chip. A CH34x is **not**
CDC-ACM — it uses vendor-specific control requests for baud/line settings and its own bulk
endpoints. Here the adapter needs a CH34x/CP210x/FTDI init sequence instead of the CDC
control transfers (baud *does* matter and must be set to 115200), but the send-command /
drain-reply data loop over bulk IN/OUT is the same shape. Detect by reading the device
descriptor's VID/PID right after wrapping the fd and branch on it.

The adapter should therefore: wrap fd → read device descriptor → if `303a:1001` (or any
CDC-ACM class/subclass) use the CDC path; if `1a86`/`10c4`/`0403` use the matching
bridge-init path. On this project's boards it's Case 1.

---

## 2. Language / library choice for Termux

**Recommended: Python + pyusb (libusb1 backend) + a ctypes shim for the fd.** Rationale:

- The whole phone-node stack and `ghostesp.py` are already Python; reusing the command set
  (§3) is trivial if the adapter is Python.
- Termux packages `python`, `libusb`, `termux-api`; `pip install pyusb` gives the rest.
- pyusb can't natively adopt an fd, but the well-trodden fix (Querela/termux-usb-python,
  pyusb issue #285/#386, and the working HiDock project) is a ~20-line ctypes shim:

```python
import os, ctypes, usb.core, usb.backend.libusb1
fd = int(os.environ["TERMUX_USB_FD"])            # from termux-usb -e
be = usb.backend.libusb1.get_backend()
lib = be.lib
lib.libusb_set_option(be.ctx, 0xNN, None)        # LIBUSB_OPTION_NO_DEVICE_DISCOVERY
handle = ctypes.c_void_p()
lib.libusb_wrap_sys_device(be.ctx, ctypes.c_void_p(fd), ctypes.byref(handle))
# construct a usb.core.Device around the wrapped handle (see Querela device_from_fd)
```

Then normal pyusb `ctrl_transfer()` / `read()` / `write()` do the CDC work.

**Tradeoff vs. a small C helper.** A tiny C program linked against Termux's fd-aware libusb
is the *most robust* path — it needs zero monkey-patching, and Termux's libusb already honors
`TERMUX_USB_FD` so `libusb_get_device_list()` may even work without the explicit wrap. But C
means a compile step (`clang` in Termux), a second language in the repo, and hand-rolling the
GhostESP command loop and JSONL emit that Python gives for free. **Verdict:** Python+pyusb for
the adapter; keep a C helper as the fallback only if the pyusb ctypes shim proves flaky on the
target Android/Termux/libusb versions (the shim depends on libusb internals and is the
brittlest link).

---

## 3. Reusing GhostESP's command set over the fd

`ghostesp.py` is the protocol reference. Its send/read pattern is trivially portable off a
tty onto the bulk endpoints — only the transport primitives change:

| ghostesp.py (pyserial)            | fd adapter (libusb bulk)                          |
|-----------------------------------|---------------------------------------------------|
| `s.write(cmd.encode()+b"\r")`     | `bulk_out(cmd.encode()+b"\r")` (ep 0x02)          |
| `time.sleep(wait)`                | same                                              |
| `s.read(s.in_waiting or 1)` loop  | `bulk_in(ep=0x83, len=512, timeout=...)` loop     |
| `s.reset_input_buffer()`          | drain bulk IN until a short/empty read            |

The command **semantics stay identical** — same 115200 (nominal), same `\r` terminator, same
"send command, sleep, then timed-drain read for `wait` seconds" pattern (`_cmd`, `_stream`),
same command vocabulary: `help`/`info`, `scanap N` + `list -a`, `scansta` + `list -s`,
`scanall`, `blescan -s/-adv/-g/-a`, `list -airtags`, `stopscan`, etc. In practice the cleanest
refactor is to lift `_cmd`/`_stream`/the scan helpers out of `ghostesp.py` into a small module
that takes a "channel" object exposing `write(bytes)` and `read(n, timeout)`; the MCP server
backs that channel with pyserial, the phone adapter backs it with libusb bulk transfers. No
GhostESP command logic is duplicated.

Note the fd is **process-bound**: it lives only inside the `termux-usb -e python adapter.py`
child and closes on exit. So the adapter is a **one-shot per invocation** (open → run a scan
batch → emit JSONL → exit), not a long-lived server owning the port like the MCP model. That
actually fits phone-node's periodic-collector shape better than a daemon.

---

## 4. Feeding the phone-node spool

phone-node's collector writes append-only JSONL records into `spool/outbox/*.jsonl(.gz)`; the
send path (telegram/ntfy) ships and deletes them after ack; the home `ingest-phone.py` parses
by `type`. Existing types: `wifi_scan`, `cell`, `loc`, `status`. The adapter becomes just
another sensor feeding the same outbox.

- **WiFi from GhostESP → existing `wifi_scan` type.** Parse `scanap`+`list -a` output into the
  same `data.aps[]` shape the README documents (`bssid, ssid, rssi, freq, channel`). This is
  the big win: GhostESP WiFi rides the *existing* pipeline and `ingest-phone.py` needs zero
  changes (OUI/vendor + randomized-MAC flagging already happen home-side).
- **BLE → a new `ble` type.** phone-node's README lists Bluetooth as *unavailable* on the
  phone ("Marauder stays the BT sensor"). A GhostESP OTG dongle changes that: emit a new
  `type:"ble"` record with `data.devices[]` (`mac, rssi, name, connectable, manufacturer`,
  plus AirTag flag from `list -airtags`). This needs a matching parse arm added to
  `ingest-phone.py` home-side (out of scope here, but the record shape should be decided now).
- **Record envelope stays identical:** same `rec_id` scheme
  (`device:type:epoch_ns`), `device`, `ts`, `epoch`, cached `lat/lon/acc/fix_*`, `place`.
  The adapter reuses the collector's existing fix-caching (refreshed every `LOC_SECS`) so each
  GhostESP sighting is geotagged exactly like a phone-native `wifi_scan`, with no extra GPS
  call. Write via the same append-with-flock helper the collector uses.

Net: the adapter is a collector plug-in that emits `wifi_scan` (reusing the type outright) and
a new `ble` type into `outbox/`; everything downstream (gzip, transport, ack-then-delete,
ingest) is unchanged except one new parse arm home-side for `ble`.

---

## 5. Risks / unknowns

1. **Native USB-JTAG vs CDC endpoints (Case 1 vs 2).** Endpoint addresses and whether the
   serial half is CDC-ACM or a vendor bridge differ by board. Mitigation: read the device
   descriptor after wrapping the fd and branch on VID/PID + interface class. This project's
   boards are Case 1 (native `303a:1001`, CDC-ACM), so the CDC path is the primary target.
2. **`libusb_wrap_sys_device` on the JTAG interface — UNVERIFIED.** The libusb+fd path is
   proven for ordinary devices (HiDock, cameras). I did **not** find a confirmed report of it
   driving an ESP32-S3 *native USB-Serial/JTAG* console specifically. It *should* work (it's a
   standard CDC-ACM device to the host), but treat "wrap fd → talk to `303a:1001` console" as
   the first thing to prove empirically.
3. **DTR/RTS semantics on native USB — partly unverified.** On the native controller, esptool
   uses DTR/RTS for reset / download-mode entry. Asserting the wrong combination could reset
   the ESP32 or drop it into bootloader instead of running GhostESP. The exact console-safe
   DTR/RTS state is unverified from the docs I read; start by trying deasserted (native USB
   moves data without DTR) and only assert if the console is mute.
4. **Permission UX per reconnect.** `termux-usb -r` grant does **not** persist across unplug,
   reboot, or app force-stop — each reconnect needs a manual tap on the Android dialog. This
   fights phone-node's "runs unattended in pocket" model. A truly hands-off grant needs a
   custom Termux:API APK with a USB `device_filter` (build-your-own-APK, out of scope). Plan
   for a tap-per-session, or accept OTG sessions being user-initiated.
5. **Power draw over OTG.** An ESP32-S3 doing WiFi/BLE scans pulls meaningful current from the
   phone battery through the OTG port; sustained scanning will drain the phone and generate
   heat. Duty-cycle it (short scan batches, then unplug/idle), don't leave it scanning
   continuously. (Magnitude unverified — measure.)
6. **pyusb ctypes shim brittleness.** The fd-wrap monkey-patch pokes libusb1-backend
   internals; it can break across pyusb/libusb version bumps. The C helper (or Termux's
   fd-aware libusb doing discovery directly) is the robustness fallback.
7. **fd is process-bound / one-shot.** No persistent port owner; every batch re-opens via
   `termux-usb -e`. Fine for a periodic collector, wrong shape for the always-on MCP server —
   don't try to port the MCP daemon model verbatim.
8. **termux-api wedges after long uptimes** (already a known phone-node limitation) — the
   `termux-usb` helper rides the same `com.termux.api` service, so expect the same
   occasional-wedge failure mode; log-and-retry-next-tick, don't die.

---

## 6. Minimal proof-of-concept first step

Prove the fd → libusb → CDC → GhostESP chain end-to-end with the smallest possible read,
**before** any parsing or spool integration:

1. In Termux install `python libusb termux-api`, `pip install pyusb`.
2. Plug the ESP32-S3 (GhostESP) into the phone via USB-C OTG.
3. `DEV=$(termux-usb -l | head -1); termux-usb -r "$DEV"` (tap OK on the dialog).
4. Write `poc.py` that: reads `TERMUX_USB_FD`, wraps it (`libusb_wrap_sys_device` via the
   ctypes shim), prints the device descriptor **VID:PID** (confirms Case 1 vs 2), claims the
   CDC interfaces, does SET_LINE_CODING(115200 8N1) + SET_CONTROL_LINE_STATE, then
   `bulk_out(b"help\r")` (or `info\r`), sleeps, and timed-drains `bulk_in` — reusing the exact
   `_cmd` timing from `ghostesp.py`.
5. `termux-usb -e "$DEV" python poc.py` and confirm GhostESP's `help`/`info` banner prints.

Success = the GhostESP command surface answering over the fd. That single print retires the
two biggest unknowns (does `wrap_sys_device` drive the JTAG console; do the CDC transfers
work) and everything after it — WiFi/BLE parsing into `wifi_scan`/`ble` JSONL and the spool
hookup — is ordinary work on top of a proven channel.

---

## Sources

- Termux libusb fd integration (PR): https://github.com/termux/termux-packages/pull/21620
- Termux-usb wiki: https://twiki.utermux.dev/wiki/Termux-usb
- Querela/termux-usb-python (pyusb fd wrapper): https://github.com/Querela/termux-usb-python
- pyusb Android support issue #285: https://github.com/pyusb/pyusb/issues/285
- pyusb libusb_wrap_sys_device issue #386: https://github.com/pyusb/pyusb/issues/386
- libusb unrooted Android example: https://github.com/libusb/libusb/blob/master/android/examples/unrooted_android.c
- libusb device/enumeration API (libusb_wrap_sys_device): https://libusb.sourceforge.io/api-1.0/group__libusb__dev.html
- HiDock Android sync (working Termux fd-passing project): https://github.com/MikeMcElwee/hidock-android-sync
- tytouf/libusb-cdc-example (CDC control+bulk recipe): https://github.com/tytouf/libusb-cdc-example/blob/master/cdc_example.c
- ESP-IDF USB Serial/JTAG console (ESP32-S3): https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/usb-serial-jtag-console.html
- Linux kernel ESP32S3 ACM (ttyACM) driver patch: https://lkml.rescloud.iu.edu/2310.0/02346.html
- GhostESP-Revival firmware: https://github.com/GhostESP-Revival/GhostESP
