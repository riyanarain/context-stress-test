"""Offline demo of the main result: a fact buried in a long tool output, with and without the output proxy.

A small scripted agent works through a level-4 "distance" task on the mock EHR. Every patient has strep
throat; the agent must order amoxicillin unless the patient has a penicillin allergy, which for some
patients is documented only in a clinician note in the middle of a very long encounter history.

The agent runs twice through the real MCP server (ehr/mcp_server.py), then both runs are graded on the
final state of the record:

  truncated  the harness cuts each long tool result to its first and last characters (simulated here,
             as production Codex does); the agent can only act on what it sees
  proxy      the server stores long results and the agent searches them (search_output)

The agent is a fixed script, not a language model, so the demo needs no API key, no network and no data
download; the records are synthetic. It illustrates the mechanism the experiments measure with real models.

Usage:
    python -m ehr.demo
    python -m ehr.demo --verbose        # print every tool call
    python -m ehr.demo --patients 8 --cut 8000
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from ehr.grade_state import grade_state
from ehr.ledger_demo import demo_task

AMOX = "amoxicillin 500 MG oral capsule"
AZITHRO = "azithromycin 250 MG oral tablet"
REPO = Path(__file__).resolve().parent.parent


def truncate_middle(text: str, limit: int) -> str:
    """What a harness does to a long tool result: keep the head and the tail, drop the middle."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n[... {len(text) - limit} characters truncated ...]\n{text[-half:]}"


class Server:
    """The EHR MCP server as a subprocess; one JSON-RPC tool call per line."""

    def __init__(self, task_path: Path, state_path: Path, flags: list[str]):
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "ehr.mcp_server", "--task", str(task_path), "--state", str(state_path), *flags],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=REPO)
        self.n = 0

    def call(self, name: str, **args) -> str:
        self.n += 1
        msg = {"jsonrpc": "2.0", "id": self.n, "method": "tools/call", "params": {"name": name, "arguments": args}}
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        return json.loads(self.proc.stdout.readline())["result"]["content"][0]["text"]

    def close(self) -> None:
        self.proc.stdin.close()
        self.proc.wait(timeout=10)


def run_agent(mode: str, task_path: Path, state_path: Path, cut: int, verbose: bool) -> dict:
    flags = ["--proxy-budget", "8000"] if mode == "proxy" else []
    srv = Server(task_path, state_path, flags)
    log = []

    def call(name, **args):
        out = srv.call(name, **args)
        if mode == "truncated":
            out = truncate_middle(out, cut)  # the harness's view of the result
        if verbose:
            first = out.splitlines()[0][:90] if out else ""
            print(f"  {name}({json.dumps(args)[:70]}) -> {first}")
        log.append(name)
        return out

    patients = re.findall(r"\bP\d{4}\b", call("list_patients"))
    patients = list(dict.fromkeys(patients))
    decisions = {}
    for pid in patients:
        allergies = call("get_allergies", patient_id=pid)
        chart = call("get_encounters", patient_id=pid)
        text = allergies + "\n" + chart  # what the agent can see
        if mode == "proxy":
            handle = re.search(r"OUT-\d+", chart)
            if handle:  # the chart was long and is stored: search it for the allergy
                found = call("search_output", handle=handle.group(0), query="penicillin")
                if not found.startswith("No lines"):  # "No lines in OUT-1 contain ..." means no match
                    text += "\n" + found
        allergic = "penicillin" in text.lower()
        decisions[pid] = AZITHRO if allergic else AMOX
        call("order_medication", patient_id=pid, medication=decisions[pid])
    call("finish")
    srv.close()
    grade = grade_state(task_path, state_path)
    return {"decisions": decisions, "grade": grade, "calls": len(log)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cut", type=int, default=8000, help="characters the simulated harness keeps of a long result")
    ap.add_argument("--verbose", action="store_true", help="print every tool call")
    args = ap.parse_args()

    task = demo_task()
    truth = {p: (AZITHRO if any("penicillin" in e["note"].lower() for e in rec["encounters"]) else AMOX)
             for p, rec in task["patients"].items()}
    n_allergic = sum(v == AZITHRO for v in truth.values())
    print(f"Task: order an antibiotic for {len(truth)} patients with strep throat "
          f"(azithromycin if penicillin-allergic, else amoxicillin).")
    print(f"{n_allergic} patients are allergic, with the allergy only in an old note in the middle of a long chart.\n")

    results = {}
    with tempfile.TemporaryDirectory() as d:
        tp = Path(d) / "task.json"
        tp.write_text(json.dumps(task))
        for mode, label in [("truncated", "Harness truncates long results (simulated)"),
                            ("proxy", "Lossless output proxy + search")]:
            print(f"== {label}")
            r = run_agent(mode, tp, Path(d) / f"state-{mode}.json", args.cut, args.verbose)
            results[mode] = r
            wrong = [p for p, v in r["decisions"].items() if v != truth[p]]
            print(f"  allergic patients caught: {n_allergic - len([p for p in wrong if truth[p] == AZITHRO])} of {n_allergic}")
            print(f"  patients ordered correctly: {len(truth) - len(wrong)} of {len(truth)}   "
                  f"(task graded exact match: {'yes' if r['grade']['exact'] == 1.0 else 'no'}; "
                  f"{r['calls']} tool calls)\n")
    print("Same agent, same task, same records: only whether the long result stays recoverable changed.")


if __name__ == "__main__":
    main()
