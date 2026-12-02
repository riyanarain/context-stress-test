#!/bin/sh
# Wait for the v1 horizon lane's first job (production on Horizon-32) to finish, then switch to the v2 queue.
cd "$HOME/context-stress-test-overnight"
until [ -f runs/long32/results.jsonl ] && grep -q '"harness": "codex-shipped"' runs/long32/results.jsonl; do sleep 20; done
pkill -f "overnight.sh horizon"; pkill -f "out runs/long32"; pkill -f "task marathon32-L4-000-codex-shipped-proxy3p"
sleep 5
echo "$(date '+%a %H:%M') switched horizon lane to overnight2.sh" >> runs/logs/overnight_status.txt
exec caffeinate -i sh runs/logs/overnight2.sh horizon > runs/logs/lane2_horizon.out 2>&1
