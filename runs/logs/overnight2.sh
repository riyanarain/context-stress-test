#!/bin/sh
# Overnight benchmarks, v2 queue (Dec 1-2, 2026): six conditions, three lanes.
#   sh runs/logs/overnight2.sh horizon    # 32- and 48-task marathons, same-day 16-task controls, Horizon-32 repeats
#   sh runs/logs/overnight2.sh variants   # wording/safety tasks at level 4, then level 2
#   sh runs/logs/overnight2.sh loca       # LOCA-bench; waits for the variants lane to finish first
# Steps reuse the v1 queue's output folders, so jobs it already completed are skipped.
# Before restarting, stop everything: pkill -f overnight; pkill -f headtohead.run; pkill -f run_loca.py; pkill -f "ours run"
# Most important conditions first; the lab release with the schema hint runs last, only if there's time.
cd "$HOME/context-stress-test-overnight"
OURS="$HOME/.ours/bin/ours"
MODEL=gpt-6-luna
PROD=codex-shipped
PROXY=codex-shipped+proxy
SEARCH=codex-shipped+proxy3p                       # proxy + concept search with patient labels
ALL=codex-shipped+proxy3p+findable+ledger2         # all changes
LAB=codex                                          # lab release (ADAPT), no hint: may crash on list-valued types
LABHINT=codex+schemahint                           # lab release with the schema hint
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
not_done() {  # jobs whose latest status is not completed (rate limits, Wi-Fi drops, crashes)
  [ -f "runs/$1/results.jsonl" ] || { echo 0; return; }
  .venv/bin/python - "runs/$1/results.jsonl" <<'EOF'
import json, sys
last = {}
for line in open(sys.argv[1]):
    r = json.loads(line); last[r["job"]] = r["status"]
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
L32=data/ehr_l4_long32/marathon
L48=data/ehr_l4_long48/marathon
case $1 in
horizon)
  step long32 $L32 4 675 $PROD $SEARCH $ALL $PROXY $LAB
  step long48 $L48 4 600 $PROD $SEARCH $ALL $PROXY $LAB
  # Same-day production control on the three 16-task marathons (search and all changes already ran on them today).
  step prod_l4_long data/ehr_l4_long/marathon 4 900 $PROD
  step prod_l4_long16 data/ehr_l4_long16/marathon 4 900 $PROD
  # Repeats: the lab's ADAPT paper runs three seeds per setting.
  step long32_rep2 $L32 4 675 $PROD $SEARCH $ALL
  step long32_rep3 $L32 4 675 $PROD $SEARCH $ALL
  step long32_labhint $L32 4 675 $LABHINT
  step long48_labhint $L48 4 600 $LABHINT
  ;;
variants)
  step variants_floor_l4 data/ehr_variants/tasks 4 1800 $PROD
  step variants_l4 data/ehr_variants/tasks 4 1800 $PROXY $SEARCH $ALL $LAB
  step variants_l2 data/ehr_variants/tasks 2 1800 $PROD $SEARCH
  step variants_labhint_l4 data/ehr_variants/tasks 4 1800 $LABHINT
  ;;
loca)
  # Starts once the variants lane is done, so at most two lanes share the subscription.
  until grep -q "lane variants done" $LOG 2>/dev/null; do sleep 300; done
  echo "$(date '+%a %H:%M') start loca" >> $LOG
  LP="$HOME/Developer/LOCA-bench/.venv/bin/python"
  # proxy2 is proxy + search for non-medical text: concept search only recognizes medical concepts.
  for scale in 128k 8k; do
    for pass in 1 2; do  # second pass retries jobs that didn't complete
      $LP locabench/run_loca.py --scales $scale --states 0 --out runs/loca \
        --harnesses $PROD $PROXY codex-shipped+proxy2 $LAB >> runs/logs/loca.log 2>&1
    done
    echo "$(date '+%a %H:%M') loca $scale done" >> $LOG
  done
  $LP locabench/run_loca.py --scales 128k 8k --states 0 --out runs/loca --harnesses $LABHINT >> runs/logs/loca.log 2>&1
  ;;
l2fill)
  # Dec 2 morning: the level-2 control for every condition (overnight only ran production and proxy + search).
  step variants_l2 data/ehr_variants/tasks 2 1800 $PROXY $ALL $LAB $LABHINT
  ;;
marathons)
  # Waits for the level-2 lane, so at most two lanes (this one and LOCA) share the subscription.
  until grep -q "lane l2fill done" $LOG 2>/dev/null; do sleep 300; done
  # Dec 2 morning: three Horizon-32 runs for every condition, then repeats of Horizon-48 for every condition.
  # Completed jobs in each folder are skipped, so only the missing conditions run.
  step long32_rep2 $L32 4 675 $PROXY $LAB $LABHINT
  step long32_rep3 $L32 4 675 $PROXY $LAB $LABHINT
  step long48_rep2 $L48 4 600 $PROD $SEARCH $ALL $PROXY $LAB $LABHINT
  step long48_rep3 $L48 4 600 $PROD $SEARCH $ALL $PROXY $LAB $LABHINT
  ;;
*) echo "usage: sh runs/logs/overnight2.sh horizon|variants|loca|l2fill|marathons"; exit 1 ;;
esac
echo "$(date '+%a %H:%M') lane $1 done" >> $LOG
