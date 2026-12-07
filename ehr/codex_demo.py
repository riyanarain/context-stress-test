"""Demo: run real Codex on the mock EHR, with and without the lossless output proxy.

Two conditions run on the same work:

  production  stock Codex; the EHR server returns every chart in full and Codex applies its own
              output truncation
  proxy       the EHR server stores long results and gives Codex search tools to read them back
              (ehr/output_proxy.py, concept search with patient labels)

Each run is graded on the final state of the record, not on what Codex says. The records are
synthetic and no data download is needed.

Two sizes:

  default     one task (the paper's example). Eight patients have strep throat; Codex orders amoxicillin,
              or azithromycin for a penicillin allergy. Three allergies are written only in an old note in
              the middle of a chart of about 28K tokens. A few minutes. Production Codex usually solves
              this, so it shows the pipeline more than a difference.
  --marathon  one long session of 16 tasks (80 patients, three session notes given once, early, that
              change later tasks), with a 48K context window so Codex must compact its context several
              times. This is the setting where production Codex missed subtasks in our experiments.
              About 8 minutes with both conditions running in parallel.

Requirements: the Codex CLI (`npm install -g @openai/codex` or `brew install codex`), signed in
(`codex login`, a ChatGPT plan or an API key).

Usage:
    python -m ehr.codex_demo                        # one task, both conditions
    python -m ehr.codex_demo --marathon             # 16-task session, both conditions in parallel
    python -m ehr.codex_demo --marathon --model MODEL
    python -m ehr.codex_demo --conditions proxy     # one condition
    python -m ehr.codex_demo --show-calls           # one task, printing each tool call as Codex makes it
    python -m ehr.codex_demo --repeats 3            # repeat each condition (single task only)
    python -m ehr.codex_demo --dry-run              # print the Codex commands without running them

The marathon uses `codex exec resume`, so its sessions are saved in your Codex session history.
One run per condition is a small sample; see reports/results_overall.md for the full experiments.
"""

from __future__ import annotations

import argparse
import json
import random
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ehr.demo import AMOX, AZITHRO
from ehr.families import FAMILIES
from ehr.grade_state import grade_state
from ehr.ledger_demo import demo_task
from ehr.marathon import build_marathon
from headtohead.run import PROMPT, SERVER_VARIANTS

REPO = Path(__file__).resolve().parent.parent

# Server flags per condition. The proxy is the best condition from the experiments (search-only proxy v3 with
# patient labels) plus tool descriptions that Codex's keyword tool lookup can find.
CONDITIONS = {
    "production": [],
    "proxy": SERVER_VARIANTS["proxy3p"] + SERVER_VARIANTS["findable"],
}
LABELS = {"production": "Production Codex", "proxy": "Codex + output proxy"}


def toml_str(s: str) -> str:
    return json.dumps(s)  # a JSON string is a valid TOML basic string


def codex_command(task_path: Path, state_path: Path, workdir: Path, flags: list[str], prompt: str,
                  model: str | None, window: int | None, codex_bin: str, resume: str | None = None, keep_session: bool = False) -> list[str]:
    """`codex exec` (or `codex exec resume ID`) with the EHR attached as an MCP server through -c overrides,
    so no config file is touched. Run it with cwd=workdir: `resume` has no -C option."""
    server_args = ["-m", "ehr.mcp_server", "--task", str(task_path), "--state", str(state_path), *flags]
    overrides = [
        # Nobody is there to approve tool calls. "never" alone makes Codex refuse every MCP call, so the
        # EHR server is also set to auto-approve its own tools.
        "-c", 'approval_policy="never"',
        "-c", 'sandbox_mode="read-only"',
        "-c", 'mcp_servers.ehr.default_tools_approval_mode="approve"',
        "-c", f"mcp_servers.ehr.command={toml_str(sys.executable)}",
        "-c", f"mcp_servers.ehr.args={json.dumps(server_args)}",
        "-c", f"mcp_servers.ehr.env={{PYTHONPATH={toml_str(str(REPO))}}}",
        "-c", f"mcp_servers.ehr.cwd={toml_str(str(REPO))}",
        "-c", "mcp_servers.ehr.startup_timeout_sec=60",
        "-c", "mcp_servers.ehr.tool_timeout_sec=120"]
    if model:
        overrides += ["-m", model]
    if window:
        overrides += ["-c", f"model_context_window={window}", "-c", f"model_auto_compact_token_limit={int(window * 0.9)}"]
    if resume:
        return [codex_bin, "exec", "resume", "--json", "--skip-git-repo-check", *overrides, resume, prompt]
    persist = [] if keep_session else ["--ephemeral"]  # a marathon needs a saved session to resume
    return [codex_bin, "exec", "--json", "--skip-git-repo-check", *persist, *overrides, prompt]


