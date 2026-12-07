#!/bin/sh
# Reminder ablation: the 48-task marathon with the three session notes restated in every task prompt
# from task 4 on (build the data with: python -m ehr.remind_marathon). Three runs each for production
# and proxy v3 with patient labels. Compare with the same marathon without the reminder.
# Usage: RUNNER=/path/to/codex-runner sh scripts/remind.sh     (run from the repo root)
RUNNER=${RUNNER:?set RUNNER to the Codex runner command (see headtohead/run.py)}
PY=${PY:-python}
mkdir -p runs/logs
LOG=runs/logs/replicates_status.txt
for rep in 1 2 3; do
  name=remind48_rep$rep
  echo "$(date '+%a %H:%M') start $name" >> $LOG
  for try in 1 2; do
    $PY -m headtohead.run --levels 4 --limit 0 --workers 1 --model gpt-6-luna --wall-clock-s 600 \
      --harnesses codex-shipped codex-shipped+proxy3p --runner-bin "$RUNNER" \
      --tasks data/ehr_l4_long48_remind/marathon --out runs/$name >> runs/logs/$name.log 2>&1
    grep -c '"status": "completed"' runs/$name/results.jsonl 2>/dev/null | grep -q '^2$' && break
    sleep 600
  done
  echo "$(date '+%a %H:%M') $name done" >> $LOG
done
