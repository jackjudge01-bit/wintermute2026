# Reboot handover #2 — 2026-09-25 (~12:10)

Reason: MT7925 Bluetooth firmware hard-crashed at 12:00:57 (wmt command timeout,
USB re-enumeration failed 4x: descriptor read -110, address -62). hci0 gone.
Module reload could not fix it — silicon stopped answering USB. Same as morning;
reboot is the known-good reset.

## What is running / will come back by itself

- cron */10 sweep.sh — keeps failing blea gracefully until hci0 returns.
- arpwatch@wlan0 — ENABLED today, starts at boot, no action needed.
- Elasticsearch/Kibana — systemd, start at boot.
- ESP32 GhostESP at /dev/ttyACM0 — ALIVE, independent of hci0 (own radios).

## Key lesson (drives the ESP32 conversation)

Suspected crash trigger: the 12:00 cron sweep's blea grabbed hci0 at the same
moment bettercap ble.enum was mid-connect (phone profiling loop, device #2).
Two consumers on flaky firmware = crash. Rules for after reboot:
1. Never run bettercap BLE while the blea cron sweep can fire — either pause
   blea during active BLE work or move host-side BLE off hci0 entirely.
2. ESP32 has its own BLE radio and CANNOT crash hci0. It is the stable BLE
   sensor; hci0/bettercap is the optional deep-probe (GATT) lane used only
   when the ESP32 isn't mid-sweep.

## Resume state — BLE phone profiling (was 9/32 when killed)

- Target list (32 phone-likely MACs, RSSI-sorted): /home/jack/lan-scan-20260925-1032/ble-profile.sh
  Resume: bash /home/jack/lan-scan-20260925-1032/ble-profile.sh   (reruns all; dedupe not needed, obs are timestamped)
- Results so far: devices 1-2 = real Apple GATT refusals (expected — iPhones
  reject GATT without pairing), 3-9 = dead-adapter fails. No GATT data yet.
- GhostESP BLE lane SUCCEEDED: raw/ghostesp-20260925-115927.json — 15 advertisers
  with manufacturer data: 8 Apple (0x004C), 3 Samsung (0x0075), 1 Microsoft,
  1 unknown 0xAEC2; 6 connectable. This is the phone fingerprint data.
- Recon snapshot: /home/jack/lan-scan-20260925-1032/ble-recon.txt (~41 devices).

## Resume state — LAN (fast path COMPLETE, not ingested)

- /home/jack/lan-scan-20260925-1032/fastpath/ — full results.
  nmap -sn 5.4s + masscan -p- 117s + nmap -sV 168s = ~5 min total.
- 4 hosts with services: .254 gateway (OpenWrt, MiniUPnP 53120, DNS 53+10053),
  .41 Arcadyan (http 80, CWMP/TR-069 7547 — ISP-managed!, cloudcheck 45514),
  .75 Hon Hai (OpenSSH 9.6p1 Ubuntu, lighttpd 80), .120 unknown (853, 59119,
  62078 tcpwrapped, 62742). 5 hosts no open TCP.
- To ingest: cd /home/jack/devicedb && for f in /home/jack/lan-scan-20260925-1032/fastpath/nmap/*.xml; do python3 devicedb.py ingest-nmap "$f"; done

## Pending topics the user wants next

1. ESP32-as-primary-BLE-sensor strategy (user explicitly wants to discuss after
   reboot): make GhostESP the always-on BLE collector, demote hci0/blea to
   on-demand GATT only, eliminates the crash-prone path from the cron sweep.
2. Stage 3b UDP sweep (nmap -sU --top-ports 100) — the mDNS/Apple-service gap;
   pair with nmap NSE dns-service-discovery for the Apple-device profiling lane.
3. apple_bleee (hexway) — Apple Continuity parser, the real phone-vs-watch
   classifier. Not installed yet.
4. GhostESP wpa3check — passive AP security data not yet wired into devicedb.

## After reboot — verify in this order

```bash
hciconfig hci0                      # should be UP RUNNING
python3 /home/jack/devicedb/devicedb.py stats
# then resume BLE profiling (see above) and/or ingest fastpath XMLs
```