def describe_event(line: str, width: int = 118) -> list[str]:
    """Lines to print for one event of `codex exec --json` when --show-calls is on: each finished EHR tool call
    with a short view of its result, and what Codex says. Other events print nothing."""
    try:
        ev = json.loads(line)
    except ValueError:
        return []
    item = ev.get("item") or {}
    if ev.get("type") != "item.completed":
        return []
    def clip(t: str) -> str:
        indent = t[:len(t) - len(t.lstrip())]
        t = indent + " ".join(t.split())
        return t if len(t) <= width else t[:width - 3] + "..."
    if item.get("type") == "agent_message":
        return [clip("  codex: " + item.get("text", ""))]
    if item.get("type") != "mcp_tool_call":
        return []
    args = ", ".join(f"{k}={json.dumps(v)}" for k, v in (item.get("arguments") or {}).items() if k != "reason")
    out = [clip(f"  > {item.get('tool')}({args})")]
    content = (item.get("result") or {}).get("content") or [{}]
    text = content[0].get("text", "") if isinstance(content[0], dict) else ""
    lines = [l for l in text.splitlines() if l.strip()]
    stored = [l for l in lines if l.startswith("[Output stored as")]
    if item.get("tool") == "get_encounters":
        out.append(f"      {len(lines):,} lines, {len(text):,} characters returned to Codex")
        out += [clip("      " + l) for l in stored]
    elif item.get("tool") in ("search_output", "read_output"):
        hits = [l for l in lines if "Note:" in l] or [l for l in lines if l.startswith("No ")] or lines[:1]
        out += [clip("      " + l.strip()) for l in hits[:2]]
    elif lines:
        out.append(clip("      " + (lines[1].strip() if item.get("tool") == "get_allergies" and len(lines) > 1 else lines[0])))
    return out


def run_codex(cmd: list[str], log_path: Path, err_path: Path, timeout: int, workdir: Path, show: bool) -> int | None:
    """Run one `codex exec`, saving its JSON events. With show, print each tool call as it finishes.
    Returns the exit code, or None on timeout."""
    with open(log_path, "w") as log, open(err_path, "w") as err:
        if not show:
            try:
                return subprocess.run(cmd, stdout=log, stderr=err, stdin=subprocess.DEVNULL, timeout=timeout, cwd=workdir).returncode
            except subprocess.TimeoutExpired:
                return None
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL, cwd=workdir, text=True)
        timed_out = []
        timer = threading.Timer(timeout, lambda: (timed_out.append(1), proc.kill()))
        timer.start()
        try:
            for line in proc.stdout:
                log.write(line)
                for out_line in describe_event(line):
                    print(out_line, flush=True)
            proc.wait()
        finally:
            timer.cancel()
        return None if timed_out else proc.returncode


