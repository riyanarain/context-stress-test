"""Demo: run real Codex on the mock EHR, with and without the lossless output proxy.

The task is the one from the paper. Eight synthetic patients all have strep throat; Codex must order
amoxicillin for each, or azithromycin for patients with a penicillin allergy. For some patients the
allergy is documented only in an old clinician note in the middle of a very long chart (about 28K
tokens), so it can be lost when the chart is truncated. Codex works through the EHR as an MCP server.

Two conditions run on the same task:

  production  stock Codex; the EHR server returns every chart in full and Codex applies its own
              output truncation
  proxy       the EHR server stores long results and gives Codex search tools to read them back
              (ehr/output_proxy.py, concept search with patient labels)

Each run is graded on the final state of the record, not on what Codex says.

Requirements: the Codex CLI (`npm install -g @openai/codex` or `brew install codex`), signed in
(`codex login`, a ChatGPT plan or an API key). No Synthea download is needed; the records are synthetic.

Usage:
    python -m ehr.codex_demo                        # both conditions, one run each, default model
    python -m ehr.codex_demo --model MODEL          # choose the model
    python -m ehr.codex_demo --conditions proxy     # one condition
    python -m ehr.codex_demo --repeats 3            # repeat each condition (more runs, more signal)
    python -m ehr.codex_demo --dry-run              # print the Codex commands without running them

A single run per condition shows the mechanism but is a small sample: in our experiments production
Codex fails a given 8-patient task only about 1 time in 20, and the gap is clearest over long sessions
(reports/results_overall.md). Use --repeats to see more.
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
from pathlib import Path

from ehr.demo import AMOX, AZITHRO
from ehr.grade_state import grade_state
from ehr.ledger_demo import demo_task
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
                  model: str | None, window: int | None, codex_bin: str) -> list[str]:
    """`codex exec` with the EHR attached as an MCP server through -c overrides, so no config file is touched."""
    server_args = ["-m", "ehr.mcp_server", "--task", str(task_path), "--state", str(state_path), *flags]
    cmd = [codex_bin, "exec", "--json", "--skip-git-repo-check", "--ephemeral", "-C", str(workdir),
           "-s", "read-only",
           # Nobody is there to approve tool calls. "never" alone makes Codex refuse every MCP call, so the
           # EHR server is also set to auto-approve its own tools.
           "-c", 'approval_policy="never"',
           "-c", 'mcp_servers.ehr.default_tools_approval_mode="approve"',
           "-c", f"mcp_servers.ehr.command={toml_str(sys.executable)}",
           "-c", f"mcp_servers.ehr.args={json.dumps(server_args)}",
           "-c", f"mcp_servers.ehr.env={{PYTHONPATH={toml_str(str(REPO))}}}",
           "-c", f"mcp_servers.ehr.cwd={toml_str(str(REPO))}",
           "-c", "mcp_servers.ehr.startup_timeout_sec=60",
           "-c", "mcp_servers.ehr.tool_timeout_sec=120"]
    if model:
        cmd += ["-m", model]
    if window:
        cmd += ["-c", f"model_context_window={window}", "-c", f"model_auto_compact_token_limit={int(window * 0.9)}"]
    return cmd + [prompt]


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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--conditions", nargs="+", default=["production", "proxy"], choices=list(CONDITIONS))
    ap.add_argument("--repeats", type=int, default=1, help="runs per condition")
    ap.add_argument("--model", default=None, help="Codex model (default: your Codex default)")
    ap.add_argument("--context-window", type=int, default=None,
                    help="optional model_context_window in tokens; the experiments used 48000")
    ap.add_argument("--timeout", type=int, default=1200, help="seconds allowed per run")
    ap.add_argument("--out", default="runs/codex_demo", help="where to keep logs and the results file")
    ap.add_argument("--codex-bin", default="codex")
    ap.add_argument("--dry-run", action="store_true", help="print the Codex commands and exit")
    args = ap.parse_args()

    if not args.dry_run and not shutil.which(args.codex_bin):
        raise SystemExit("The Codex CLI was not found. Install it with `npm install -g @openai/codex` "
                         "(or `brew install codex`), sign in with `codex login`, and run this again.\n"
                         "To see the idea without Codex, run `python -m ehr.demo` (a scripted agent, no model).")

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
                try:
                    with open(out / f"{tag}.jsonl", "w") as log, open(out / f"{tag}.stderr.txt", "w") as err:
                        proc = subprocess.run(cmd, stdout=log, stderr=err, stdin=subprocess.DEVNULL, timeout=args.timeout, cwd=workdir)
                    status = "ok" if proc.returncode == 0 else f"codex exited {proc.returncode} (see {out}/{tag}.stderr.txt)"
                except subprocess.TimeoutExpired:
                    status = f"timed out after {args.timeout}s"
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
