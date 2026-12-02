#!/bin/sh
# Overnight benchmarks (Dec 1-2, 2026). Two lanes run at once, one worker each.
#   sh runs/logs/overnight.sh horizon     # lane A: 32- and 48-task marathons
#   sh runs/logs/overnight.sh baselines   # lane B: outside baselines, floor and level-2 controls
# Each step resumes: headtohead.run skips jobs already completed in its results folder.
cd "$HOME/context-stress-test-overnight"
OURS="$HOME/.ours/bin/ours"
MODEL=gpt-6-luna
BEST=codex-shipped+proxy3p+findable+ledger2
step() {  # $1 name, $2 task folder, $3 levels, $4 wall clock seconds, rest: conditions
  name=$1; tasks=$2; levels=$3; wall=$4; shift 4
  echo "$(date '+%a %H:%M') start $name" >> runs/logs/overnight_status.txt
  .venv/bin/python -m headtohead.run --levels $levels --limit 0 --workers 1 --model $MODEL --wall-clock-s $wall \
    --harnesses "$@" --ours-bin "$OURS" --tasks $tasks --out runs/$name >> runs/logs/$name.log 2>&1
  echo "$(date '+%a %H:%M') $name exit $?" >> runs/logs/overnight_status.txt
}
case $1 in
horizon)
  # Gap: horizon. Does accuracy fall off past 16 tasks, and do notes from tasks 1-3 survive to task 32 and 48?
  step long32 data/ehr_l4_long32/marathon 4 10800 codex-shipped codex-shipped+proxy $BEST codex+schemahint
  step long48 data/ehr_l4_long48/marathon 4 14400 codex-shipped codex-shipped+proxy $BEST codex+schemahint
  # Gap: outside baselines on the longest horizon (added only if the smoke test passed).
  [ -f runs/logs/baselines_ok ] && step long32_baselines data/ehr_l4_long32/marathon 4 10800 codex-clm codex-scroll
  ;;
baselines)
  # Gap: no outside context-management baseline. The lab's own comparison harnesses on our existing tasks.
  if [ -f runs/logs/baselines_ok ]; then
    step clm_scroll_long data/ehr_l4_long/marathon 4 7200 codex-clm codex-scroll
    step clm_scroll_long16 data/ehr_l4_long16/marathon 4 7200 codex-clm codex-scroll
    step clm_scroll_l4 data/ehr_l4/tasks 4 1800 codex-clm codex-scroll
  fi
  # Gap: no floor or level-2 control on the new tasks. Production alone at level 4, then level 2 (whole chart fits).
  step variants_floor_l4 data/ehr_variants/tasks 4 1800 codex-shipped
  step variants_l2 data/ehr_variants/tasks 2 1800 codex-shipped $BEST
  # Gap: small samples. All 20 tasks per family at level 4 for the best condition (the quick run had 3).
  step variants_best_l4 data/ehr_variants/tasks 4 1800 $BEST
  ;;
*) echo "usage: sh runs/logs/overnight.sh horizon|baselines"; exit 1 ;;
esac
echo "$(date '+%a %H:%M') lane $1 done" >> runs/logs/overnight_status.txt
