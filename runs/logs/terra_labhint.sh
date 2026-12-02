#!/bin/sh
# Lab + hint on gpt-5.6-terra, same three marathons. Starts when terra.sh finishes.
cd "$HOME/context-stress-test-overnight"
until grep -q "terra done" runs/logs/terra_status.txt 2>/dev/null; do sleep 120; done
for try in 1 2 3 4; do
  for f in long long16; do
    .venv/bin/python -m headtohead.run --levels 4 --limit 0 --workers 1 --model gpt-5.6-terra --window 48000 --wall-clock-s 900 \
      --harnesses codex+schemahint --ours-bin "$HOME/.ours/bin/ours" \
      --tasks data/ehr_l4_$f/marathon --out runs/terra_labhint_l4_$f >> runs/logs/terra.log 2>&1
    echo "$(date '+%a %H:%M') terra_labhint_l4_$f try $try exit $?" >> runs/logs/terra_status.txt
  done
  n=$(cat runs/terra_labhint_l4_*/results.jsonl 2>/dev/null | grep -c '"status": "completed"')
  [ "$n" -ge 3 ] && break
  sleep 600
done
echo "$(date '+%a %H:%M') terra labhint done: $n of 3 completed" >> runs/logs/terra_status.txt
