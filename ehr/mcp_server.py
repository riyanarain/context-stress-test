"""The mock EHR as a stdio MCP server, so any MCP-capable agent (Codex, ours) can use it.

No dependencies: it speaks MCP's JSON-RPC over newline-delimited stdin/stdout.
After every tool call it writes the environment's state to --state, so the run
can be graded afterwards with `python -m ehr.grade_state`. If --state already
exists for the same task, the server continues from it, because agent runners
restart MCP servers between user messages. The runner deletes the state file
before each new run.

Usage (normally launched by the agent from an MCP config):
    python -m ehr.mcp_server --task data/ehr/tasks/update-L2-000.json --state /path/state.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ehr.env import EHREnv, tool_specs

PROTOCOL_DEFAULT = "2025-06-18"


def tool_list(task: dict | None = None) -> list[dict]:
    return [
        {"name": n, "description": d,
         "inputSchema": {"type": "object", "properties": props, "required": req}}
        for n, d, props, req in tool_specs(task)
    ]


def save_state(env: EHREnv, path: Path) -> None:
    state = {
        "task_id": env.task["task_id"],
        "patients": env.patients,  # includes observations added by fired events
        "inbox": env.inbox,
        "events": env.events,
        "actions": env.actions,
        "done": env.done,
        "n_calls": env.n_calls,
        "call_log": env.call_log,
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(path)


def handle(env: EHREnv, state_path: Path, msg: dict) -> dict | None:
    method = msg.get("method")
    mid = msg.get("id")
    if mid is None:  # notification, e.g. notifications/initialized
        return None
    if method == "initialize":
        proto = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL_DEFAULT
        result = {"protocolVersion": proto, "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "mock-ehr", "version": "1.0"}}
    elif method == "tools/list":
        result = {"tools": tool_list(env.task)}
    elif method == "tools/call":
        p = msg.get("params") or {}
        out = env.call(p.get("name", ""), p.get("arguments") or {})
        save_state(env, state_path)
        result = {"content": [{"type": "text", "text": out}], "isError": out.startswith("Error")}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def restore_state(env: EHREnv, state: dict) -> None:
    """Continue from a saved state. Agent runners restart MCP servers between user messages
    (each marathon follow-up), so the environment must survive restarts."""
    env.patients = state["patients"]
    env.inbox = state["inbox"]
    env.events = state["events"]
    env.actions = state["actions"]
    env.done = state["done"]
    env.n_calls = state.get("n_calls", 0)
    env.n_writes = sum(1 for a in state["actions"])
    env.call_log = state.get("call_log", [])


def serve(task_path: str, state_path: str, inp=sys.stdin, out=sys.stdout) -> None:
    task = json.loads(Path(task_path).read_text())
    env = EHREnv(task)
    sp = Path(state_path)
    sp.parent.mkdir(parents=True, exist_ok=True)
    if sp.exists():
        prev = json.loads(sp.read_text())
        if prev.get("task_id") == task["task_id"]:
            restore_state(env, prev)
    save_state(env, sp)
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        msgs = msg if isinstance(msg, list) else [msg]
        replies = [r for r in (handle(env, sp, m) for m in msgs) if r is not None]
        for r in replies:
            out.write(json.dumps(r) + "\n")
        out.flush()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", required=True)
    ap.add_argument("--state", required=True)
    args = ap.parse_args()
    serve(args.task, args.state)


if __name__ == "__main__":
    main()