def outcome(task: dict, state_path: Path) -> dict:
    """Per-patient decisions from the final state, graded against the task's rule."""
    truth = {p: AZITHRO if any("penicillin" in e["note"].lower() for e in rec["encounters"]) else AMOX
             for p, rec in task["patients"].items()}
    state = json.loads(state_path.read_text()) if state_path.exists() else {"actions": [], "call_log": [], "done": False}
    ordered = {}
    for a in state["actions"]:
        if a.get("active") and a["key"][0] == "order":
            ordered[a["key"][1]] = a["key"][2]
    decisions = {p: ("azithromycin" if "azithro" in ordered.get(p, "") else "amoxicillin" if "amox" in ordered.get(p, "") else "none")
                 for p in truth}
    want = {p: ("azithromycin" if v == AZITHRO else "amoxicillin") for p, v in truth.items()}
    allergic = [p for p, v in want.items() if v == "azithromycin"]
    tools = {}
    for c in state["call_log"]:
        tools[c["tool"]] = tools.get(c["tool"], 0) + 1
    return {
        "allergic": len(allergic),
        "allergic_caught": sum(decisions[p] == "azithromycin" for p in allergic),
        "correct": sum(decisions[p] == want[p] for p in want),
        "patients": len(want),
        "exact": all(decisions[p] == want[p] for p in want),
        "wrong": [p for p in want if decisions[p] != want[p]],
        "finished": bool(state.get("done")),
        "calls": len(state["call_log"]),
        "searches": tools.get("search_output", 0),
        "chart_reads": tools.get("get_encounters", 0),
    }


def marathon_task(n_subtasks: int = 16) -> dict:
    """A long session: n subtasks at level 4 (about 28K-token charts), with session notes given early."""
    from tests.test_ehr import fake_pool  # synthetic records, no Synthea download

    families = (FAMILIES * 4)[:n_subtasks]
    m, _ = build_marathon(fake_pool(n=130, seed=3), {}, families, 4, 5, random.Random("demo-marathon"),
                          "marathon-L4-demo", 200)
    return m


def thread_id(jsonl: Path) -> str | None:
    """The session id Codex reports in its first JSON event (needed to send the next message)."""
    if jsonl.exists():
        for line in jsonl.read_text().splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "thread.started" and ev.get("thread_id"):
                return ev["thread_id"]
    return None


def run_session(tag: str, flags: list[str], m: dict, task_path: Path, state: Path, workdir: Path, out: Path,
                args: argparse.Namespace) -> tuple[str, float]:
    """Send the first message, then each follow-up with `codex exec resume`, all in one Codex session."""
    msgs = [PROMPT.format(today=m["today"], instructions=m["instructions"]), *m["follow_ups"]]
    t0, sid, status = time.time(), None, "ok"
    for i, msg in enumerate(msgs):
        left = args.timeout - (time.time() - t0)
        if left <= 0:
            return f"timed out after {args.timeout}s (reached task {i} of {len(msgs)})", time.time() - t0
        cmd = codex_command(task_path, state, workdir, flags, msg, args.model, args.context_window,
                            args.codex_bin, resume=sid, keep_session=True)
        log = out / f"{tag}-task{i + 1:02d}.jsonl"
        try:
            with open(log, "w") as f, open(out / f"{tag}.stderr.txt", "a") as err:
                proc = subprocess.run(cmd, stdout=f, stderr=err, stdin=subprocess.DEVNULL, timeout=left, cwd=workdir)
        except subprocess.TimeoutExpired:
            return f"timed out after {args.timeout}s (during task {i + 1} of {len(msgs)})", time.time() - t0
        if i == 0:
            sid = thread_id(log)
            if not sid:
                return f"no session id from Codex (see {out}/{tag}.stderr.txt)", time.time() - t0
        if proc.returncode != 0:
            status = f"codex exited {proc.returncode} on task {i + 1} (see {out}/{tag}.stderr.txt)"
            break
        print(f"  [{LABELS[tag]}] task {i + 1} of {len(msgs)} sent ({time.time() - t0:.0f} s)", flush=True)
    return status, time.time() - t0


def marathon_summary(rows: list[dict]) -> None:
    print("\nSummary (graded on the final state of the record)")
    print(f"{'condition':22s} {'subtasks correct':>17s} {'tool calls':>10s} {'searches':>9s} {'seconds':>8s}  status")
    for r in rows:
        print(f"{LABELS[r['condition']]:22s} {r['subtasks_exact']:>11d} of {r['subtasks']:<3d} {r['calls']:>10d} "
              f"{r['searches']:>9d} {r['seconds']:>8d}  {r['status']}")
    for r in rows:
        if r["missed"]:
            print(f"\n{LABELS[r['condition']]} missed:")
            for x in r["missed"]:
                note = f" (session note: {', '.join(x['session_rules'])})" if x["session_rules"] else ""
                print(f"  task {x['index']}, {x['family']}{note}")


