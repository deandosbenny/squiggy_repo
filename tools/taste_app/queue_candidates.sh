#!/bin/bash
# Queue a few cat-focused candidates on the Intel GPU route, one after another, for ranking.
H='Host: 127.0.0.1:8799'
TOKEN=$(curl -s -H "$H" http://127.0.0.1:8799/ | grep -o 'TOKEN="[^"]*"' | cut -d'"' -f2)
PROMPTS=(
 "a cat on a windowsill watching a fish market below, a pot of tea on the sill"
 "a cat and a mouse sharing a park bench, a newspaper blowing past"
 "a cat hopping across a row of rooftops at night under a crescent moon"
)
for p in "${PROMPTS[@]}"; do
  curl -s -X POST -H "X-Taste-Token: $TOKEN" -H "$H" -H 'Content-Type: application/json' \
    -d "{\"context\":\"$p\",\"size\":\"384\",\"steps\":12,\"include_cat\":true}" http://127.0.0.1:8799/api/generate; echo
  # wait for this job to finish before queuing the next (the app runs one job at a time)
  while true; do
    S=$(curl -s -H "$H" http://127.0.0.1:8799/api/generate/status | python3 -c "import sys,json;print(json.load(sys.stdin)['state'])")
    [ "$S" != "running" ] && break
    sleep 10
  done
done
echo "queue finished $(date -Is)"
