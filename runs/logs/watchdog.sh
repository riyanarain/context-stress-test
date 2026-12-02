#!/bin/sh
# Overnight watchdog: every 10 minutes, keep the three overnight2.sh lanes alive and back off on rate limits.
#   nohup caffeinate -i sh runs/logs/watchdog.sh > /dev/null 2>&1 &
# What it does, and nothing more:
# - A lane whose process is gone before it logged "lane X done" is restarted (steps resume; completed jobs are kept).
# - If 3 or more lab-runner runs in the last 30 minutes failed with a rate/usage-limit error, it stops all lanes,
#   waits an hour, and restarts them. The job that was running is redone.
# - It writes everything to runs/logs/watchdog.log and shows a macOS notification for restarts and rate limits.
# It never changes accounts, logins, billing, or code. It stops after 14 hours or when every lane is done.
cd "$HOME/context-stress-test-overnight"
LOG=runs/logs/watchdog.log
STATUS=runs/logs/overnight_status.txt
say() { echo "$(date '+%a %H:%M') $*" >> $LOG; }
notify() { osascript -e "display notification \"$1\" with title \"Overnight runs\"" >/dev/null 2>&1; }
start_lane() { nohup caffeinate -i sh runs/logs/overnight2.sh $1 > runs/logs/lane2_$1.out 2>&1 & }
rate_limited() {  # recent run.json files whose exit detail mentions a rate or usage limit
  find "$HOME/ours-work/runs" -maxdepth 2 -name run.json -mmin -30 2>/dev/null | while read -r f; do
    grep -qiE '"exit_reason": *"error"' "$f" && grep -qiE 'rate.?limit|429|usage.?limit|quota|too many requests|insufficient' "$f" && echo x
  done | wc -l | tr -d ' '
}
LANES=${LANES:-"horizon variants loca"}
say "watchdog started for lanes: $LANES"
end=$(( $(date +%s) + ${HOURS:-14} * 3600 ))
while [ "$(date +%s)" -lt "$end" ]; do
  all_done=1
  for lane in $LANES; do
    grep -q "lane $lane done" $STATUS 2>/dev/null && continue
    all_done=0
    if ! pgrep -f "overnight2.sh $lane" >/dev/null; then
      say "lane $lane was not running; restarting it"
      notify "Restarted the $lane lane"
      start_lane $lane
    fi
  done
  [ $all_done -eq 1 ] && { say "every lane is done; watchdog exiting"; notify "All overnight lanes are done"; exit 0; }
  n=$(rate_limited)
  if [ "$n" -ge 3 ]; then
    say "$n runs hit a rate or usage limit in the last 30 min; stopping all lanes for an hour"
    notify "Rate limit: pausing runs for an hour"
    pkill -f "overnight2.sh"; pkill -f "headtohead.run"; pkill -f "run_loca.py"; pkill -f "ours run"
    sleep 3600
    for lane in $LANES; do
      grep -q "lane $lane done" $STATUS 2>/dev/null || { say "restarting $lane after the pause"; start_lane $lane; }
    done
  fi
  free=$(df -g "$HOME" | tail -1 | awk '{print $4}')
  [ "$free" -lt 20 ] && say "warning: only ${free} GB free"
  sleep 600
done
say "watchdog reached its 14-hour limit"
