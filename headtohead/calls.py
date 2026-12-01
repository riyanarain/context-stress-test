"""Per-task tool use in marathon runs, and where Codex looked tools up again.

For each marathon in one or more head-to-head result folders, prints one row per
subtask (tasks end at each finish call) with the calls that matter for the
proxy and the ledger: get_encounters, search_output, read_output,
list_my_actions, writes, and whether the subtask was correct.

If the run folder from `ours` is still on disk, it also reads the Codex rollout
and lists, in order, each compaction, each lookup of the tool list (production
Codex treats MCP tools as deferred, so it filters ALL_TOOLS to find them, and
must do so again after a compaction), whether that lookup returned
search_output and list_my_actions, and each script that called search_output or
list_my_actions. Read-only; it never copies run folders.

Usage:
    python -m headtohead.calls runs/ledger_l4_long16 runs/search_l4_long16
    python -m headtohead.calls runs/ledger_l4_long16 --no-rollout
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from headtohead.breakdown import job_paths, latest_results

WRITES = ("hold_medication", "order_medication", "schedule_appointment", "send_message")


def task_rows(call_log: list[dict], task: dict) -> list[dict]:
    fams = [s["family"] for s in task.get("subtasks", [])]
    rows, c, start = [], Counter(), 1
    for i, call in enumerate(call_log, start=1):
        c[call["tool"]] += 1
        if call["tool"] == "finish" or i == len(call_log):
            k = len(rows) + 1
            rows.append({"task": k, "family": fams[k - 1] if k <= len(fams) else "?", "calls": f"{start}-{i}",
                         "enc": c["get_encounters"], "search": c["search_output"], "read": c["read_output"],
                         "lma": c["list_my_actions"], "writes": sum(c[w] for w in WRITES),
                         "cancel": c["cancel_action"]})
            c, start = Counter(), i + 1
    return rows


def rollout_events(run_dir: Path) -> list[str]:
    """Compactions, tool-list lookups and proxy/ledger calls from a Codex rollout, labeled by task."""
    paths = sorted(run_dir.glob("harness/codex_home/sessions/**/rollout*.jsonl"))
    if not paths:
        return []
    out, task, lookups = [], 0, {}
    for line_no, line in enumerate(paths[0].read_text(errors="ignore").splitlines()):
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            continue
        p = o.get("payload") or {}
        if o.get("type") == "compacted":
            out.append(f"task {task}: compaction (rollout line {line_no})")
            continue
        if o.get("type") != "response_item":
            continue
        if p.get("type") == "message" and p.get("role") == "user":
            text = " ".join(c.get("text", "") for c in p.get("content", []) if isinstance(c, dict))
            if re.search(r"Task \d+ of \d+\. Patients", text) or (task == 0 and "Task:" in text):
                task += 1
        elif p.get("type") == "custom_tool_call":
            src = p.get("input", "")
            if "ALL_TOOLS" in src:
                lookups[p.get("call_id")] = (task, src, line_no)
            used = [t for t in ("search_output", "read_output", "list_my_actions") if f"__{t}(" in src]
            if used:
                out.append(f"task {task}: script calls {', '.join(used)} (rollout line {line_no})")
        elif p.get("type") == "custom_tool_call_output" and p.get("call_id") in lookups:
            t, src, ln = lookups.pop(p["call_id"])
            names = set(re.findall(r"mcp__ehr__(\w+)", json.dumps(p.get("output"))))
            m = re.search(r"filter\((.*)\)", src)
            flt = " ".join((m.group(1) if m else src).split())[:80]
            out.append(f"task {t}: tool lookup filter({flt}) -> {len(names)} ehr tools, "
                       f"search_output {'yes' if 'search_output' in names else 'NO'}, "
                       f"list_my_actions {'yes' if 'list_my_actions' in names else 'no'} (rollout line {ln})")
    return out


def report(folders: list[Path], rollouts: bool = True) -> str:
    L = []
    for folder in folders:
        for r in sorted(latest_results(folder), key=lambda r: (r["harness"], r["task_id"])):
            if not r.get("is_marathon"):
                continue
            task_path, state_path = job_paths(folder, r["job"])
            if not state_path or not state_path.exists() or not task_path or not task_path.exists():
                continue
            state = json.loads(state_path.read_text())
            task = json.loads(task_path.read_text())
            exact = {s["index"]: s["exact"] for s in r.get("subtasks") or []}
            L += [f"\n## {folder.name} {r['task_id']} {r['harness']}: "
                  f"{sum(1 for v in exact.values() if v >= 1)} of {len(exact)} subtasks, {len(state['call_log'])} calls\n",
                  "| task | family | calls | get_encounters | search_output | read_output | list_my_actions | writes | cancels | correct |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
            for row in task_rows(state["call_log"], task):
                ok = exact.get(row["task"])
                L.append(f"| {row['task']} | {row['family']} | {row['calls']} | {row['enc']} | {row['search']} | "
                         f"{row['read']} | {row['lma']} | {row['writes']} | {row['cancel']} | "
                         f"{'yes' if ok and ok >= 1 else 'no' if ok is not None else ''} |")
            if rollouts and r.get("run_dir") and Path(r["run_dir"]).exists():
                ev = rollout_events(Path(r["run_dir"]))
                if ev:
                    L += ["", "Rollout events:", ""] + [f"- {e}" for e in ev]
    return "\n".join(L) if L else "No marathon runs found."


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--no-rollout", action="store_true", help="skip the Codex rollouts")
    args = ap.parse_args()
    print(report([Path(f).expanduser() for f in args.folders if Path(f).expanduser().exists()], not args.no_rollout))


if __name__ == "__main__":
    main()
