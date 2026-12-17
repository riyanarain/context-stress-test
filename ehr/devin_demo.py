"""Demo: run the Devin CLI on the mock EHR, with and without the lossless output proxy.

The Devin version of ehr/codex_demo.py. Same tasks, same EHR server, same grading on the final state of
the record. Two conditions:

  production  stock Devin; the EHR server returns every chart in full and Devin's harness handles
              long results its own way
  proxy       the EHR server stores long results and gives Devin search tools to read them back
              (the best proxy condition from the Codex experiments: concept search, patient labels,
              findable tool descriptions)

Devin can reach the EHR only through MCP tools. Each condition runs in its own empty folder with a
project config that allows the EHR tools and denies Devin's own file, search, shell and edit tools,
and the task file lives in a different folder. After each run the script reads Devin's exported
trajectory and reports any tool call that was not an EHR tool, so a run that got around the MCP
server is flagged instead of counted silently.

Differences from the Codex runs, to keep in mind when comparing numbers:
  - Devin's context window cannot be set, so the marathon does not get the forced 48K window that
    made production Codex compact. Devin compacts on its own schedule.
  - The model is whatever Devin uses unless you pass --model (see `devin models list`).

Requirements: the Devin CLI (`brew install --cask devin-cli` or `curl -fsSL https://cli.devin.ai/install.sh | bash`),
signed in (`devin auth login`). Runs use your Devin plan's usage.

Usage:
    python -m ehr.devin_demo --dry-run              # print the Devin commands and config, run nothing
    python -m ehr.devin_demo --check                # one tiny run that only lists the EHR tools (isolation check)
    python -m ehr.devin_demo                        # strep task, both conditions
    python -m ehr.devin_demo --conditions proxy     # one condition
    python -m ehr.devin_demo --repeats 3
    python -m ehr.devin_demo --marathon             # 16-task session, both conditions in parallel
    python -m ehr.devin_demo --marathon --subtasks 4 --model MODEL
"""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ehr.codex_demo import CONDITIONS, marathon_task, outcome
from ehr.grade_state import grade_state
from ehr.ledger_demo import demo_task
from headtohead.run import PROMPT

REPO = Path(__file__).resolve().parent.parent
LABELS = {"production": "Production Devin", "proxy": "Devin + output proxy"}

# Devin's built-in tools, all denied so the EHR server is the only way to see the records.
# A deny rule always wins over an allow rule (docs.devin.ai/cli/reference/permissions).
DENY = ["read", "edit", "write", "grep", "glob", "exec", "Fetch(*)"]
ALLOW = ["mcp__ehr__*"]

CHECK_PROMPT = ("List the names of the tools the MCP server named \"ehr\" offers, then stop. "
                "Do not call any tool except to list them, and do not take any action.")


def write_config(workdir: Path, task_path: Path, state_path: Path, flags: list[str]) -> None:
    """Project config for one condition: the EHR as a stdio MCP server, and permissions that allow only it."""
    server_args = ["-m", "ehr.mcp_server", "--task", str(task_path), "--state", str(state_path), *flags]
    cfg = workdir / ".devin"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "mcp_config.json").write_text(json.dumps({"mcpServers": {"ehr": {
        "command": sys.executable, "args": server_args, "env": {"PYTHONPATH": str(REPO)}}}}, indent=2))
    (cfg / "config.json").write_text(json.dumps({"permissions": {"allow": ALLOW, "deny": DENY}}, indent=2))


def devin_command(prompt_file: Path, export: Path, model: str | None, devin_bin: str, resume: bool = False) -> list[str]:
    """`devin -p` with the prompt from a file. Run it with cwd=workdir, which holds the project config.
    resume continues the latest session in that folder (each condition has its own folder)."""
    cmd = [devin_bin, "-p", "--prompt-file", str(prompt_file), "--permission-mode", "normal",
           "--respect-workspace-trust", "false", "--export", str(export)]
    if model:
        cmd += ["--model", model]
    if resume:
        cmd.insert(1, "--continue")
    return cmd


def tool_calls(export: Path) -> list[str]:
    """Tool names called in an exported trajectory (ATIF). Read loosely: any list under "tool_calls"."""
    if not export.exists():
        return []
    try:
        data = json.loads(export.read_text())
    except ValueError:
        return []
    names: list[str] = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "tool_calls" and isinstance(v, list):
                    for c in v:
                        if isinstance(c, dict):
                            fn = c.get("function")
                            names.append(str(c.get("function_name") or c.get("name")
                                             or (fn.get("name") if isinstance(fn, dict) else fn) or "?"))
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(data)
    return names


def ehr_tool_names() -> set[str]:
    from ehr.mcp_server import tool_list
    return {t["name"] for t in tool_list(demo_task(), proxy=True, ledger=True)}


def is_ehr_tool(name: str, known: set[str] | None = None) -> bool:
    """An EHR tool however the trajectory names it: mcp__ehr__get_encounters, ehr.get_encounters, get_encounters."""
    known = known if known is not None else ehr_tool_names()
    bare = name.replace(".", "__").split("__")[-1]
    return bare in known and (name == bare or "ehr" in name)


