"""One stdio MCP server in front of a LOCA-bench task's MCP servers, with our output proxy as an option.

LOCA-bench gives each task several stdio MCP servers (canvas, email, excel, filesystem, ...). This
server starts all of them, lists their tools under one server as "<server>_<tool>" (the names LOCA's
own agents see), and forwards each call to the server that owns the tool. With --proxy-budget N,
every result goes through ehr.output_proxy.OutputProxy, exactly as in front of the EHR tools: a result
over N characters is stored under a handle and the agent gets search_output / read_output to read it.

The proxy's store is saved to --state after every call, because agent runners may restart MCP servers.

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
    args = ap.parse_args()

    state = Path(args.state)
    log = open(state.with_suffix(".servers.log"), "a")
    proxy = (OutputProxy(args.proxy_budget, v2=args.proxy_v2, search=args.proxy_search, synonyms=args.proxy_synonyms,
                         patient_labels=args.proxy_patient_labels) if args.proxy_budget > 0 else None)
    if proxy and state.exists():
        prev = json.loads(state.read_text())
        proxy.store.update(prev.get("stored_outputs") or {})
        proxy.meta.update(prev.get("stored_meta") or {})

    children, tools, owner = {}, [], {}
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
            tools.append({**t, "name": full})
    if proxy:
        tools += [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": p, "required": r}}
                  for n, d, p, r in proxy.tool_specs()]

    def call(name: str, arguments: dict) -> tuple[str, bool]:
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
        out = text_of(res)
        if proxy:
            out = proxy.wrap(out, name, arguments)
            state.write_text(json.dumps({"stored_outputs": proxy.store, "stored_meta": proxy.meta}))
        return out, bool(res.get("isError"))

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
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
                out, err = call(p.get("name", ""), p.get("arguments") or {})
                result = {"content": [{"type": "text", "text": out}], "isError": err}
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
