"""Grade a run from the state file the MCP server wrote.

Usage:
    python -m ehr.grade_state --task data/ehr/tasks/update-L2-000.json --state runs/.../ehr_state.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ehr.env import EHREnv
from ehr.grade import grade


def env_from_state(task: dict, state: dict) -> EHREnv:
    env = EHREnv(task)
    env.patients = state["patients"]
    env.inbox = state["inbox"]
    env.events = state["events"]
    env.actions = state["actions"]
    env.done = state["done"]
    env.n_calls = state.get("n_calls", 0)
    return env


def grade_state(task_path: str | Path, state_path: str | Path) -> dict:
    task = json.loads(Path(task_path).read_text())
    p = Path(state_path)
    if not p.exists():
        env = EHREnv(task)  # the server never started: nothing was done
    else:
        env = env_from_state(task, json.loads(p.read_text()))
    return {**grade(env), "tool_calls": env.n_calls}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True)
    ap.add_argument("--state", required=True)
    args = ap.parse_args()
    print(json.dumps(grade_state(args.task, args.state), indent=2))


if __name__ == "__main__":
    main()
