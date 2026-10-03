#!/bin/bash
# devicedb auto-pilot sweep. Installed by cron every 10 min.
# Stop with: crontab -e   (comment out the devicedb line)
export PATH="$HOME/.local/bin:$PATH"   # cron PATH lacks ~/.local/bin (blea lives there)
cd /home/jack/devicedb || exit 1
mkdir -p logs
L=logs/sweep-$(date +%Y%m).log
{
  echo "===== $(date -Is) ====="
  # passive: arpwatch journal + arp-scan LAN + BLEA BLE + GhostESP ESP32 + probes
  timeout 300 python3 devicedb.py sweep \
      --arpwatch --arp --ble \
      --ghostesp-ap-seconds 15 --ghostesp-sta-seconds 8 --ghostesp-ble-seconds 8 \
      --probe-seconds 25
  echo "sweep exit=$?"
  # push new observations directly to Elasticsearch (ES is the read model; no Postgres in the path)
  timeout 60 python3 devicedb.py contribute --since 1h
  echo "contribute exit=$?"
} >> "$L" 2>&1

# keep logs to ~2 months
find logs -name 'sweep-*.log' -mtime +60 -delete 2>/dev/null
