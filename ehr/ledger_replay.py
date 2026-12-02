"""Replay a logged run's tool calls through the server with ledger v2 options, offline.

Reads a job folder written by headtohead.run (ehr_state.json with the full
call_log, and mcp_servers.json with the task path and server flags), replays
every call twice through the real server code: once with the flags the run
used, once with ledger v2 options added. Prints each call where the two results
differ, with the text the options added. That is exactly what the agent would
have seen at that call if it had made the same calls up to there. After the
first note the real agent might have acted differently, so later notes are
counterfactual.

The plain replay is checked against the logged final actions, so a mismatch
(for example a task file that changed since the run) is reported.

Needs no keys or network, only the run's job folder and its task file.

Usage:
    python -m ehr.ledger_replay ~/runs/ledger_l4_long16/jobs/marathon-L4-000__codex-shipped+proxy+ledger__w48000 --gap
    python -m ehr.ledger_replay JOB --push --finish --gap --patients P0055 P0677
    python -m ehr.ledger_replay JOB --all --tools order_medication finish
    python -m ehr.ledger_replay JOB --patient-labels --tools search_output   # proxy v2 runs: --proxy-patient-labels
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ehr.env import EHREnv
from ehr.ledger import ActionLedger
from ehr.mcp_server import build_parser, call_tool
from ehr.output_proxy import OutputProxy

OPTIONS = ("push", "finish", "gap")


def server_flags(job: Path) -> tuple[Path, dict]:
    """Task path and parsed server flags from a job's mcp_servers.json."""
    args = json.loads((job / "mcp_servers.json").read_text())["ehr"]["args"]
    ns = build_parser().parse_args(args[args.index("-m") + 2:] if "-m" in args else args)
    return Path(ns.task), vars(ns)


def make_session(task: dict, flags: dict, options: dict | None = None):
    env = EHREnv(task)
    proxy = None
    if flags.get("proxy_budget"):
        proxy = OutputProxy(flags["proxy_budget"], v2=flags.get("proxy_v2", False),
                            search=flags.get("proxy_search", "literal"), synonyms=flags.get("proxy_synonyms", False),
                            toc=flags.get("proxy_toc", False), digest=flags.get("proxy_digest", False),
                            findable=flags.get("proxy_findable", False),
                            patient_labels=flags.get("proxy_patient_labels", False))
    opts = {k: bool((options or {}).get(k) or flags.get(f"ledger_{k}")) for k in OPTIONS}
    ledger = ActionLedger(**opts) if (flags.get("ledger") or any(opts.values())) else None
    return env, (lambda name, args: call_tool(env, proxy, name, args, ledger))


def replay(task: dict, calls: list[dict], flags: dict, options: dict, patient_labels: bool = False) -> list[dict]:
    """One row per call: index (1-based tool call number), tool, args, base and v2 results. patient_labels adds
    --proxy-patient-labels to the second session."""
    base_env, base = make_session(task, flags)
    v2_env, v2 = make_session(task, dict(flags, proxy_patient_labels=True) if patient_labels else flags, options)
    rows = []
    for i, c in enumerate(calls, start=1):
        a, b = base(c["tool"], c.get("args") or {}), v2(c["tool"], c.get("args") or {})
        rows.append({"call": i, "tool": c["tool"], "args": c.get("args") or {}, "base": a, "v2": b})
    rows.append({"base_actions": base_env.actions, "v2_actions": v2_env.actions})
    return rows


def added(row: dict) -> str:
    a, b = row["base"], row["v2"]
    return b[len(a):].strip() if b.startswith(a) else b


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job", help="job folder with ehr_state.json and mcp_servers.json")
    ap.add_argument("--task", default=None, help="task file, if it moved since the run")
    for k in OPTIONS:
        ap.add_argument(f"--{k}", action="store_true", help=f"add --ledger-{k}")
    ap.add_argument("--all", action="store_true", help="all three options")
    ap.add_argument("--patient-labels", action="store_true", help="add --proxy-patient-labels (runs with --proxy-v2)")
    ap.add_argument("--patients", nargs="*", default=None, help="only notes that mention these patients")
    ap.add_argument("--tools", nargs="*", default=None, help="only notes on these tools")
    args = ap.parse_args()

    job = Path(args.job).expanduser()
    task_path, flags = server_flags(job)
    task = json.loads(Path(args.task or task_path).expanduser().read_text())
    state = json.loads((job / "ehr_state.json").read_text())
    options = {k: args.all or getattr(args, k) for k in OPTIONS}
    if not any(options.values()) and not args.patient_labels:
        sys.exit("choose at least one of --push --finish --gap --patient-labels (or --all)")
    rows = replay(task, state["call_log"], flags, options, args.patient_labels)
    final = rows.pop()
    logged = [(a["key"], a["active"]) for a in state["actions"]]
    replayed = [(a["key"], a["active"]) for a in final["base_actions"]]
    print(f"{job.name}: {len(rows)} calls replayed; options "
          f"{', '.join([k for k, v in options.items() if v] + (['patient-labels'] if args.patient_labels else []))}; "
          f"plain replay {'matches' if logged == replayed else 'DOES NOT match'} the logged actions")

    task_no, n_notes = 1, 0
    for r in rows:
        if r["v2"] != r["base"]:
            note = added(r)
            if args.patients and not any(p.upper() in note for p in args.patients):
                pass
            elif args.tools and r["tool"] not in args.tools:
                pass
            else:
                n_notes += 1
                a = json.dumps(r["args"])
                print(f"\n[task {task_no}] call #{r['call']} {r['tool']}({a[:120]})")
                print("  base result: " + r["base"].splitlines()[0][:140] if r["base"] else "  base result: (empty)")
                tag = "added: " if r["v2"].startswith(r["base"]) else "now:   "  # a replaced result, not a note
                print("  " + tag + note.replace("\n", "\n         "))
        if r["tool"] == "finish":
            task_no += 1
    print(f"\n{n_notes} calls with notes shown.")


if __name__ == "__main__":
    main()
