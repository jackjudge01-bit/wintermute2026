# NOTES — phone-node (append-only)

2026-09-24 03:33 PDT
- Project: the phone as a store-and-forward field sensor (Termux, unrooted). Sensors
  sampled OFFLINE into a local spool; drained through a transport whose SERVER holds
  the queue (telegram default / ntfy / rsync / sms), so the phone pushes from any
  network with nothing ever connecting *to* it. Home side: home/ingest-phone.py →
  devicedb. Verified on-box against a throwaway SQLite; NOT yet run on a real phone.
- USB-OTG adapter (previously "not built yet"): DESIGN SKETCHED → docs/usb-fd-adapter-sketch.md.
  Purpose: let an unrooted phone talk to a USB-C-attached ESP32 running GhostESP, so the
  ESP32 becomes an unthrottled wifi + BLE sensor feeding the same spool.
  - Access chain: `termux-usb -e` passes a file descriptor (TERMUX_USB_FD) →
    libusb_set_option(NO_DEVICE_DISCOVERY) + libusb_wrap_sys_device(fd) → claim CDC
    interfaces → SET_LINE_CODING (115200 8N1) + SET_CONTROL_LINE_STATE (DTR/RTS) →
    bulk OUT (cmd+\r) / bulk IN (timed drain). Python + pyusb + ~20-line ctypes shim
    (small C helper is the fallback if the shim proves version-brittle).
  - Reuses ghostesp.py's _cmd/_stream (115200, \r terminator, send-then-drain) behind a
    write()/read() channel. fd is process-bound → one-shot per invocation, not a daemon
    (fits the periodic collector shape).
  - Output: emit the EXISTING `wifi_scan` JSONL type (same data.aps[] shape → ingest
    needs no change) + a NEW `ble` type (one new parse arm in ingest-phone.py). Gzip/
    transport/ack-delete/ingest all unchanged.
  - Port nuance: GhostESP's console is the native ESP32-S3 USB-Serial/JTAG (303a:1001),
    which IS CDC-ACM — recipe applies, but baud is virtual/ignored and DTR/RTS carry
    reset/download-mode semantics (start deasserted). External bridges (CH34x 1a86 /
    CP210x / FTDI) are NOT CDC and need vendor init; adapter branches on VID/PID.
  - Status: DESIGNED, NOT BUILT. PoC first step: poc.py reads the fd, prints VID:PID,
    runs the CDC control transfers, bulk_out(b"help\r"), timed-drains, and confirms
    GhostESP's help banner prints — that single output retires the two biggest unknowns.
  - Key risks: (1) libusb_wrap_sys_device driving the native USB-JTAG console specifically
    is UNVERIFIED (proven for ordinary USB gadgets, not 303a:1001); (2) DTR/RTS could reset
    the chip; (3) termux-usb permission needs a MANUAL TAP per session/reconnect and doesn't
    persist — fights the unattended-pocket model; (4) OTG power draw (duty-cycle it);
    (5) ctypes shim brittleness across libusb bumps; (6) known termux-api wedge-after-uptime.
  - Note: on a Linux phone this whole adapter is unnecessary — you'd open /dev/ttyACM0 and
    run ghostesp.py unmodified. The sketch is the cost of insisting on Android for the sensor role.
- Repo: phone-node was NOT under version control. Initialised a local git repo this
  session and committed the current tree (scripts + README + docs + this file). No
  remote / GitHub push yet — awaiting Jack's go-ahead on that.
