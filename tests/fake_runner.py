#!/usr/bin/env python3
"""A stand-in for the Codex runner (see headtohead/run.py) used in tests: starts the configured MCP server, lets the
oracle solve the task through it, and writes a run folder like the real runner."""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ehr.env import EHREnv  # noqa: E402
from ehr.oracle import OracleAgent  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("cmd")
for flag in ["--harness", "--model", "--context-window", "--lane", "--prompt", "--task", "--mcp-servers",
             "--runs-root", "--wall-clock-s", "--reasoning-effort", "--model-info-dir", "--borrow-model-info"]:
    ap.add_argument(flag)
ap.add_argument("--follow-up", action="append", default=[])
a = ap.parse_args()
cfg = json.loads(Path(a.mcp_servers).read_text())["ehr"]
task_path = cfg["args"][cfg["args"].index("--task") + 1]
def start():
    return subprocess.Popen([cfg["command"], *cfg["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                            env={**os.environ, **cfg.get("env", {})})


proc = start()


def rpc(i, method, params=None):
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n")
    proc.stdin.flush()
    return json.loads(proc.stdout.readline())


rpc(1, "initialize", {"protocolVersion": "2025-06-18"})
assert len(rpc(2, "tools/list")["result"]["tools"]) in (14, 15, 16, 17, 18)  # +2 proxy, +1 v2 list_outputs, +1 ledger
shadow = EHREnv(json.loads(Path(task_path).read_text()))
agent = OracleAgent(shadow)
skip_finish = a.harness == "broken"  # lets tests simulate an agent that stops early
for i in range(3, 300):
    name, args = agent.next_call()
    if name == "finish" and skip_finish:
        break
    shadow.call(name, args)
    rpc(i, "tools/call", {"name": name, "arguments": args})
    if a.follow_up and i % 10 == 0:  # the real runner restarts MCP servers between user messages
        proc.stdin.close()
        proc.wait()
        proc = start()
        rpc(1, "initialize", {"protocolVersion": "2025-06-18"})
    if name == "finish":
        break
proc.stdin.close()
proc.wait()
run_dir = Path(a.runs_root) / f"{a.task}-{int(time.time())}-abc"
run_dir.mkdir(parents=True)
(run_dir / "run.json").write_text(json.dumps({"status": "ended", "exit_reason": "completed", "user_messages": 1 + len(a.follow_up),
                                             "usage": {"input_tokens": 1234, "output_tokens": 56}}))