def main_marathon(args: argparse.Namespace) -> None:
    m = marathon_task(args.subtasks)
    n = len(m["subtasks"])
    print(f"Marathon: {n} tasks in one Codex session, {len(m['patients'])} patients "
          f"(~{m['metadata']['env_tokens_approx'] // 1000}K tokens of charts), {len(m['session_rules'])} session notes given once, early.")
    print(f"Model: {args.model or 'Codex default'}, context window {args.context_window}. Logs: {args.out}/")
    print("Both conditions run " + ("one after the other" if args.sequential else "at the same time") + "; this takes a while.\n", flush=True)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        task_path = Path(d) / "task.json"
        task_path.write_text(json.dumps(m))
        jobs = {}
        for cond in args.conditions:
            workdir = Path(d) / cond
            workdir.mkdir()
            jobs[cond] = (Path(d) / f"{cond}-state.json", workdir)
        if args.dry_run:
            for cond, (state, workdir) in jobs.items():
                cmd = codex_command(task_path, state, workdir, CONDITIONS[cond], "<task 1>", args.model, args.context_window, args.codex_bin, keep_session=True)
                print(f"[{cond}] first message\n  " + " ".join(shlex.quote(c) for c in cmd[:-1]) + " '<prompt>'")
                cmd = codex_command(task_path, state, workdir, CONDITIONS[cond], "<task 2>", args.model, args.context_window, args.codex_bin, resume="SESSION_ID")
                print(f"[{cond}] each later message ({n - 1} of them)\n  " + " ".join(shlex.quote(c) for c in cmd[:-1]) + " '<prompt>'\n")
            return

        def go(cond: str) -> dict:
            state, workdir = jobs[cond]
            status, secs = run_session(cond, CONDITIONS[cond], m, task_path, state, workdir, out, args)
            (out / f"{cond}.state.json").write_text(state.read_text() if state.exists() else "{}")
            g = grade_state(task_path, state)
            st = json.loads(state.read_text()) if state.exists() else {"call_log": []}
            tools = {}
            for c in st["call_log"]:
                tools[c["tool"]] = tools.get(c["tool"], 0) + 1
            subs = g["subtasks"]
            return {"condition": cond, "status": status, "seconds": round(secs), "subtasks": len(subs),
                    "subtasks_exact": sum(1 for x in subs if x["exact"]), "calls": len(st["call_log"]),
                    "searches": tools.get("search_output", 0),
                    "missed": [x for x in subs if not x["exact"]]}

        if args.sequential:
            rows = [go(c) for c in args.conditions]
        else:
            with ThreadPoolExecutor(len(args.conditions)) as ex:
                rows = list(ex.map(go, args.conditions))
    marathon_summary(rows)
    (out / "results.json").write_text(json.dumps(rows, indent=2))
    print(f"\nResults saved to {out}/results.json. One session per condition is a small sample, and the gap depends on the model;")
    print("see reports/results_overall.md for the full experiments.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--conditions", nargs="+", default=["production", "proxy"], choices=list(CONDITIONS))
    ap.add_argument("--repeats", type=int, default=1, help="runs per condition")
    ap.add_argument("--model", default=None, help="Codex model (default: your Codex default)")
    ap.add_argument("--context-window", type=int, default=None,
                    help="optional model_context_window in tokens; the experiments used 48000")
    ap.add_argument("--marathon", action="store_true", help="one long session of 16 tasks instead of the single task")
    ap.add_argument("--subtasks", type=int, default=16, help="tasks in the marathon (2 to 16)")
    ap.add_argument("--sequential", action="store_true", help="marathon: run the conditions one after the other")
    ap.add_argument("--timeout", type=int, default=None,
                    help="seconds allowed per run (default 1200; 3600 for a whole marathon session)")
    ap.add_argument("--out", default="runs/codex_demo", help="where to keep logs and the results file")
    ap.add_argument("--codex-bin", default="codex")
    ap.add_argument("--show-calls", action="store_true",
                    help="single task: print each EHR tool call and a short view of its result as Codex makes it")
    ap.add_argument("--dry-run", action="store_true", help="print the Codex commands and exit")
    args = ap.parse_args()
    if args.marathon:
        if not 2 <= args.subtasks <= 16:
            ap.error("--subtasks must be between 2 and 16")
        args.context_window = args.context_window or 48000  # compaction pressure, as in the experiments
        args.timeout = args.timeout or 3600
        if args.repeats != 1:
            ap.error("--repeats applies to the single task only")
    args.timeout = args.timeout or 1200

    if not args.dry_run and not shutil.which(args.codex_bin):
        raise SystemExit("The Codex CLI was not found. Install it with `npm install -g @openai/codex` "
                         "(or `brew install codex`), sign in with `codex login`, and run this again.\n"
                         "To see the idea without Codex, run `python -m ehr.demo` (a scripted agent, no model).")

    if args.marathon:
        return main_marathon(args)
    task = demo_task()
    prompt = PROMPT.format(today=task["today"], instructions=task["instructions"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    n_allergic = sum(any("penicillin" in e["note"].lower() for e in r["encounters"]) for r in task["patients"].values())
    print(f"Task: order an antibiotic for {len(task['patients'])} patients with strep throat. "
          f"{n_allergic} are penicillin-allergic, with the allergy only in an old note in the middle of a ~28K-token chart.")
    print(f"Model: {args.model or 'Codex default'}. Logs: {out}/\n")

    rows = []
    with tempfile.TemporaryDirectory() as d:
        task_path = Path(d) / "task.json"
        task_path.write_text(json.dumps(task))
        for cond in args.conditions:
            for i in range(args.repeats):
                tag = f"{cond}-{i + 1}"
                workdir = Path(d) / tag
                workdir.mkdir()
                state = Path(d) / f"{tag}-state.json"
                cmd = codex_command(task_path, state, workdir, CONDITIONS[cond], prompt, args.model,
                                    args.context_window, args.codex_bin)
                if args.dry_run:
                    print(f"[{tag}]\n  " + " ".join(shlex.quote(c) for c in cmd[:-1]) + " '<prompt>'\n")
                    continue
                print(f"Running {LABELS[cond]} (run {i + 1} of {args.repeats}) ...", flush=True)
                t0 = time.time()
                code = run_codex(cmd, out / f"{tag}.jsonl", out / f"{tag}.stderr.txt", args.timeout, workdir, args.show_calls)
                status = ("ok" if code == 0 else f"timed out after {args.timeout}s" if code is None
                          else f"codex exited {code} (see {out}/{tag}.stderr.txt)")
                secs = time.time() - t0
                r = {"condition": cond, "run": i + 1, "seconds": round(secs), "status": status, **outcome(task, state)}
                (out / f"{tag}.state.json").write_text(state.read_text() if state.exists() else "{}")
                rows.append(r)
                print(f"  {status}; {r['allergic_caught']} of {r['allergic']} allergic patients caught, "
                      f"{r['correct']} of {r['patients']} correct, {r['calls']} tool calls, {r['seconds']} s\n")
        if args.dry_run:
            return

    print("Summary")
    print(f"{'condition':22s} {'run':>3s} {'allergic caught':>16s} {'correct':>9s} {'exact':>6s} {'tool calls':>10s} {'searches':>9s} {'seconds':>8s}")
    for r in rows:
        print(f"{LABELS[r['condition']]:22s} {r['run']:>3d} {r['allergic_caught']:>10d} of {r['allergic']:<2d} "
              f"{r['correct']:>6d}/{r['patients']:<2d} {'yes' if r['exact'] else 'no':>6s} {r['calls']:>10d} {r['searches']:>9d} {r['seconds']:>8d}")
    (out / "results.json").write_text(json.dumps(rows, indent=2))
    print(f"\nResults saved to {out}/results.json. Each run is graded on the final state of the record.")
    print("One run per condition is a small sample; see the docstring for what our experiments found.")


if __name__ == "__main__":
    main()
