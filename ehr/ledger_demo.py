"""Offline demo of list_my_actions: a scripted session through the real MCP server.

Needs no data, keys or network: it builds a small synthetic level-4 distance
task from the same fake records the tests use, then sends JSON-RPC tool calls
to ehr.mcp_server with the output proxy and the ledger on. The server is
restarted halfway, as agent runners do between marathon messages, to show the
ledger survives. Prints each call with the first line of its result, then the
final list_my_actions output.

Usage:
    python -m ehr.ledger_demo
    python -m ehr.ledger_demo --no-proxy
"""

from __future__ import annotations

import argparse
import io
import json
import random
import tempfile
from pathlib import Path

from ehr.families import BUILDERS
from ehr.mcp_server import serve


def demo_task() -> dict:
    from tests.test_ehr import fake_pool  # synthetic records, no Synthea download

    return BUILDERS["distance"](fake_pool(), 8, 4, random.Random("x-distance-0"), "distance-L4-demo", 200, {})


def run(task_path: Path, state: Path, calls: list[tuple[str, dict]], proxy: bool) -> list[str]:
    msgs = [{"jsonrpc": "2.0", "id": i + 1, "method": "tools/call", "params": {"name": n, "arguments": a}}
            for i, (n, a) in enumerate(calls)]
    out = io.StringIO()
    serve(str(task_path), str(state), io.StringIO("\n".join(json.dumps(m) for m in msgs) + "\n"), out,
          proxy_budget=8000 if proxy else 0, ledger=True)
    return [json.loads(line)["result"]["content"][0]["text"] for line in out.getvalue().splitlines()]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-proxy", action="store_true", help="run without the output proxy")
    args = ap.parse_args()
    task = demo_task()
    pid = next(p for p, rec in task["patients"].items()
               if any("penicillin" in e["note"].lower() for e in rec["encounters"]))
    other = next(p for p in sorted(task["patients"]) if p != pid)
    prov = sorted(task["providers"])[0]
    first = [
        ("list_patients", {}),
        ("get_allergies", {"patient_id": pid}),
        ("get_encounters", {"patient_id": pid}),
    ]
    if not args.no_proxy:
        first.append(("search_output", {"handle": "OUT-1", "query": "allergy"}))
    first += [
        ("order_medication", {"patient_id": pid, "medication": "amoxicillin 500 MG oral capsule",
                              "reason": "strep; no allergy on the allergy list"}),
        ("get_allergies", {"patient_id": other}),
        ("order_medication", {"patient_id": other, "medication": "amoxicillin 500 MG oral capsule"}),
    ]
    second = [  # after a server restart
        ("search_output", {"handle": "OUT-1", "query": "penicillin"}) if not args.no_proxy
        else ("get_encounters", {"patient_id": pid}),
        ("cancel_action", {"action_id": "A001"}),
        ("order_medication", {"patient_id": pid, "medication": "azithromycin 250 MG oral tablet",
                              "reason": "penicillin allergy in an old encounter note"}),
        ("send_message", {"provider_id": prov, "patient_id": pid,
                          "text": "Switched to azithromycin: penicillin allergy found in an old note."}),
        ("list_my_actions", {}),
    ]
    with tempfile.TemporaryDirectory() as d:
        tp, state = Path(d) / "task.json", Path(d) / "state.json"
        tp.write_text(json.dumps(task))
        outs = run(tp, state, first, not args.no_proxy)
        outs += ["-- server restarted --"] + run(tp, state, second, not args.no_proxy)
    calls = first + [("", {})] + second
    for (name, a), out in zip(calls[:-1], outs[:-1]):
        if not name:
            print(out)
            continue
        print(f"{name}({json.dumps(a)[:80]}) -> {out.splitlines()[0][:100] if out else ''}")
    print("\nlist_my_actions() ->\n" + outs[-1])


if __name__ == "__main__":
    main()
