#!/bin/bash
# phone-ingest.sh — run the phone spool ingester. Installed by cron.
# The phone pushes into ~/phone-ingest/<device>/ itself (it always initiates);
# this only has to drain whatever has landed.
cd /home/jack/devicedb || exit 1
mkdir -p logs
L=logs/phone-ingest-$(date +%Y%m).log
{
  echo "===== $(date -Is) ====="
  timeout 300 python3 /home/jack/projects/phone-node/home/ingest-phone.py
  echo "exit=$?"
} >>"$L" 2>&1
find logs -name 'phone-ingest-*.log' -mtime +60 -delete 2>/dev/null
