#!/bin/sh
# Overnight benchmarks (Dec 1-2, 2026). Two lanes run at once, one worker each.
#   sh runs/logs/overnight.sh horizon     # lane A: 32- and 48-task marathons, then same-day 16-task controls
#   sh runs/logs/overnight.sh variants    # lane B: wording/safety floor, proxy v1 control, full sample, level 2
# Each step resumes: headtohead.run skips jobs already completed in its results folder.
# Before restarting, stop everything: pkill -f overnight.sh; pkill -f headtohead.run; pkill -f "ours run"
# Most important conditions run first in each lane, so a short night still gives the main comparisons.
cd "$HOME/context-stress-test-overnight"
OURS="$HOME/.ours/bin/ours"
MODEL=gpt-6-luna
BEST=codex-shipped+proxy3p+findable+ledger2
LOG=runs/logs/overnight_status.txt
# --wall-clock-s is per pair of subtasks: headtohead.run multiplies it by n_subtasks // 2 (at least 1).
# 675 -> 3 h for 32 tasks, 600 -> 4 h for 48 tasks, 900 -> 2 h for 16 tasks, 1800 -> 30 min for single tasks.
run() {  # $1 name, $2 task folder, $3 levels, $4 wall clock per pair, rest: conditions
  name=$1; tasks=$2; levels=$3; wall=$4; shift 4
  .venv/bin/python -m headtohead.run --levels $levels --limit 0 --workers 1 --model $MODEL --wall-clock-s $wall \
    --harnesses "$@" --ours-bin "$OURS" --tasks $tasks --out runs/$name >> runs/logs/$name.log 2>&1
  rc=$?
  echo "$(date '+%a %H:%M') $name exit $rc" >> $LOG
}
not_done() {  # rows whose latest status is not completed (rate limits, Wi-Fi drops, crashes)
  .venv/bin/python - "runs/$1/results.jsonl" <<'EOF'
import json, sys
last = {}
try:
    for line in open(sys.argv[1]):
        r = json.loads(line); last[r["job"]] = r["status"]
except FileNotFoundError:
    pass
print(sum(s != "completed" for s in last.values()))
EOF
}
step() {  # run a step, then retry once after 10 minutes if any job did not complete
  echo "$(date '+%a %H:%M') start $1" >> $LOG
  run "$@"
  n=$(not_done $1)
  if [ "$n" -gt 0 ]; then
    echo "$(date '+%a %H:%M') $1: $n not completed, retrying in 10 min" >> $LOG
    sleep 600
    run "$@"
    echo "$(date '+%a %H:%M') $1: $(not_done $1) still not completed after retry" >> $LOG
  fi
}
case $1 in
horizon)
  # Gap: horizon. Does accuracy fall off past 16 tasks, and does the task-3 note still hold at task 30 and 46?
  step long32 data/ehr_l4_long32/marathon 4 675 codex-shipped $BEST
  step long48 data/ehr_l4_long48/marathon 4 600 codex-shipped $BEST
  # Gaps: samples and same-day controls. Production on the three existing 16-task marathons, run tonight
  # (BEST already ran on them today in ~/context-stress-test-v3p/runs/all3p_l4_long*).
  step prod_l4_long data/ehr_l4_long/marathon 4 900 codex-shipped
  step prod_l4_long16 data/ehr_l4_long16/marathon 4 900 codex-shipped
  # Gap: one run per horizon. The lab's ADAPT paper runs three seeds per setting; repeat Horizon-32 twice more.
  step long32_rep2 data/ehr_l4_long32/marathon 4 675 codex-shipped $BEST
  step long32_rep3 data/ehr_l4_long32/marathon 4 675 codex-shipped $BEST
  # Lower priority: proxy v1 and the lab release (ADAPT) at the long horizons.
  step long32_more data/ehr_l4_long32/marathon 4 675 codex-shipped+proxy
  step long48_more data/ehr_l4_long48/marathon 4 600 codex-shipped+proxy
  step long32_lab data/ehr_l4_long32/marathon 4 675 codex+schemahint
  step long48_lab data/ehr_l4_long48/marathon 4 600 codex+schemahint
  ;;
variants)
  # Gap: no floor on the new tasks. Production alone at level 4.
  step variants_floor_l4 data/ehr_variants/tasks 4 1800 codex-shipped
  # Gap: do the new tasks lean on our hand-written concept table? Proxy v1 (literal search, no table) at level 4.
  step variants_proxy1_l4 data/ehr_variants/tasks 4 1800 codex-shipped+proxy
  # Gap: small samples. All 20 tasks per family at level 4 for the best condition (the quick run had 3).
  step variants_best_l4 data/ehr_variants/tasks 4 1800 $BEST
  # Gap: no level-2 control (more of each chart fits). Production first; BEST at level 2 is likely at ceiling.
  step variants_prod_l2 data/ehr_variants/tasks 2 1800 codex-shipped
  step variants_best_l2 data/ehr_variants/tasks 2 1800 $BEST
  ;;
*) echo "usage: sh runs/logs/overnight.sh horizon|variants"; exit 1 ;;
esac
echo "$(date '+%a %H:%M') lane $1 done" >> $LOG
