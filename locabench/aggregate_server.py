"""One stdio MCP server in front of a LOCA-bench task's MCP servers, with our output proxy as an option.

LOCA-bench gives each task several stdio MCP servers (canvas, email, excel, filesystem, ...). This
server starts all of them, lists their tools under one server as "<server>_<tool>" (the names LOCA's
own agents see), and forwards each call to the server that owns the tool. With --proxy-budget N,
every result goes through ehr.output_proxy.OutputProxy, exactly as in front of the EHR tools: a result
over N characters is stored under a handle and the agent gets search_output / read_output to read it.

--findable-loca and --action-log / --action-push / --action-finish add the LOCA versions of the EHR server's findable and
ledger2 parts (locabench/extras.py). --paged-read marks long results so
that scripts cannot mistake them for the data, and lets scripts read all of them (locabench/paged_read.py).

The proxy's store (and the action log) is saved to --state after every call, because agent runners may restart MCP servers.

Usage (from an MCP config):
    python locabench/aggregate_server.py --children children.json --state state.json [--proxy-budget 8000]
children.json is {"mcpServers": {name: {"command", "args", "env", "cwd"}}} as LOCA's setup_mcp_servers writes.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ehr.output_proxy import OutputProxy  # noqa: E402
from locabench.extras import FINISH_TOOLS, RESULT_BUDGET, ActionLog, LocaProxy, note_for, vocabulary  # noqa: E402
from locabench.paged_read import MIN_BUDGET, PagedRead  # noqa: E402

PROTOCOL_DEFAULT = "2025-06-18"


class Child:
    def __init__(self, name: str, cfg: dict, log):
        env = {**os.environ, **(cfg.get("env") or {})}
        self.name = name
        self.p = subprocess.Popen([cfg["command"], *cfg.get("args", [])], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=log, env=env, cwd=cfg.get("cwd") or None,
                                  text=True, bufsize=1)
        self.next_id = 0
        self.lock = threading.Lock()

    def request(self, method: str, params: dict | None = None) -> dict:
        with self.lock:
            self.next_id += 1
            mid = self.next_id
            self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}) + "\n")
            self.p.stdin.flush()
            while True:
                line = self.p.stdout.readline()
                if not line:
                    raise RuntimeError(f"MCP server {self.name} exited")
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue  # a server printing logs to stdout
                if isinstance(msg, dict) and msg.get("id") == mid:
                    if "error" in msg:
                        raise RuntimeError(f"{self.name}: {msg['error'].get('message', msg['error'])}")
                    return msg.get("result") or {}

    def notify(self, method: str) -> None:
        with self.lock:
            self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
            self.p.stdin.flush()

    def start(self) -> list[dict]:
        self.request("initialize", {"protocolVersion": PROTOCOL_DEFAULT, "capabilities": {},
                                    "clientInfo": {"name": "loca-aggregate", "version": "1.0"}})
        self.notify("notifications/initialized")
        tools, cursor = [], None
        while True:
            res = self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                return tools


def text_of(result: dict) -> str:
    parts = []
    for c in result.get("content", []):
        if c.get("type") == "text":
            parts.append(c.get("text", ""))
        else:
            parts.append(json.dumps(c))
    if not parts and "structuredContent" in result:
        parts.append(json.dumps(result["structuredContent"]))
    return "\n".join(parts)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--children", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--proxy-budget", type=int, default=0)
    ap.add_argument("--proxy-v2", action="store_true", help="store every result and add list_outputs")
    ap.add_argument("--proxy-search", default="literal", help="search method, as in ehr.mcp_server (e.g. concept)")
    ap.add_argument("--proxy-synonyms", action="store_true")
    ap.add_argument("--proxy-patient-labels", action="store_true")
    ap.add_argument("--findable-loca", action="store_true", help="proxy and log tool text that keyword tool lookups find")
    ap.add_argument("--action-log", action="store_true", help="add list_my_actions, an automatic log of changing calls")
    ap.add_argument("--action-push", action="store_true",
                    help="reads of something already acted on end with the earlier actions (implies --action-log)")
    ap.add_argument("--action-finish", action="store_true", help="the first claim_done shows the log (implies --action-log)")
    ap.add_argument("--paged-read", action="store_true", help="long results are marked as partial, and read_output pages through all of them")
    args = ap.parse_args()
    if args.paged_read and args.proxy_budget < MIN_BUDGET:
        ap.error(f"--paged-read needs --proxy-budget of at least {MIN_BUDGET}")

    state = Path(args.state)
    log = open(state.with_suffix(".servers.log"), "a")
    make = LocaProxy if args.findable_loca else OutputProxy
    if args.paged_read:
        make = type("PagedReadProxy", (PagedRead, make), {})
    proxy = (make(args.proxy_budget, v2=args.proxy_v2, search=args.proxy_search, synonyms=args.proxy_synonyms,
                  patient_labels=args.proxy_patient_labels) if args.proxy_budget > 0 else None)
    logging = args.action_log or args.action_push or args.action_finish
    prev = json.loads(state.read_text()) if (proxy or logging) and state.exists() else {}
    if logging and not isinstance(prev, dict):
        prev = {}
    if proxy:
        proxy.store.update(prev.get("stored_outputs") or {})
        proxy.meta.update(prev.get("stored_meta") or {})
    book = ActionLog(prev.get("action_log"), args.action_push, args.action_finish) if logging else None

    children, tools, owner, specs = {}, [], {}, {}
    for name, cfg in json.loads(Path(args.children).read_text())["mcpServers"].items():
        ch = Child(name, cfg, log)
        try:
            child_tools = ch.start()
        except Exception as e:  # noqa: BLE001  one broken server shouldn't stop the task from starting
            print(f"aggregate: skipping MCP server {name}: {e!r}", file=log, flush=True)
            ch.p.kill()
            continue
        children[name] = ch
        for t in child_tools:
            full = f"{name}_{t['name']}"
            owner[full] = (ch, t["name"])
            specs[full] = (name, t, cfg.get("cwd") if os.path.isabs(cfg.get("cwd") or "") else None)
            tools.append({**t, "name": full})
    vocab = vocabulary([(n, t) for n, t, _ in specs.values()]) if args.findable_loca else ""
    if proxy:
        if vocab:
            proxy.vocab = vocab
        tools += [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": p, "required": r}}
                  for n, d, p, r in proxy.tool_specs()]
    if book:
        while book.name in owner:  # a task tool has this name: keep it, and rename the proxy's
            book.name = "loca_" + book.name
        tools.append(book.spec(vocab))

    def save() -> None:
        data = {"stored_outputs": proxy.store, "stored_meta": proxy.meta} if proxy else {}
        if book:
            tmp = state.with_suffix(".tmp")
            tmp.write_text(json.dumps({**data, "action_log": book.to_state()}))
            tmp.replace(state)
        elif proxy:
            state.write_text(json.dumps(data))

    def proxy_note() -> str:
        return getattr(proxy, "note", "")  # only --paged-read has one

    def call(name: str, arguments: dict) -> tuple[str, bool, str]:
        """The result, whether it is an error, and a note from the log (sent as a second text item)."""
        if not book:
            return (*forward(name, arguments), "")
        book.calls += 1
        note = ""
        if name == book.name:
            out = book.list_actions(arguments if isinstance(arguments, dict) else {})
            err = out.startswith("Error")
        else:
            res: dict = {}
            try:
                out, err = forward(name, arguments, res)
            except Exception as e:  # noqa: BLE001  one dead child, or odd arguments, must not stop the other servers
                out, err = f"Error: {e!r}", True
            if res and isinstance(arguments, dict):
                try:
                    server, spec, cwd = specs[name]
                    note = note_for(out, book.observe(name, server, spec, arguments, res, text_of(res), cwd),
                                    proxy.budget - len(proxy_note()) if proxy else RESULT_BUDGET)
                    if note and spec["name"] in FINISH_TOOLS:
                        book.finish_shown = True
                except Exception as e:  # noqa: BLE001  the log never breaks a call that worked
                    print(f"aggregate: action log: {e!r}", file=log, flush=True)
        save()
        return out, err, note

    def forward(name: str, arguments: dict, got: dict | None = None) -> tuple[str, bool]:
        if proxy and name in {"search_output", "read_output", "list_outputs"}:
            out = proxy.call(name, arguments)
            return out, out.startswith("Error")
        if name not in owner:
            return f"Error: unknown tool {name}", True
        ch, tool = owner[name]
        try:
            res = ch.request("tools/call", {"name": tool, "arguments": arguments})
        except RuntimeError as e:
            return f"Error: {e}", True
        if got is not None:
            got.update(res)
        out = text_of(res)
        if proxy:
            out = proxy.wrap(out, name, arguments)
        if not book:
            save()
        return out, bool(res.get("isError"))

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        except RecursionError:
            if not args.paged_read:
                raise
            msg = []  # no ID can be read, so there is no one to answer
        for m in (msg if isinstance(msg, list) else [msg]):
            mid, method = m.get("id"), m.get("method")
            if mid is None:
                continue
            if method == "initialize":
                proto = (m.get("params") or {}).get("protocolVersion") or PROTOCOL_DEFAULT
                result = {"protocolVersion": proto, "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": {"name": "loca", "version": "1.0"}}
            elif method == "tools/list":
                result = {"tools": tools}
            elif method == "tools/call":
                p = m.get("params") or {}
                if args.paged_read:
                    proxy.note = ""
                try:
                    out, err, note = call(p.get("name", ""), p.get("arguments") or {})
                except Exception as e:  # noqa: BLE001  odd arguments or a very deep result must not stop the server
                    if not args.paged_read:
                        raise
                    proxy.note = ""
                    out, err, note = f"Error: {type(e).__name__}: {str(e)[:500]}", True, ""
                result = {"content": [{"type": "text", "text": t} for t in (out, *filter(None, (proxy_note(), note)))],
                          "isError": err}
            elif method == "ping":
                result = {}
            else:
                sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid,
                                             "error": {"code": -32601, "message": f"method not found: {method}"}}) + "\n")
                sys.stdout.flush()
                continue
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}) + "\n")
            sys.stdout.flush()
    for ch in children.values():
        ch.p.terminate()


if __name__ == "__main__":
    main()
