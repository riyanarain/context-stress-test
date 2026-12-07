#!/bin/sh
# Reruns of the main comparison: production, proxy v1, and proxy v3 with patient labels on the three
# standard 16-task level-4 marathons and the 20 level-4 single tasks. Two repeats (A, B), one worker.
# Usage: RUNNER=/path/to/codex-runner sh scripts/replicates.sh     (run from the repo root)
RUNNER=${RUNNER:?set RUNNER to the Codex runner command (see headtohead/run.py)}
PY=${PY:-python}
MODEL=gpt-6-luna
CONDS="codex-shipped codex-shipped+proxy codex-shipped+proxy3p"
mkdir -p runs/logs
LOG=runs/logs/replicates_status.txt
run() {
  name=$1; tasks=$2; wall=$3
  $PY -m headtohead.run --levels 4 --limit 0 --workers 1 --model $MODEL --wall-clock-s $wall \
    --harnesses $CONDS --runner-bin "$RUNNER" --tasks $tasks --out runs/$name >> runs/logs/$name.log 2>&1
  echo "$(date '+%a %H:%M') $name exit $?" >> $LOG
}
not_done() {
  [ -f "runs/$1/results.jsonl" ] || { echo 99; return; }
  $PY - "runs/$1/results.jsonl" <<'PY'
import json, sys
last = {}
for line in open(sys.argv[1]):
    r = json.loads(line); last[r["job"]] = r["status"]
print(sum(s != "completed" for s in last.values()))
PY
}
step() {
  echo "$(date '+%a %H:%M') start $1" >> $LOG
  run "$@"
  n=$(not_done $1)
  if [ "$n" -gt 0 ]; then
    echo "$(date '+%a %H:%M') $1: $n not completed, retrying in 10 min" >> $LOG
    sleep 600; run "$@"
    echo "$(date '+%a %H:%M') $1: $(not_done $1) still not completed after retry" >> $LOG
  fi
}
for rep in A B; do
  step rep${rep}_l4_long16 data/ehr_l4_long16/marathon 900
  step rep${rep}_l4_long data/ehr_l4_long/marathon 900
  step rep${rep}_l4 data/ehr_l4/tasks 1800
done
echo "$(date '+%a %H:%M') replicates done" >> $LOG