def run_turn(cmd: list[str], workdir: Path, log: Path, timeout: float) -> int | None:
    with open(log, "a") as f:
        try:
            return subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                  timeout=timeout, cwd=workdir).returncode
        except subprocess.TimeoutExpired:
            return None


def run_session(tag: str, cond: str, msgs: list[str], task_path: Path, state: Path, root: Path, out: Path,
                args: argparse.Namespace) -> dict:
    """All messages in one Devin session: the first with -p, the rest with --continue."""
    workdir = root / tag
    workdir.mkdir()
    write_config(workdir, task_path, state, CONDITIONS[cond])
    log, t0, status, last_export = out / f"{tag}.log.txt", time.time(), "ok", None
    log.write_text("")
    for i, msg in enumerate(msgs):
        left = args.timeout - (time.time() - t0)
        if left <= 0:
            status = f"timed out (reached message {i + 1} of {len(msgs)})"
            break
        pf = root / f"{tag}-prompt{i + 1:02d}.txt"
        pf.write_text(msg)
        last_export = out / f"{tag}-turn{i + 1:02d}.atif.json"
        code = run_turn(devin_command(pf, last_export, args.model, args.devin_bin, resume=i > 0), workdir, log, left)
        if code is None:
            status = f"timed out during message {i + 1} of {len(msgs)}"
            break
        if code != 0:
            status = f"devin exited {code} on message {i + 1} (see {log})"
            break
        if len(msgs) > 1:
            print(f"  [{LABELS[cond]}] message {i + 1} of {len(msgs)} done ({time.time() - t0:.0f} s)", flush=True)
    calls = [n for p in sorted(out.glob(f"{tag}-turn*.atif.json")) for n in tool_calls(p)]
    # Each export may hold the whole conversation so far; the last one is the most complete.
    final_calls = tool_calls(last_export) if last_export else []
    names = final_calls or calls
    known = ehr_tool_names()
    other = sorted({n for n in names if not is_ehr_tool(n, known)})
    (out / f"{tag}.state.json").write_text(state.read_text() if state.exists() else "{}")
    return {"tag": tag, "condition": cond, "status": status, "seconds": round(time.time() - t0),
            "non_ehr_tools": other, "exported_tool_calls": len(names)}


def leak_note(r: dict) -> str:
    if r["non_ehr_tools"]:
        return "NOT ISOLATED: called " + ", ".join(r["non_ehr_tools"])
    return "only EHR tools" if r["exported_tool_calls"] else "no trajectory exported, isolation unchecked"


def main_single(args: argparse.Namespace, out: Path) -> None:
    task = demo_task()
    prompt = CHECK_PROMPT if args.check else PROMPT.format(today=task["today"], instructions=task["instructions"])
    n_allergic = sum(any("penicillin" in e["note"].lower() for e in r["encounters"]) for r in task["patients"].values())
    if not args.check:
        print(f"Task: order an antibiotic for {len(task['patients'])} patients with strep throat. "
              f"{n_allergic} are penicillin-allergic, with the allergy only in an old note in the middle of a ~28K-token chart.")
    print(f"Model: {args.model or 'Devin default'}. Logs: {out}/\n")
    rows = []
    with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as runs:
        task_path = Path(d) / "task.json"  # kept out of every Devin folder
        task_path.write_text(json.dumps(task))
        for cond in args.conditions:
            for i in range(args.repeats):
                tag = f"{cond}-{i + 1}"
                state = Path(d) / f"{tag}-state.json"
                print(f"Running {LABELS[cond]} (run {i + 1} of {args.repeats}) ...", flush=True)
                r = run_session(tag, cond, [prompt], task_path, state, Path(runs), out, args)
                if not args.check:
                    r.update(outcome(task, state))
                rows.append(r)
                if args.check:
                    print(f"  {r['status']}; {leak_note(r)}; see {out}/{tag}.log.txt for the tool list\n")
                else:
                    print(f"  {r['status']}; {r['allergic_caught']} of {r['allergic']} allergic patients caught, "
                          f"{r['correct']} of {r['patients']} correct, {r['calls']} EHR calls; {leak_note(r)}; {r['seconds']} s\n")
    (out / "results.json").write_text(json.dumps(rows, indent=2))
    if args.check:
        return
    print("Summary (graded on the final state of the record)")
    print(f"{'condition':22s} {'run':>3s} {'allergic caught':>16s} {'correct':>9s} {'exact':>6s} {'EHR calls':>9s} {'searches':>9s}  isolation")
    for r in rows:
        print(f"{LABELS[r['condition']]:22s} {r['tag'].rsplit('-', 1)[1]:>3s} {r['allergic_caught']:>10d} of {r['allergic']:<2d} "
              f"{r['correct']:>6d}/{r['patients']:<2d} {'yes' if r['exact'] else 'no':>6s} {r['calls']:>9d} {r['searches']:>9d}  {leak_note(r)}")
    print(f"\nResults saved to {out}/results.json.")


