"""The mock EHR as a stdio MCP server, so any MCP-capable agent (for example Codex) can use it.

No dependencies: it speaks MCP's JSON-RPC over newline-delimited stdin/stdout.
After every tool call it writes the environment's state to --state, so the run
can be graded afterwards with `python -m ehr.grade_state`. If --state already
exists for the same task, the server continues from it, because agent runners
restart MCP servers between user messages. The runner deletes the state file
before each new run.

Usage (normally launched by the agent from an MCP config):
    python -m ehr.mcp_server --task data/ehr/tasks/update-L2-000.json --state /path/state.json

Optional server-side fixes (all off by default): --proxy-budget N stores long
outputs under handles (ehr/output_proxy.py), --proxy-findable makes the
proxy tools findable by keyword tool lookups, and --proxy-patient-labels names
each handle's patient in results and lets a patient ID filter scope a search; --ledger adds list_my_actions, an
automatic action log with evidence links (ehr/ledger.py); --ledger-push,
--ledger-finish and --ledger-gap append short server records to results the
agent reads anyway (ledger v2, also in ehr/ledger.py; each implies --ledger).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ehr.env import EHREnv, tool_specs
from ehr.ledger import LEDGER_TOOL_SPECS, LEDGER_TOOL_SPECS_FINDABLE, LEDGER_TOOLS, ActionLedger
from ehr.output_proxy import PROXY_TOOL_SPECS, PROXY_TOOLS, SEARCH_METHODS, OutputProxy

PROTOCOL_DEFAULT = "2025-06-18"
RESULT_BUDGET = 8000  # ledger v2 notes never push a result past this many characters (or the proxy budget)


def tool_list(task: dict | None = None, proxy: bool | OutputProxy | None = False, ledger: bool = False,
              findable: bool = False) -> list[dict]:
    """findable (--proxy-findable): keyword-rich descriptions for the proxy tools and list_my_actions."""
    extra = proxy.tool_specs() if isinstance(proxy, OutputProxy) else (PROXY_TOOL_SPECS if proxy else [])
    ledger_specs = (LEDGER_TOOL_SPECS_FINDABLE if findable else LEDGER_TOOL_SPECS) if ledger else []
    specs = list(tool_specs(task)) + list(extra) + ledger_specs
    return [
        {"name": n, "description": d,
         "inputSchema": {"type": "object", "properties": props, "required": req}}
        for n, d, props, req in specs
    ]


def save_state(env: EHREnv, path: Path, proxy: OutputProxy | None = None, ledger: ActionLedger | None = None) -> None:
    state = {
        "task_id": env.task["task_id"],
        "patients": env.patients,  # includes observations added by fired events
        "inbox": env.inbox,
        "events": env.events,
        "actions": env.actions,
        "done": env.done,
        "n_calls": env.n_calls,
        "call_log": env.call_log,
        "stored_outputs": proxy.store if proxy else {},
    }
    if proxy and proxy.meta:
        state["stored_meta"] = proxy.meta
    if ledger:
        state["ledger"] = ledger.to_state()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(path)


def _server_tool(env: EHREnv, name: str, args: dict, out: str) -> str:
    """Book-keeping for tools the server adds (proxy, ledger): they count as calls for timed events."""
    env.n_calls += 1
    env.call_log.append({"tool": name, "args": args})
    alerts = env._advance_events(name, args)
    return out + ("\n\n" + "\n".join(alerts) if alerts else "")


def call_tool(env: EHREnv, proxy: OutputProxy | None, name: str, args: dict,
              ledger: ActionLedger | None = None) -> str:
    if isinstance(args, str):  # the env accepts JSON strings; the ledger needs a dict
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError:
            return env.call(name, args)
    args = args or {}
    if ledger and name in LEDGER_TOOLS:
        return _server_tool(env, name, args, ledger.list_actions(env, args))
    before = {a["id"]: a["active"] for a in env.actions} if ledger else {}
    unseen = ({m["id"] for m in env.inbox if m.get("delivered") and not m.get("seen")}
              if ledger and ledger.v2 and name == "read_inbox" else None)
    handle = None
    if proxy and name in PROXY_TOOLS:
        out = _server_tool(env, name, args, proxy.call(name, args))
    else:
        out = env.call(name, args)
        if proxy:
            out = proxy.wrap(out, name, args)
            handle = proxy.last_handle
    if ledger:
        ledger.observe(env, name, args, out, before, handle)
        note = ledger.annotate(env, name, args, out, before, unseen) if ledger.v2 else ""
        if note:
            out = _append(out, note, proxy.budget if proxy else RESULT_BUDGET)
    return out


def _append(out: str, note: str, budget: int) -> str:
    """Append a ledger note, keeping a result that fits the budget within it (the note is cut, or dropped)."""
    if len(out) > budget:  # already over (no proxy): the note goes on the end, at its own capped size
        return out + "\n\n" + note
    room = budget - len(out) - 2
    if len(note) <= room:
        return out + "\n\n" + note
    if room < 120:
        return out
    return out + "\n\n" + note[: room - 4] + "...]"


def handle(env: EHREnv, state_path: Path, msg: dict, proxy: OutputProxy | None = None,
           ledger: ActionLedger | None = None, findable: bool = False) -> dict | None:
    method = msg.get("method")
    mid = msg.get("id")
    if mid is None:  # notification, e.g. notifications/initialized
        return None
    if method == "initialize":
        proto = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL_DEFAULT
        result = {"protocolVersion": proto, "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "mock-ehr", "version": "1.0"}}
    elif method == "tools/list":
        result = {"tools": tool_list(env.task, proxy, ledger is not None, findable)}
    elif method == "tools/call":
        p = msg.get("params") or {}
        out = call_tool(env, proxy, p.get("name", ""), p.get("arguments") or {}, ledger)
        save_state(env, state_path, proxy, ledger)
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


def serve(task_path: str, state_path: str, inp=sys.stdin, out=sys.stdout, proxy_budget: int = 0,
          proxy_options: dict | None = None, ledger: bool = False, ledger_options: dict | None = None) -> None:
    """proxy_options go to OutputProxy: v2, search, synonyms, toc, digest, findable, patient_labels (see ehr/output_proxy.py; findable
    also rewrites list_my_actions' description, and does so even without the proxy).
    ledger_options go to ActionLedger: push, finish, gap (any of them turns the ledger on)."""
    task = json.loads(Path(task_path).read_text())
    env = EHREnv(task)
    findable = bool((proxy_options or {}).get("findable"))
    proxy = OutputProxy(proxy_budget, **(proxy_options or {})) if proxy_budget > 0 else None
    lopts = {k: bool(v) for k, v in (ledger_options or {}).items()}
    ledger = ledger or any(lopts.values())
    book = ActionLedger(**lopts) if ledger else None
    sp = Path(state_path)
    sp.parent.mkdir(parents=True, exist_ok=True)
    if sp.exists():
        prev = json.loads(sp.read_text())
        if prev.get("task_id") == task["task_id"]:
            restore_state(env, prev)
            if proxy:
                proxy.store.update(prev.get("stored_outputs") or {})
                proxy.meta.update(prev.get("stored_meta") or {})
            if book:
                book = ActionLedger(prev.get("ledger"), **lopts)
    save_state(env, sp, proxy, book)
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        msgs = msg if isinstance(msg, list) else [msg]
        replies = [r for r in (handle(env, sp, m, proxy, book, findable) for m in msgs) if r is not None]
        for r in replies:
            out.write(json.dumps(r) + "\n")
        out.flush()


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--proxy-budget", type=int, default=0,
                    help="store tool outputs longer than this many characters and return a handle (0 = off)")
    ap.add_argument("--proxy-v2", action="store_true",
                    help="store every tool result (short ones are still shown in full), add list_outputs, and let "
                         "search_output search all stored outputs when no handle is given")
    ap.add_argument("--proxy-search", default="literal", choices=SEARCH_METHODS,
                    help="how search_output matches (default literal, the original behavior)")
    ap.add_argument("--proxy-synonyms", action="store_true", help="expand queries with a small medical synonym table")
    ap.add_argument("--proxy-toc", action="store_true", help="add a table of contents to the note on stored outputs")
    ap.add_argument("--proxy-digest", action="store_true",
                    help="list rare notes about a drug, condition, or reaction in the note on stored outputs")
    ap.add_argument("--proxy-findable", action="store_true",
                    help="describe search_output, read_output, list_outputs (and list_my_actions) with the words agents "
                         "filter tool lists on (patient, chart, encounters, notes, allergies, medications, labs, "
                         "orders), and name the hidden lines and the EHR tools in the note on cut outputs")
    ap.add_argument("--proxy-patient-labels", action="store_true",
                    help="with --proxy-v2: a search filter (or query word) that is a patient ID searches only that "
                         "patient's stored outputs, and search and read results name each handle's tool and patient")
    ap.add_argument("--ledger", action="store_true",
                    help="add list_my_actions: an automatic log of write actions with evidence links (ehr/ledger.py)")
    ap.add_argument("--ledger-push", action="store_true",
                    help="ledger v2: reads of a patient already acted on, read_inbox, and cancel_action end with that "
                         "patient's earlier actions (implies --ledger)")
    ap.add_argument("--ledger-finish", action="store_true",
                    help="ledger v2: finish lists the current task's actions and its patients with none (implies --ledger)")
    ap.add_argument("--ledger-gap", action="store_true",
                    help="ledger v2 process nudge: a write's result notes cut proxy outputs of that patient that were "
                         "never searched or read back (implies --ledger)")
    return ap


def main() -> None:
    args = build_parser().parse_args()
    serve(args.task, args.state, proxy_budget=args.proxy_budget,
          proxy_options={"v2": args.proxy_v2, "search": args.proxy_search, "synonyms": args.proxy_synonyms,
                         "toc": args.proxy_toc, "digest": args.proxy_digest, "findable": args.proxy_findable,
                         "patient_labels": args.proxy_patient_labels},
          ledger=args.ledger,
          ledger_options={"push": args.ledger_push, "finish": args.ledger_finish, "gap": args.ledger_gap})


if __name__ == "__main__":
    main()
