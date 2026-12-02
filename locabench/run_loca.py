"""Run LOCA-bench tasks through the lab runner (ours), so Codex, ADAPT and our proxy see the same tasks.

The lab's ADAPT paper (Table 2) reports Codex, Codex + CLM, Codex + Scroll and ADAPT on LOCA-bench with
gpt-6-luna, medium effort, a 48K working context and a one-hour limit. This runner adds our output proxy
(codex-shipped+proxy) on the same tasks.

Per job: build the task's environment and reset it (LOCA writes the local databases and files), start
one aggregate MCP server in front of the task's servers (locabench/aggregate_server.py, with the proxy for
+proxy), run `ours run` with the task prompt, then score with the environment's own check
(env.step("claim_done"), the same call LOCA's Claude runner uses). Scoring needs no LLM.

Run with LOCA-bench's Python (it imports LOCA's environments):
    ~/Developer/LOCA-bench/.venv/bin/python locabench/run_loca.py --scales 8k 64k 128k --states 0 \
        --harnesses codex-shipped codex-shipped+proxy codex-shipped+proxy2 codex --out runs/loca
Jobs already completed in <out>/results.jsonl are skipped.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOCA = Path.home() / "Developer/LOCA-bench"
sys.path[:0] = [str(LOCA), str(REPO)]
# LOCA's Claude runner holds the MCP setup helper; it imports the Claude Agent SDK, which we don't need.
for m in ("claude_agent_sdk", "claude_agent_sdk.types"):
    sys.modules.setdefault(m, types.ModuleType(m))
for n in ("query", "ClaudeAgentOptions", "ClaudeSDKClient"):
    setattr(sys.modules["claude_agent_sdk"], n, None)
for n in ("HookMatcher", "SyncHookJSONOutput", "HookContext"):
    setattr(sys.modules["claude_agent_sdk.types"], n, None)

from inference.run_claude_agent import dynamic_import_class, setup_mcp_servers  # noqa: E402

from headtohead.run import VARIANTS, find_run_dir, split_condition, usage_from_run_json  # noqa: E402

AGG = REPO / "locabench" / "aggregate_server.py"
# Servers that need a newer MCP SDK than LOCA's own servers (mcp 1.12): installed with `uv tool install`.
ISOLATED_TOOLS = {"excel-mcp-server": str(Path.home() / ".local/bin/excel-mcp-server")}
# Same flags as headtohead.run's SERVER_VARIANTS. findable and ledger2 are EHR-server features (tool text written
# for patient charts, an action log of EHR writes), so "all changes" has no LOCA version.
_P2 = ["--proxy-budget", "8000", "--proxy-v2"]
SERVER_FLAGS = {"proxy": ["--proxy-budget", "8000"], "proxy2": _P2,
                "proxy3": _P2 + ["--proxy-search", "concept", "--proxy-synonyms"],
                "proxy3p": _P2 + ["--proxy-search", "concept", "--proxy-synonyms", "--proxy-patient-labels"]}


def load_jobs(scales, states, tasks):
    jobs = []
    for s in scales:
        configs = json.loads((LOCA / f"task-configs/final_{s}_set_config.json").read_text())["configurations"]
        seen = {}
        for c in configs:  # configs come as 5 states (seeds) per task type, in order
            k = seen[c["name"]] = seen.get(c["name"], -1) + 1
            if k in states and (not tasks or c["name"] in tasks):
                jobs.append((s, k, c))
    return jobs


def job_id(scale, state, cfg, cond):
    return f"{cfg['name']}-{scale}-s{state}__{cond}"


def prompt_for(user_prompt: str, agent_ws: Path, cond: str) -> str:
    _, variant = split_condition(cond)
    extra = "".join(VARIANTS[v] for v in (variant.split("+") if variant else []) if v in VARIANTS)
    return (f"{user_prompt}\n\nUse the tools of the MCP server named \"loca\" to do this task. The workspace the task "
            f"mentions is {agent_ws}; the loca tools read and write files there. When you have finished, call the "
            f"claim_done tool.{extra}")


def run_job(args, scale, state, cfg, cond, out: Path) -> dict:
    jid = job_id(scale, state, cfg, cond)
    jdir = (out / "jobs" / jid).resolve()
    if jdir.exists():
        subprocess.run(["rm", "-rf", str(jdir)])
    ws, aw = jdir / "task", jdir / "task" / "agent_workspace"
    for d in (ws / "local_db", aw, aw / "memory"):
        d.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    row = {"job": jid, "task": cfg["name"], "scale": scale, "state": state, "harness": cond, "model": args.model,
           "window": args.window}
    try:
        params = {k: (v.replace("{task_workspace}", str(ws)).replace("{agent_workspace}", str(aw)) if isinstance(v, str) else v)
                  for k, v in cfg["env_params"].items()}
        params.setdefault("task_dir", str(ws))
        env = dynamic_import_class(cfg["env_class"])(**params)
        children = setup_mcp_servers(json.loads(json.dumps(cfg["mcp_servers"])), ws, aw)
        for c in children["mcpServers"].values():  # LOCA's configs say "python"; use this environment's
            if c.get("command") == "python":
                c["command"] = sys.executable
            elif c.get("command") in ISOLATED_TOOLS:
                c["command"] = ISOLATED_TOOLS[c["command"]]
            elif c.get("command") == "uv" and "run" in c.get("args", []):
                # `uv --directory mcp_convert run python server.py` builds an env with MCP SDK 2, which these servers
                # don't support; run the script with this environment's Python (mcp 1.12) from the same folder.
                a = c["args"]
                c["cwd"] = a[a.index("--directory") + 1] if "--directory" in a else c.get("cwd")
                rest = a[a.index("run") + 1:]
                c["command"], c["args"] = sys.executable, rest[1:] if rest and rest[0] == "python" else rest
            elif c.get("command") == "uvx":  # uvx pulls the newest MCP SDK, which LOCA's servers (cli-mcp-server) don't support
                c["args"] = ["--with", "mcp<2", *c.get("args", [])]
        user_prompt, _ = env.reset()  # what LOCA's tool wrapper calls the user prompt
    except Exception as e:  # noqa: BLE001
        return {**row, "status": "setup_error", "error": repr(e)[:500], "accuracy": 0.0, "seconds": round(time.time() - t0, 1)}
    (jdir / "children.json").write_text(json.dumps(children, indent=1))
    harness, variant = split_condition(cond)
    flags = [f for v in (variant.split("+") if variant else []) for f in SERVER_FLAGS.get(v, [])]
    mcp = {"loca": {"command": sys.executable,
                    "args": [str(AGG), "--children", str(jdir / "children.json"), "--state", str(jdir / "proxy_state.json"), *flags],
                    "env": {"PYTHONPATH": str(REPO)},
                    # LOCA child servers can take over a minute to start at 128K; Codex waits 30 s by default.
                    "startup_timeout_sec": 600, "tool_timeout_sec": 600}}
    (jdir / "mcp_servers.json").write_text(json.dumps(mcp, indent=1))
    task_id = f"loca-{cfg['name']}-{scale}-s{state}-{cond.replace('+', '-')}"
    cmd = [args.ours_bin, "run", "--harness", harness, "--model", args.model, "--context-window", str(args.window),
           "--lane", args.lane, "--prompt", prompt_for(user_prompt, aw, cond), "--task", task_id,
           "--mcp-servers", str(jdir / "mcp_servers.json"), "--runs-root", str(Path(args.runs_root).expanduser()),
           "--wall-clock-s", str(args.wall_clock_s)]
    with open(jdir / "ours.log", "w") as log:
        proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
    run_dir = find_run_dir(Path(args.runs_root).expanduser(), task_id, t0)
    run = {}
    if run_dir and (run_dir / "run.json").exists():
        try:
            run = json.loads((run_dir / "run.json").read_text())
        except json.JSONDecodeError:
            pass
    slog = jdir / "proxy_state.servers.log"
    skipped = sorted({l.split("skipping MCP server ")[1].split(":")[0] for l in (slog.read_text().splitlines() if slog.exists() else [])
                      if "skipping MCP server " in l})
    if skipped:  # the agent ran without some of the task's tools: not a valid result
        return {**row, "status": "server_error", "error": f"MCP servers failed to start: {skipped}", "accuracy": 0.0,
                "run_dir": str(run_dir) if run_dir else None, "seconds": round(time.time() - t0, 1)}
    try:
        _, reward, _, _, info = env.step("claim_done")
        feedback = str(info)[:2000]
    except Exception as e:  # noqa: BLE001
        reward, feedback = 0.0, f"evaluation error: {e!r}"[:2000]
    return {**row, "status": run.get("exit_reason") or run.get("status") or "unknown", "exit_code": proc.returncode,
            "accuracy": float(reward or 0.0), "feedback": feedback, "run_dir": str(run_dir) if run_dir else None,
            "seconds": round(time.time() - t0, 1), "usage": usage_from_run_json(run)}


def report(out: Path) -> str:
    latest = {}
    for line in (out / "results.jsonl").read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            latest[r["job"]] = r
    groups = {}
    for r in latest.values():
        groups.setdefault((r["scale"], r["harness"]), []).append(r)
    order = {"8k": 0, "16k": 1, "32k": 2, "64k": 3, "96k": 4, "128k": 5, "256k": 6}
    lines = ["scale | condition | n | accuracy | completed", "---|---|---|---|---"]
    for (s, h), rs in sorted(groups.items(), key=lambda x: (order.get(x[0][0], 9), x[0][1])):
        acc = sum(r["accuracy"] for r in rs) / len(rs)
        done = sum(r["status"] == "completed" for r in rs)
        lines.append(f"{s} | {h} | {len(rs)} | {acc:.3f} | {done}/{len(rs)}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scales", nargs="+", default=["8k"])
    ap.add_argument("--states", nargs="+", type=int, default=[0], help="which of the 5 seeds per task type")
    ap.add_argument("--tasks", nargs="*", default=None, help="task type names (default: all 15)")
    ap.add_argument("--harnesses", nargs="+", default=["codex-shipped", "codex-shipped+proxy", "codex-shipped+proxy2", "codex"])
    ap.add_argument("--model", default="gpt-6-luna")
    ap.add_argument("--window", type=int, default=48000)
    ap.add_argument("--lane", default="subscription")
    ap.add_argument("--wall-clock-s", type=int, default=3600, help="one hour, as in the ADAPT paper")
    ap.add_argument("--ours-bin", default=str(Path.home() / ".ours/bin/ours"))
    ap.add_argument("--runs-root", default="~/ours-work/runs")
    ap.add_argument("--out", default="runs/loca")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.report:
        print(report(out))
        return
    results = out / "results.jsonl"
    latest = {}
    if results.exists():
        for line in results.read_text().splitlines():
            r = json.loads(line)
            latest[r["job"]] = r["status"]
    done = {j for j, st in latest.items() if st == "completed"}  # the latest row decides, so a job can be invalidated
    jobs = [(s, k, c, h) for s, k, c in load_jobs(args.scales, set(args.states), args.tasks) for h in args.harnesses
            if job_id(s, k, c, h) not in done]
    print(f"{len(jobs)} runs to do ({len(done)} already completed)", flush=True)
    for s, k, c, h in jobs:
        r = run_job(args, s, k, c, h, out)
        with results.open("a") as f:
            f.write(json.dumps(r) + "\n")
        print(f"{r['job']:60s} status={r['status']:12s} acc={r['accuracy']:.2f} {r['seconds']}s", flush=True)
    print("\n" + report(out))


if __name__ == "__main__":
    main()
