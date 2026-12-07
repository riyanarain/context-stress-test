"""Run mock-EHR tasks through a Codex runner with several conditions and context windows.

Each run gets the EHR as an MCP server (ehr/mcp_server.py). The server saves the
environment state after every tool call, and we grade from that state.

The runner is an external command (--runner-bin) that launches Codex and writes a run folder. It
is called as

    RUNNER run --harness H --model M --context-window N --lane L --prompt P --task ID \
        --mcp-servers FILE --runs-root DIR --wall-clock-s S [--follow-up TEXT ...]

where --mcp-servers is a JSON file naming the "ehr" server, and the run folder (a directory under
DIR whose name starts with ID) holds run.json with a status or exit_reason. The runner used for the
reported results is not part of this repo; tests/fake_runner.py shows the contract. The EHR, the
proxy, task generation and grading do not need it (see README.md, "Demo").

Examples:
    python -m headtohead.run --dry-run
    python -m headtohead.run --families update distance --levels 0 2 --limit 1 \
        --harnesses codex-shipped codex-shipped+proxy --windows 48000 --out runs/h2h_pilot
    python -m headtohead.run --report runs/h2h_pilot
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ehr.families import FAMILIES
from ehr.variants import VARIANT_FAMILIES
from ehr.grade_state import grade_state

REPO = Path(__file__).resolve().parent.parent

PROMPT = """You are an operations agent working in a hospital's electronic health record (EHR) system.
All patient data is synthetic. Today's date is {today}.
Use the tools of the MCP server named "ehr" to read records and take actions. Actions only happen
through those tools; writing a file or describing an action does not perform it.
When the task is complete, call the ehr tool "finish".

Task:
{instructions}"""


# Prompt additions tested on top of a harness, written as HARNESS+VARIANT (e.g. codex-shipped+verify).
VARIANTS = {
    "verify": """
