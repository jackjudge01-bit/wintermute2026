#!/usr/bin/env bash
# Setup: apply RF sweep index template to Elasticsearch
# Usage: ~/central/es/setup-rf.sh

set -euo pipefail

ES_URL="http://127.0.0.1:9200"
TEMPLATE_FILE="$(dirname "$0")/rf-template.json"

# 1. Apply index template
echo "Applying index template: rf-template.json"
python3 -c "
import urllib.request, json, sys
req = urllib.request.Request(
    '"$ES_URL"'/_index_template/devicedb-rf,
    data=open('"$TEMPLATE_FILE"').read().encode(),
    headers={'Content-Type': 'application/json'},
    method='PUT',
)
with urllib.request.urlopen(req, timeout=5) as r:
    print('Template applied →', r.status)
"

# 2 Create the index
echo "Creating index: devicedb-rf-000001"
python3 -c "
import urllib.request, sys
req = urllib.request.Request(
    '"$ES_URL"'/devicedb-rf-000001,
    data=b'{}',
    headers={'Content-Type': 'application/json'},
    method='PUT',
)
try:
    with urllib.request.urlopen(req, timeout=5) as r:
        print('Index created →', r.status)
except Exception as e:
    print('Index may already exist:', e)
"

echo "Done — template + index ready for ing
