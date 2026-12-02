#!/bin/sh
# Dec 2: proxy v3 and all changes on gpt-5.6-terra, the three 16-task level-4 marathons (poster Key Results).
# Same settings as the earlier terra runs: 48K window, subscription lane. Up to 4 tries; finished jobs are skipped.
cd "$HOME/context-stress-test-overnight"
for try in 1 2 3 4; do
  for f in long long16; do
    .venv/bin/python -m headtohead.run --levels 4 --limit 0 --workers 1 --model gpt-5.6-terra --window 48000 --wall-clock-s 900 \
      --harnesses codex-shipped+proxy3p codex-shipped+proxy3p+findable+ledger2 --ours-bin "$HOME/.ours/bin/ours" \
      --tasks data/ehr_l4_$f/marathon --out runs/terra_l4_$f >> runs/logs/terra.log 2>&1
    echo "$(date '+%a %H:%M') terra_l4_$f try $try exit $?" >> runs/logs/terra_status.txt
  done
  n=$(cat runs/terra_l4_long/results.jsonl runs/terra_l4_long16/results.jsonl 2>/dev/null | grep -c '"status": "completed"')
  [ "$n" -ge 6 ] && break
  sleep 600
done
echo "$(date '+%a %H:%M') terra done: $n of 6 completed" >> runs/logs/terra_status.txt