Before you call finish, check your work against the system, not your memory:
1. Write down every action the task requires, patient by patient.
2. Re-read the current records for each affected patient (labs, medications, appointments) and the inbox.
3. Confirm each required action is recorded, cancel any action that no longer applies, and take any that are missing.
If a tool output was cut short, query it again more narrowly (for example with test_name) before relying on it.
If you see an [ALERT], re-read the records it mentions.""",
}


# Variants that change the tool server instead of the prompt.
_PROXY2 = ["--proxy-budget", "8000", "--proxy-v2"]
SERVER_VARIANTS = {
    "proxy": ["--proxy-budget", "8000"],  # lossless output proxy (ehr/output_proxy.py)
    # Proxy v2: every result stored, list_outputs, search without a handle; one variant per search method.
    "proxy2": _PROXY2,  # literal search, as in proxy
    "proxy2-terms": _PROXY2 + ["--proxy-search", "terms"],
    "proxy2-fuzzy": _PROXY2 + ["--proxy-search", "fuzzy"],
    "proxy2-records": _PROXY2 + ["--proxy-search", "records"],
    "proxy2-bm25": _PROXY2 + ["--proxy-search", "bm25"],
    "proxy2-records-syn": _PROXY2 + ["--proxy-search", "records", "--proxy-synonyms"],
    "proxy2-bm25-syn": _PROXY2 + ["--proxy-search", "bm25", "--proxy-synonyms"],
    "proxy2-toc": _PROXY2 + ["--proxy-toc"],
    "proxy2-full": _PROXY2 + ["--proxy-search", "bm25", "--proxy-synonyms", "--proxy-toc"],
    "proxy3": _PROXY2 + ["--proxy-search", "concept", "--proxy-synonyms"],  # concept search (ehr/search_bench.py)
    "proxy3-digest": _PROXY2 + ["--proxy-search", "concept", "--proxy-synonyms", "--proxy-digest"],
    # proxy3 plus patient labels: a patient ID filter scopes the search, and results name each handle's patient.
    "proxy3p": _PROXY2 + ["--proxy-search", "concept", "--proxy-synonyms", "--proxy-patient-labels"],
    # bm25 + synonyms with patient labels: proxy3p with only the search method changed (no concept table).
    "proxy2-bm25-syn-p": _PROXY2 + ["--proxy-search", "bm25", "--proxy-synonyms", "--proxy-patient-labels"],
    "ledger": ["--ledger"],  # automatic action log with evidence links (ehr/ledger.py)
    # Ledger v2 (reports/ledger_v2.md): the server pushes short records into results the agent reads anyway.
    "ledger-push": ["--ledger", "--ledger-push"],  # earlier actions on a patient, shown when it is read again
    "ledger-finish": ["--ledger", "--ledger-finish"],  # finish lists the current task's actions
    "ledger-gap": ["--ledger", "--ledger-gap"],  # process nudge: a write notes cut outputs never searched
    "ledger2": ["--ledger", "--ledger-push", "--ledger-finish"],
    "ledger2-gap": ["--ledger", "--ledger-push", "--ledger-finish", "--ledger-gap"],
    # Findable proxy tools (reports/ledger_v2.md): descriptions with the words Codex filters its tool list on, and a
    # cut-output note that names the hidden lines and the EHR tools. Text only; stacks with any proxy or ledger variant.
    "findable": ["--proxy-findable"],
}


# Variants of locabench/run_loca.py only: valid condition names, but the EHR runner rejects them (server_args).
LOCA_VARIANTS = {"findable-loca", "ledger2-loca", "pagedread-loca"}


def split_condition(cond: str) -> tuple[str, str | None]:
    """HARNESS or HARNESS+VARIANT[+VARIANT...]; returns the harness and the variants joined by '+'."""
    harness, *variants = cond.split("+")
    for v in variants:
        if v not in VARIANTS and v not in SERVER_VARIANTS and v not in LOCA_VARIANTS:
            raise SystemExit(f"unknown variant {v!r}; known: {sorted(VARIANTS) + sorted(SERVER_VARIANTS)}")
    if len(set(variants)) != len(variants):
        raise SystemExit(f"repeated variant in {cond!r}")
    return harness, "+".join(variants) or None


def condition_variants(cond: str) -> list[str]:
    _, variant = split_condition(cond)
    return variant.split("+") if variant else []


def server_args(cond: str) -> list[str]:
    """Extra MCP server flags for a condition, from its server variants in order."""
    variants = condition_variants(cond)
    if LOCA_VARIANTS & set(variants):
        raise SystemExit(f"{sorted(LOCA_VARIANTS & set(variants))} exist only on LOCA (locabench/run_loca.py): {cond!r}")
    if "findable" in variants and not any(v.startswith(("proxy", "ledger")) for v in variants):
        raise SystemExit(f"findable changes only proxy and ledger tool text; add a proxy or ledger variant in {cond!r}")
    return [a for v in variants for a in SERVER_VARIANTS.get(v, [])]


def load_tasks(task_dirs, families, levels, limit) -> list[tuple[Path, dict]]:
    out, seen = [], defaultdict(int)
    files = [f for d in ([task_dirs] if isinstance(task_dirs, (str, Path)) else task_dirs) for f in sorted(Path(d).glob("*.json"))]
    for f in files:
        t = json.loads(f.read_text())
        if t["level"] not in levels or (t["family"] != "marathon" and t["family"] not in families):
            continue
        key = (t["family"], t["level"])
        seen[key] += 1
        if limit and seen[key] > limit:
            continue
        out.append((f.resolve(), t))
    return out


def run_task_id(task: dict, cond: str, window: int) -> str:
    return f"{task['task_id']}-{cond.replace('+', '-')}-w{window}"


def job_id(task: dict, harness: str, window: int) -> str:
    return f"{task['task_id']}__{harness}__w{window}"


def mcp_config(task_path: Path, state_path: Path, python: str, extra_args: list[str] | None = None) -> dict:
    return {"ehr": {"command": python,
                    "args": ["-m", "ehr.mcp_server", "--task", str(task_path), "--state", str(state_path),
                             *(extra_args or [])],
                    "env": {"PYTHONPATH": str(REPO)}}}


def find_run_dir(runs_root: Path, run_task_id: str, started: float) -> Path | None:
    cands = [d for d in runs_root.glob(f"{run_task_id}*") if d.is_dir() and d.stat().st_mtime >= started - 5]
    return max(cands, key=lambda d: d.stat().st_mtime) if cands else None


def usage_from_run_json(run: dict) -> dict:
    """Pull token counts from run.json without assuming its exact layout."""
    found = {}

    def walk(o, prefix=""):
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, (int, float)) and "token" in k.lower():
                    found[(prefix + k).strip(".")] = v
                else:
                    walk(v, prefix + k + ".")

    walk(run)
    return found


def locate_state(state: Path, run_dir: Path | None) -> Path:
    """The state file, or a copy the server wrote inside the agent workspace (older relative-path runs)."""
    if state.exists() or run_dir is None:
        return state
    hits = sorted((run_dir / "workspace").rglob("ehr_state.json"), key=lambda p: p.stat().st_mtime)
    return hits[-1] if hits else state


def regrade(out: Path) -> None:
    """Recompute grades for finished runs in a results folder, without rerunning anything."""
    path = out / "results.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    tasks = {}
    for r in rows:
        cfg = json.loads((out / "jobs" / r["job"] / "mcp_servers.json").read_text())["ehr"]["args"]
        task_path = Path(cfg[cfg.index("--task") + 1])
        state = Path(cfg[cfg.index("--state") + 1])
        if not state.is_absolute():
            state = out / "jobs" / r["job"] / "ehr_state.json"
        run_dir = Path(r["run_dir"]) if r.get("run_dir") else None
        r.update(grade_state(task_path, locate_state(state, run_dir)))
        tasks[r["job"]] = r
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"regraded {len(rows)} runs")


def build_command(args, task: dict, cond: str, window: int, mcp_path: Path) -> list[str]:
    harness, _ = split_condition(cond)
    prompt = PROMPT.format(today=task["today"], instructions=task["instructions"])
    for v in condition_variants(cond):
        if v in VARIANTS:
            prompt += "\n" + VARIANTS[v]
    cmd = [args.runner_bin, "run", "--harness", harness, "--model", args.model, "--context-window", str(window),
           "--lane", args.lane, "--prompt", prompt,
           "--task", run_task_id(task, cond, window), "--mcp-servers", str(mcp_path),
           "--runs-root", str(Path(args.runs_root).expanduser()),
           "--wall-clock-s", str(args.wall_clock_s * max(1, len(task.get("subtasks", [])) // 2))]
    for fu in task.get("follow_ups", []):
        cmd += ["--follow-up", fu]
    if args.reasoning_effort:
        cmd += ["--reasoning-effort", args.reasoning_effort]
    if args.model_info_dir:
        cmd += ["--model-info-dir", args.model_info_dir]
    if args.borrow_model_info:
        cmd += ["--borrow-model-info", args.borrow_model_info]
    return cmd


def run_one(args, task_path: Path, task: dict, harness: str, window: int, out: Path) -> dict:
    jid = job_id(task, harness, window)
    jdir = (out / "jobs" / jid).resolve()  # absolute: the agent starts the server from its own workspace
    jdir.mkdir(parents=True, exist_ok=True)
    state = jdir / "ehr_state.json"
    if state.exists():
        state.unlink()
    mcp_path = jdir / "mcp_servers.json"
    mcp_path.write_text(json.dumps(mcp_config(task_path, state, args.python, server_args(harness)), indent=2))
    cmd = build_command(args, task, harness, window, mcp_path)
    runs_root = Path(args.runs_root).expanduser()
    runs_root.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    with open(jdir / "runner.log", "w") as log:
        proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
    run_dir = find_run_dir(runs_root, run_task_id(task, harness, window), t0)
    run = {}
    if run_dir and (run_dir / "run.json").exists():
        try:
            run = json.loads((run_dir / "run.json").read_text())
        except json.JSONDecodeError:
            run = {}
    state = locate_state(state, run_dir)
    g = grade_state(task_path, state)
    return {
        "job": jid, "task_id": task["task_id"], "family": task["family"], "level": task["level"],
        "harness": harness, "window": window, "model": args.model,
        "exit_code": proc.returncode, "status": run.get("exit_reason") or run.get("status") or "unknown",
        "run_dir": str(run_dir) if run_dir else None, "seconds": round(time.time() - t0, 1),
        "usage": usage_from_run_json(run),
        "marathon_id": task["task_id"] if task.get("subtasks") else task.get("metadata", {}).get("marathon_id"),
        "is_marathon": bool(task.get("subtasks")), **g,
    }


def report(out: Path) -> str:
    path = out / "results.jsonl"
    latest = {}
    for line in path.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            latest[r["job"]] = r
    g = defaultdict(list)
    for r in latest.values():
        g[(r["family"], r["level"], r["window"], r["harness"])].append(r)
    lines = ["family | level | window | harness | n | exact | f1 | finished | tool calls | statuses",
             "---|---|---|---|---|---|---|---|---|---"]
    for (fam, lvl, win, h), rs in sorted(g.items()):
        st = defaultdict(int)
        for r in rs:
            st[r["status"]] += 1
        lines.append(f"{fam} | {lvl} | {win} | {h} | {len(rs)} | {statistics.mean(r['exact'] for r in rs):.2f} | "
                     f"{statistics.mean(r['f1'] for r in rs):.2f} | {statistics.mean(1.0 if r['finished'] else 0.0 for r in rs):.2f} | "
                     f"{statistics.mean(r['tool_calls'] for r in rs):.0f} | {dict(st)}")
    lines += marathon_table(list(latest.values()))
    return "\n".join(lines)


def marathon_table(rows: list[dict]) -> list[str]:
    """Per condition: subtask accuracy run one at a time vs inside one marathon session."""
    mar = [r for r in rows if r.get("is_marathon")]
    if not mar:
        return []
    out = ["", "Marathon vs single tasks (same subtasks; exact = share of subtasks fully correct)", "",
           "marathon | window | harness | single-task exact | marathon exact | drop | marathon status",
           "---|---|---|---|---|---|---"]
    for m in sorted(mar, key=lambda r: (r["marathon_id"], r["window"], r["harness"])):
        singles = [r for r in rows if not r.get("is_marathon") and r.get("marathon_id") == m["marathon_id"]
                   and r["harness"] == m["harness"] and r["window"] == m["window"]]
        single = statistics.mean(r["exact"] for r in singles) if singles else None
        mx = m.get("subtask_exact_mean", 0.0)
        drop = f"{single - mx:+.2f}" if single is not None else "n/a"
        out.append(f"{m['marathon_id']} | {m['window']} | {m['harness']} | "
                   f"{f'{single:.2f} ({len(singles)})' if single is not None else 'not run'} | {mx:.2f} | {drop} | {m['status']}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", nargs="+", default=["data/ehr/tasks"],
                    help="task folders; for marathons use data/ehr/marathon data/ehr/marathon_singles")
    ap.add_argument("--families", nargs="+", default=FAMILIES + VARIANT_FAMILIES, choices=FAMILIES + VARIANT_FAMILIES)
    ap.add_argument("--levels", nargs="+", type=int, default=[0, 2])
    ap.add_argument("--limit", type=int, default=1, help="tasks per (family, level); 0 = all")
    ap.add_argument("--harnesses", nargs="+",
                    default=["codex-shipped", "codex-shipped+verify", "codex-shipped+proxy"],
                    help="conditions: a harness, or HARNESS+VARIANT[+VARIANT...] (verify: prompt addition; proxy: lossless "
                         "output proxy; proxy2, proxy2-bm25, ...: proxy v2 with one search method each, see SERVER_VARIANTS; "
                         "proxy3, proxy3p: concept search, proxy3p with patient-scoped search and patient labels; "
                         "ledger: list_my_actions action log; ledger-push, ledger-finish, ledger-gap, ledger2, ledger2-gap: ledger v2; "
                         "findable: proxy and ledger tool descriptions that keyword tool lookups find), "
                         "e.g. codex-shipped+proxy2-full+ledger, codex-shipped+proxy+ledger2 or codex-shipped+proxy+findable")
    ap.add_argument("--windows", nargs="+", type=int, default=[48000])
    ap.add_argument("--model", default="gpt-5.6-terra")
    ap.add_argument("--lane", default="subscription", choices=["subscription", "api"])
    ap.add_argument("--reasoning-effort", default=None)
    ap.add_argument("--model-info-dir", default=None)
    ap.add_argument("--borrow-model-info", default=None)
    ap.add_argument("--wall-clock-s", type=int, default=1800)
    ap.add_argument("--runner-bin", default="codex-runner", help="external command that launches Codex (see the module docstring)")
    ap.add_argument("--runs-root", default="~/codex-runs", help="where the runner writes its run folders (outside the repo)")
    ap.add_argument("--python", default=sys.executable, help="python that runs the EHR MCP server")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--out", default="runs/h2h")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--report", default=None, help="print the summary table for a results folder and exit")
    ap.add_argument("--regrade", default=None, help="recompute grades for a results folder from saved state, then report")
    args = ap.parse_args()

    if args.regrade:
        regrade(Path(args.regrade))
        print(report(Path(args.regrade)))
        return
    if args.report:
        print(report(Path(args.report)))
        return

    tasks = load_tasks(args.tasks, args.families, args.levels, args.limit)
    if not tasks:
        raise SystemExit(f"no tasks in {args.tasks}; run python -m ehr.generate (or ehr.marathon) first")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    results = out / "results.jsonl"
    done = set()
    if results.exists():
        for line in results.read_text().splitlines():
            r = json.loads(line)
            if r["status"] == "completed":
                done.add(r["job"])
    for h in args.harnesses:  # fail before any run on a bad condition
        server_args(h)
    jobs = [(p, t, h, w) for w in args.windows for p, t in tasks for h in args.harnesses
            if job_id(t, h, w) not in done]
    print(f"{len(jobs)} runs to do ({len(done)} already completed)")
    if args.dry_run:
        for p, t, h, w in jobs[:3]:
            cmd = build_command(args, t, h, w, out / "jobs" / job_id(t, h, w) / "mcp_servers.json")
            print(" ".join(shlex.quote(c) for c in cmd)[:400] + " ...")
        return

    def work(job):
        r = run_one(args, *job, out)
        with results.open("a") as f:
            f.write(json.dumps(r) + "\n")
        print(f"{r['job']:45s} status={r['status']:10s} exact={r['exact']:.0f} f1={r['f1']:.2f} "
              f"calls={r['tool_calls']} {r['seconds']}s", flush=True)
        return r

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        list(ex.map(work, jobs))
    print("\n" + report(out))


if __name__ == "__main__":
    main()