def main_marathon(args: argparse.Namespace, out: Path) -> None:
    m = marathon_task(args.subtasks)
    msgs = [PROMPT.format(today=m["today"], instructions=m["instructions"]), *m["follow_ups"]]
    print(f"Marathon: {len(msgs)} tasks in one Devin session, {len(m['patients'])} patients, "
          f"{len(m['session_rules'])} session notes given once, early. Devin's context window is its own (not 48K).")
    print(f"Model: {args.model or 'Devin default'}. Logs: {out}/\n", flush=True)
    with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as runs:
        task_path = Path(d) / "task.json"
        task_path.write_text(json.dumps(m))

        def go(cond: str) -> dict:
            state = Path(d) / f"{cond}-state.json"
            r = run_session(cond, cond, msgs, task_path, state, Path(runs), out, args)
            subs = grade_state(task_path, state)["subtasks"]
            st = json.loads(state.read_text()) if state.exists() else {"call_log": []}
            r.update({"subtasks": len(subs), "subtasks_exact": sum(1 for x in subs if x["exact"]),
                      "calls": len(st["call_log"]),
                      "searches": sum(1 for c in st["call_log"] if c["tool"] == "search_output"),
                      "missed": [x for x in subs if not x["exact"]]})
            return r

        if args.sequential:
            rows = [go(c) for c in args.conditions]
        else:
            with ThreadPoolExecutor(len(args.conditions)) as ex:
                rows = list(ex.map(go, args.conditions))
    print("\nSummary (graded on the final state of the record)")
    print(f"{'condition':22s} {'subtasks correct':>17s} {'EHR calls':>9s} {'searches':>9s} {'seconds':>8s}  status; isolation")
    for r in rows:
        print(f"{LABELS[r['condition']]:22s} {r['subtasks_exact']:>11d} of {r['subtasks']:<3d} {r['calls']:>9d} "
              f"{r['searches']:>9d} {r['seconds']:>8d}  {r['status']}; {leak_note(r)}")
    for r in rows:
        if r["missed"]:
            print(f"\n{LABELS[r['condition']]} missed:")
            for x in r["missed"]:
                note = f" (session note: {', '.join(x['session_rules'])})" if x["session_rules"] else ""
                print(f"  task {x['index']}, {x['family']}{note}")
    (out / "results.json").write_text(json.dumps(rows, indent=2))
    print(f"\nResults saved to {out}/results.json.")


def dry_run(args: argparse.Namespace) -> None:
    root = Path(tempfile.mkdtemp(prefix="devin_demo_dry_"))
    for cond in args.conditions:
        workdir = root / cond
        write_config(workdir, Path("/tmp/TASK.json"), Path(f"/tmp/{cond}-state.json"), CONDITIONS[cond])
        print(f"[{cond}] folder {workdir}")
        for f in ("mcp_config.json", "config.json"):
            print(f"  .devin/{f}:\n    " + (workdir / ".devin" / f).read_text().replace("\n", "\n    "))
        print("  first message:\n    " + " ".join(shlex.quote(c) for c in devin_command(Path("PROMPT1.txt"), Path("turn01.atif.json"), args.model, args.devin_bin)))
        print("  later messages:\n    " + " ".join(shlex.quote(c) for c in devin_command(Path("PROMPT2.txt"), Path("turn02.atif.json"), args.model, args.devin_bin, resume=True)) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--conditions", nargs="+", default=["production", "proxy"], choices=list(CONDITIONS))
    ap.add_argument("--repeats", type=int, default=1, help="runs per condition (single task only)")
    ap.add_argument("--model", default=None, help="Devin model (default: your Devin default; see `devin models list`)")
    ap.add_argument("--marathon", action="store_true", help="one long session of 16 tasks instead of the single task")
    ap.add_argument("--subtasks", type=int, default=16, help="tasks in the marathon (2 to 16)")
    ap.add_argument("--sequential", action="store_true", help="marathon: run the conditions one after the other")
    ap.add_argument("--timeout", type=int, default=None, help="seconds per session (default 1200; 3600 for a marathon)")
    ap.add_argument("--out", default="runs/devin_demo", help="where to keep logs, trajectories and results")
    ap.add_argument("--devin-bin", default="devin")
    ap.add_argument("--check", action="store_true",
                    help="tiny run per condition that only asks Devin to list the EHR tools: checks login, MCP wiring and isolation")
    ap.add_argument("--dry-run", action="store_true", help="print the config and Devin commands and exit")
    args = ap.parse_args()
    if args.marathon and not 2 <= args.subtasks <= 16:
        ap.error("--subtasks must be between 2 and 16")
    if args.marathon and (args.repeats != 1 or args.check):
        ap.error("--repeats and --check apply to the single task only")
    args.timeout = args.timeout or (3600 if args.marathon else 1200)
    if args.dry_run:
        return dry_run(args)
    if not shutil.which(args.devin_bin):
        raise SystemExit("The Devin CLI was not found. Install it with `brew install --cask devin-cli` "
                         "(or `curl -fsSL https://cli.devin.ai/install.sh | bash`), sign in with `devin auth login`, and run this again.")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    return main_marathon(args, out) if args.marathon else main_single(args, out)


if __name__ == "__main__":
    main()
