"""Count context compactions in each run, by condition.

Codex logs each compaction as a JSON event with "type":"compacted" (and a
ContextCompaction item). The same event can be copied into several log files,
so we count distinct events: distinct timestamps of "compacted" events, or
distinct ContextCompaction item IDs if there are none.

Usage:
    python -m headtohead.compactions runs/h2h_l4_long runs/h2h_l4_long3 runs/h2h_l4_long16
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from collections import defaultdict
from pathlib import Path

COMPACTED = re.compile(r'"timestamp":"([^"]+)","ordinal":\d+,"type":"compacted"')
ITEM = re.compile(r'"type":"ContextCompaction","id":"([^"]+)"')


def count_compactions(run_dir: Path) -> int:
    stamps, items = set(), set()
    for p in run_dir.rglob("*"):
        if not p.is_file() or p.suffix in (".sqlite", ".sqlite-wal", ".sqlite-shm", ".db"):
            continue
        try:
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        stamps.update(COMPACTED.findall(text))
        items.update(ITEM.findall(text))
    return len(stamps) or len(items)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="+")
    args = ap.parse_args()
    by = defaultdict(list)
    print("folder | condition | run | tasks correct | compactions")
    print("---|---|---|---|---")
    for folder in map(Path, args.folders):
        latest = {}
        for line in (folder / "results.jsonl").read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                latest[r["job"]] = r
        for r in sorted(latest.values(), key=lambda r: (r["task_id"], r["harness"])):
            if not r.get("is_marathon") or not r.get("run_dir") or not Path(r["run_dir"]).exists():
                continue
            n = count_compactions(Path(r["run_dir"]))
            subs = r.get("subtasks") or []
            correct = f"{sum(s['exact'] >= 1 for s in subs)} of {len(subs)}"
            by[(len(subs), r["harness"])].append(n)
            print(f"{folder.name} | {r['harness']} | {r['task_id']} | {correct} | {n}")
    print("\nmarathon length | condition | runs | mean compactions per run")
    print("---|---|---|---")
    for (k, h), ns in sorted(by.items()):
        print(f"{k} tasks | {h} | {len(ns)} | {statistics.mean(ns):.1f}")


if __name__ == "__main__":
    main()
