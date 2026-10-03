#!/usr/bin/env python3
"""
hackrf_ingest.py — Live RF sweep ingest from PortaPack Looking Glass → Elasticsearch

Reads radioinfo at each frequency every 30s cycle, writes observations
directly to ES. No Postgres dependency.
"""

import os, sys, time, json, serial, urllib.request
from datetime import datetime, timezone

PROJECT_DIR = os.path.expanduser("~/projects/hackrf-ops")
SYS_PATH = os.path.expanduser(
    "~/.hermes-violin/profiles/violin/skills/hackrf-portapack-control/scripts")
sys.path.insert(0, SYS_PATH)
from portapack_control import PortaPack

ES_HOST   = "http://127.0.0.1:9200"
ES_INDEX  = "devicedb-rf-000001"
PORTA_PORT = "/dev/ttyACM1"
CONTRIBUTOR = "wintermute"
LOCATION = {"lat": 49.184, "lon": -123.116}

FREQ_LIST = [
    (540_000,       "AM",  "AM_Broadcast"),
    (630_000,       "AM",  "AM_Broadcast"),
    (720_000,       "AM",  "AM_Broadcast"),
    (950_000,       "AM",  "AM_Broadcast"),
    (1_200_000,     "AM",  "AM_Broadcast"),
    (1_600_000,     "AM",  "AM_Broadcast"),
    (26_100_000,    "AM",  "CB"),
    (26_965_000,    "AM",  "CB"),
    (27_400_000,    "AM",  "CB"),
    (88_100_000,    "WFM", "FM_Broadcast"),
    (91_300_000,    "WFM", "FM_Broadcast"),
    (94_500_000,    "WFM", "FM_Broadcast"),
    (98_100_000,    "WFM", "FM_Broadcast"),
    (101_500_000,   "WFM", "FM_Broadcast"),
    (104_500_000,   "WFM", "FM_Broadcast"),
    (107_900_000,   "WFM", "FM_Broadcast"),
    (118_000_000,   "AM",  "Aviation"),
    (122_800_000,   "AM",  "Aviation"),
    (124_000_000,   "AM",  "Aviation"),
    (137_620_000,   "AM",  "Satellite"),
    (156_525_000,   "NFM", "Marine_VHF"),
    (156_800_000,   "NFM", "Marine_VHF"),
    (150_000_000,   "NFM", "Land_Mobile"),
    (160_000_000,   "NFM", "Land_Mobile"),
    (315_000_000,   "NFM", "Car_Fobs"),
    (433_920_000,   "NFM", "SubGHz_RKE"),
    (446_000_000,   "NFM", "PMR446"),
    (470_000_000,   "NFM", "Cameras"),
    (510_000_000,   "NFM", "Cameras"),
    (650_000_000,   "NFM", "Cameras"),
    (700_000_000,   "NFM", "LTE"),
    (710_000_000,   "NFM", "LTE"),
    (730_000_000,   "NFM", "LTE"),
    (806_000_000,   "NFM", "Public_Safety"),
    (851_000_000,   "NFM", "Public_Safety"),
    (902_000_000,   "NFM", "SubGHzISM"),
    (915_000_000,   "NFM", "SubGHzISM"),
    (928_000_000,   "NFM", "SubGHzISM"),
    (1_090_000_000,"NFM",  "ADS-B"),
    (1_575_420_000,"NFM",  "GPS_L1"),
]

def band(freq_hz):
    if freq_hz < 3_000_000: return "LF/MF"
    if freq_hz < 30_000_000: return "HF"
    if freq_hz < 300_000_000: return "VHF"
    return "UHF"

def es_put(doc):
    data = json.dumps(doc).encode()
    req = urllib.request.Request(
        ES_HOST + "/" + ES_INDEX + "/_doc",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status in (201, 200)
    except Exception as e:
        print(f"  ES error: {e}", file=sys.stderr)
        return False

def run_sweep(pp):
    """One full pass over all frequencies."""
    for freq_hz, sig_type, band_label in FREQ_LIST:
        pp.send(f"setfreq {freq_hz}", wait=0.3)
        time.sleep(0.5)
        info = pp.radioinfo()
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        mod = info.get("receiver_model.modulation", "0")
        bw  = info.get("receiver_model.baseband_bandwidth", "")
        rate = info.get("receiver_model.sampling_rate", "")
        detected = mod != "0"
        doc = {
            "observed_at": ts,
            "contributor": CONTRIBUTOR,
            "signal": "rf-sweep",
            "frequency_hz": freq_hz,
            "signal_type": band_label,
            "modulation": sig_type,
            "modulation_raw": mod,
            "rssi": None,
            "detected": detected,
            "baseband_bw": bw,
            "sample_rate": rate,
            "location": LOCATION,
        }
        ok = es_put(doc)
        marker = " ◉" if detected else " "
        print(f"  {freq_hz/1e6:9.1f} MHz {band_label:14s} mod={mod:3s} {marker} {'ES' if ok else '?'}")
    print()

def main():
    print(f"[ingest] {len(FREQ_LIST)} freqs, 30s cycle → {ES_HOST}/{ES_INDEX}")
    cycle = 0
    while True:
        cycle += 1
        try:
            pp = PortaPack(PORTA_PORT)
        except Exception as e:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] open fail: {e}, retry 5s")
            time.sleep(5)
            continue
        try:
            ok, msg = pp.appstart("lookingglass")
            if not ok:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] appstart fail: {msg}")
                time.sleep(5)
                continue
            time.sleep(1)
            print(f"\n[{datetime.now().strftime('%H:%M:%S')}] --- Cycle #{cycle} ---\n")
            run_sweep(pp)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Cycle #{cycle} done. Next in 30s…\n")
            pp.close()
        except serial.serialutil.SerialException:
            print(f"\n[{datetime.now().strftime('%H:%M:%S')}] serial drop, reconnecting…")
        except Exception as e:
            print(f"\n[{datetime.now().strftime('%H:%M:%S')}] error: {e}")
        time.sleep(30)

if __name__ == "__main__":
    main()
