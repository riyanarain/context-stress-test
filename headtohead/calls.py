"""Per-task tool use in marathon runs, and where Codex looked tools up again.

For each marathon in one or more head-to-head result folders, prints one row per
subtask (tasks end at each finish call) with the calls that matter for the
proxy and the ledger: get_encounters, search_output, read_output,
list_my_actions, writes, and whether the subtask was correct.

If the run folder from `ours` is still on disk, it also reads the Codex rollout
and lists, in order, each compaction, each lookup of the tool list (production
Codex treats MCP tools as deferred, so it filters ALL_TOOLS to find them, and
must do so again after a compaction), whether that lookup returned
search_output and list_my_actions, and each script that called search_output or
list_my_actions. Read-only; it never copies run folders.

With --lookups, it instead takes `ours` run folders, extracts every ALL_TOOLS
lookup production Codex made (the JavaScript filter it ran), rebuilds the tool
list as Codex saw it (name mcp__ehr__TOOL; description plus the "exec tool
declaration" Codex appends) from the run's own server flags and task file, and
applies each filter with and without --proxy-findable. It reports how many
lookups returned search_output before and after, and checks the "before"
prediction against what the lookup actually returned in the rollout.

Usage:
    python -m headtohead.calls runs/ledger_l4_long16 runs/search_l4_long16
    python -m headtohead.calls runs/ledger_l4_long16 --no-rollout
    python -m headtohead.calls --lookups ~/ours-work/runs/*codex-shipped*
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from headtohead.breakdown import job_paths, latest_results

WRITES = ("hold_medication", "order_medication", "schedule_appointment", "send_message")


def task_rows(call_log: list[dict], task: dict) -> list[dict]:
    fams = [s["family"] for s in task.get("subtasks", [])]
    rows, c, start = [], Counter(), 1
    for i, call in enumerate(call_log, start=1):
        c[call["tool"]] += 1
        if call["tool"] == "finish" or i == len(call_log):
            k = len(rows) + 1
            rows.append({"task": k, "family": fams[k - 1] if k <= len(fams) else "?", "calls": f"{start}-{i}",
                         "enc": c["get_encounters"], "search": c["search_output"], "read": c["read_output"],
                         "lma": c["list_my_actions"], "writes": sum(c[w] for w in WRITES),
                         "cancel": c["cancel_action"]})
            c, start = Counter(), i + 1
    return rows


def rollout_events(run_dir: Path) -> list[str]:
    """Compactions, tool-list lookups and proxy/ledger calls from a Codex rollout, labeled by task."""
    paths = sorted(run_dir.glob("harness/codex_home/sessions/**/rollout*.jsonl"))
    if not paths:
        return []
    out, task, lookups = [], 0, {}
    for line_no, line in enumerate(paths[0].read_text(errors="ignore").splitlines()):
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            continue
        p = o.get("payload") or {}
        if o.get("type") == "compacted":
            out.append(f"task {task}: compaction (rollout line {line_no})")
            continue
        if o.get("type") != "response_item":
            continue
        if p.get("type") == "message" and p.get("role") == "user":
            text = " ".join(c.get("text", "") for c in p.get("content", []) if isinstance(c, dict))
            if re.search(r"Task \d+ of \d+\. Patients", text) or (task == 0 and "Task:" in text):
                task += 1
        elif p.get("type") == "custom_tool_call":
            src = p.get("input", "")
            if "ALL_TOOLS" in src:
                lookups[p.get("call_id")] = (task, src, line_no)
            used = [t for t in ("search_output", "read_output", "list_my_actions") if f"__{t}(" in src]
            if used:
                out.append(f"task {task}: script calls {', '.join(used)} (rollout line {line_no})")
        elif p.get("type") == "custom_tool_call_output" and p.get("call_id") in lookups:
            t, src, ln = lookups.pop(p["call_id"])
            names = set(re.findall(r"mcp__ehr__(\w+)", json.dumps(p.get("output"))))
            m = re.search(r"filter\((.*)\)", src)
            flt = " ".join((m.group(1) if m else src).split())[:80]
            out.append(f"task {t}: tool lookup filter({flt}) -> {len(names)} ehr tools, "
                       f"search_output {'yes' if 'search_output' in names else 'NO'}, "
                       f"list_my_actions {'yes' if 'list_my_actions' in names else 'no'} (rollout line {ln})")
    return out


# ---------------------------------------------------------------- tool lookups (--lookups)

def _ts_type(prop: dict) -> str:
    if "enum" in prop:
        return " | ".join(json.dumps(v) for v in prop["enum"])
    return {"integer": "number", "number": "number", "boolean": "boolean", "array": "unknown[]"}.get(
        prop.get("type"), "string")


def codex_tools(tools: list[dict], server: str = "ehr") -> list[dict]:
    """ALL_TOOLS entries as production Codex (0.159, code mode) builds them for MCP tools: the name gets an
    mcp__SERVER__ prefix, and the description gets an "exec tool declaration" with the arguments appended."""
    out = []
    for t in tools:
        name = f"mcp__{server}__{t['name']}"
        props = t["inputSchema"].get("properties") or {}
        req = set(t["inputSchema"].get("required") or [])
        if not props:
            args = "{ [key: string]: unknown; }"
        elif not any(p.get("description") for p in props.values()):
            args = "{ " + " ".join(f"{k}{'' if k in req else '?'}: {_ts_type(p)};" for k, p in sorted(props.items())) + " }"
        else:
            lines = []
            for k, p in sorted(props.items()):
                if p.get("description"):
                    lines.append(f"  // {p['description']}")
                lines.append(f"  {k}{'' if k in req else '?'}: {_ts_type(p)};")
            args = "{\n" + "\n".join(lines) + "\n}"
        decl = f"declare const tools: {{ {name}(args: {args}): Promise<CallToolResult>; }};"
        out.append({"name": name, "description": f"{t['description']}\n\nexec tool declaration:\n```ts\n{decl}\n```"})
    return out


_REGEX_BEFORE = set("(,=:!&|?{};[>") | {""}  # a "/" after one of these starts a regex literal


def _tokens(body: str) -> tuple[str, list[str], list[tuple[str, str]]] | None:
    """Replace string and regex literals in a JS expression with placeholders _s[i] and _r[i]."""
    out, strings, regexes, i, prev = [], [], [], 0, ""
    while i < len(body):
        c = body[i]
        if c in "\"'":
            j, buf = i + 1, []
            while j < len(body) and body[j] != c:
                if body[j] == "\\" and j + 1 < len(body):
                    buf.append(body[j + 1])
                    j += 2
                    continue
                buf.append(body[j])
                j += 1
            strings.append("".join(buf))
            out.append(f"_s[{len(strings) - 1}]")
            i, prev = j + 1, "s"
        elif c == "`":
            return None  # template literals: not supported
        elif c == "/" and prev in _REGEX_BEFORE:
            j, in_class = i + 1, False
            while j < len(body):
                if body[j] == "\\":
                    j += 2
                    continue
                if body[j] == "[":
                    in_class = True
                elif body[j] == "]":
                    in_class = False
                elif body[j] == "/" and not in_class:
                    break
                j += 1
            m = re.match(r"[a-z]*", body[j + 1:])
            regexes.append((body[i + 1:j], m.group(0)))
            out.append(f"_r[{len(regexes) - 1}]")
            i, prev = j + 1 + len(m.group(0)), "r"
        else:
            out.append(c)
            if not c.isspace():
                prev = c if not (c.isalnum() or c == "_") else "a"
                if prev == "a" and re.search(r"(?<![\w$.])return$", "".join(out[-7:])):
                    prev = ""  # a regex can follow return
            i += 1
    return "".join(out), strings, regexes


def _arrow_body(src: str) -> tuple[str, str] | None:
    """Parameter and body of the arrow function in the first ALL_TOOLS.filter(...)."""
    k = src.find("ALL_TOOLS.filter(")
    if k < 0:
        return None
    start = k + len("ALL_TOOLS.filter(")
    tok = _tokens(src[start:])
    if tok is None:
        return None
    text, strings, regexes = tok
    depth = 0
    for j, c in enumerate(text):
        if c == "(":
            depth += 1
        elif c == ")":
            if depth == 0:
                inner = text[:j]
                break
            depth -= 1
    else:
        return None
    m = re.match(r"\s*\(?\s*(\w+)\s*\)?\s*=>\s*(.*)$", inner, re.S)
    if not m:
        return None
    body = m.group(2).strip()
    if body.startswith("{"):
        r = re.fullmatch(r"\{\s*return\s+(.*?);?\s*\}", body, re.S)
        if not r:
            return None
        body = r.group(1)
    for i, s in enumerate(strings):  # put literals back as Python reprs, regexes as indexed placeholders
        body = body.replace(f"_s[{i}]", f"_S{i}_")
    return m.group(1), json.dumps([body, strings, regexes])


def compile_filter(src: str):
    """A Python predicate over {"name", "description"} for the ALL_TOOLS.filter in a Codex script, or None if the
    script has no filter (it then returns every tool) or uses JavaScript this translator does not handle.
    Handles regex .test, includes, startsWith, endsWith, toLowerCase, string concatenation, &&, || and !."""
    ab = _arrow_body(src)
    if ab is None:
        return None
    param, packed = ab
    body, strings, regexes = json.loads(packed)
    py = re.sub(r"_r\[(\d+)\]\s*\.test\(", r"_t(\1, ", body)
    py = re.sub(rf"\b{param}\.name\b", "_n", py)
    py = re.sub(rf"\b{param}\.description\b", "_d", py)
    for js, p in ((".includes(", ".__contains__("), (".startsWith(", ".startswith("), (".endsWith(", ".endswith("),
                  (".toLowerCase()", ".lower()"), (".toUpperCase()", ".upper()"), ("===", "=="), ("!==", "!="),
                  ("&&", " and "), ("||", " or ")):
        py = py.replace(js, p)
    py = re.sub(r"!(?!=)", " not ", py)
    for i, s in enumerate(strings):
        py = py.replace(f"_S{i}_", repr(s))
    left = set(re.findall(r"[A-Za-z_]\w*", re.sub(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"", "", py)))
    if left - {"_t", "_n", "_d", "and", "or", "not", "__contains__", "startswith", "endswith", "lower", "upper"}:
        return None
    rx = []
    for pat, flags in regexes:
        f = (re.I if "i" in flags else 0) | (re.S if "s" in flags else 0) | (re.M if "m" in flags else 0)
        rx.append(re.compile(re.sub(r"\(\?<(\w+)>", r"(?P<\1>", pat), f))
    try:
        code = compile(py.strip(), "<filter>", "eval")
    except SyntaxError:
        return None
    t = lambda i, s: bool(rx[i].search(s))  # noqa: E731
    return lambda tool: bool(eval(code, {"__builtins__": {}}, {"_t": t, "_n": tool["name"], "_d": tool["description"]}))


def rollout_lookups(run_dir: Path) -> list[dict]:
    """Every ALL_TOOLS lookup in a run's rollouts: script, line, and the ehr tools it actually returned."""
    found = []
    for path in sorted(run_dir.glob("harness/codex_home/sessions/**/rollout*.jsonl")):
        pending = {}
        for line_no, line in enumerate(path.read_text(errors="ignore").splitlines()):
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            p = o.get("payload") or {}
            if o.get("type") != "response_item":
                continue
            if p.get("type") == "custom_tool_call" and "ALL_TOOLS" in p.get("input", ""):
                pending[p.get("call_id")] = (p["input"], line_no)
            elif p.get("type") == "custom_tool_call_output" and p.get("call_id") in pending:
                src, ln = pending.pop(p["call_id"])
                names = set(re.findall(r"mcp__ehr__(\w+)", json.dumps(p.get("output"))))
                found.append({"run": run_dir.name, "line": ln, "src": src, "returned": names})
    return found


def run_server(run_dir: Path) -> tuple[Path, list[str]] | None:
    """Task file and ehr.mcp_server flags of an `ours` run, from its Codex config."""
    cfg = run_dir / "harness" / "codex_home" / "config.toml"
    if not cfg.exists():
        return None
    import tomllib

    args = (tomllib.loads(cfg.read_text()).get("mcp_servers", {}).get("ehr") or {}).get("args") or []
    if "ehr.mcp_server" not in args:
        return None
    flags = args[args.index("ehr.mcp_server") + 1:]
    return Path(flags[flags.index("--task") + 1]), flags


def tools_for(task: dict, flags: list[str]) -> list[dict]:
    """The ehr tool list (MCP form) the server would give with these flags."""
    from ehr.mcp_server import build_parser, tool_list
    from ehr.output_proxy import OutputProxy

    ns = build_parser().parse_args(flags)
    proxy = OutputProxy(ns.proxy_budget, v2=ns.proxy_v2, search=ns.proxy_search, synonyms=ns.proxy_synonyms,
                        toc=ns.proxy_toc, digest=ns.proxy_digest, findable=ns.proxy_findable,
                        patient_labels=ns.proxy_patient_labels) if ns.proxy_budget > 0 else None
    ledger = ns.ledger or ns.ledger_push or ns.ledger_finish or ns.ledger_gap
    return tool_list(task, proxy, ledger, ns.proxy_findable)


def lookup_returns(src: str, tools: list[dict]) -> set[str] | None:
    """Short names of the ehr tools a lookup script would return from this tool list (None: not translatable)."""
    ct = codex_tools(tools)
    if "ALL_TOOLS.filter(" not in src:
        return {t["name"].split("__", 2)[2] for t in ct}  # no filter: the whole list
    pred = compile_filter(src)
    if pred is None:
        return None
    return {t["name"].split("__", 2)[2] for t in ct if pred(t)}


def findability(run_dirs: list[Path], task_override: Path | None = None) -> str:
    rows, skipped = [], []
    for rd in run_dirs:
        srv = run_server(rd)
        if not srv:
            skipped.append(f"{rd.name}: no ehr server in config.toml")
            continue
        task_path, flags = srv
        task_path = task_override or task_path
        if not task_path.exists():
            skipped.append(f"{rd.name}: task file {task_path} not found")
            continue
        task = json.loads(task_path.read_text())
        before_tools = tools_for(task, flags)
        after_tools = tools_for(task, flags + ([] if "--proxy-findable" in flags else ["--proxy-findable"]))
        for lk in rollout_lookups(rd):
            b, a = lookup_returns(lk["src"], before_tools), lookup_returns(lk["src"], after_tools)
            rows.append({**lk, "before": b, "after": a})
    n = len(rows)
    ok = [r for r in rows if r["before"] is not None and r["after"] is not None]
    actual = sum("search_output" in r["returned"] for r in rows)
    pb = sum("search_output" in r["before"] for r in ok)
    pa = sum("search_output" in r["after"] for r in ok)
    agree = sum(r["before"] == r["returned"] for r in ok)
    L = [f"# Tool lookups in {len(run_dirs)} run folders: {n} lookups, {len(ok)} translated", "",
         f"- returned search_output in the rollout: {actual} of {n}",
         f"- predicted, current descriptions: {pb} of {len(ok)} (prediction equals the actual returned set in "
         f"{agree} of {len(ok)})",
         f"- predicted, with --proxy-findable: {pa} of {len(ok)}", "",
         "Lookups that did not return search_output with the current descriptions:", "",
         "| run | rollout line | filter | before | after (findable) |", "|---|---|---|---|---|"]
    for r in rows:
        if r["before"] is None or "search_output" not in r["before"]:
            flt = " ".join(r["src"].split()).replace("|", "\\|")[:140]
            fmt = lambda x: "?" if x is None else ("yes" if "search_output" in x else "no") + f" ({len(x)} tools)"  # noqa: E731
            L.append(f"| {r['run'][:50]} | {r['line']} | `{flt}` | {fmt(r['before'])} | {fmt(r['after'])} |")
    if skipped:
        L += ["", "Skipped:"] + [f"- {s}" for s in skipped]
    return "\n".join(L)


def report(folders: list[Path], rollouts: bool = True) -> str:
    L = []
    for folder in folders:
        for r in sorted(latest_results(folder), key=lambda r: (r["harness"], r["task_id"])):
            if not r.get("is_marathon"):
                continue
            task_path, state_path = job_paths(folder, r["job"])
            if not state_path or not state_path.exists() or not task_path or not task_path.exists():
                continue
            state = json.loads(state_path.read_text())
            task = json.loads(task_path.read_text())
            exact = {s["index"]: s["exact"] for s in r.get("subtasks") or []}
            L += [f"\n## {folder.name} {r['task_id']} {r['harness']}: "
                  f"{sum(1 for v in exact.values() if v >= 1)} of {len(exact)} subtasks, {len(state['call_log'])} calls\n",
                  "| task | family | calls | get_encounters | search_output | read_output | list_my_actions | writes | cancels | correct |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
            for row in task_rows(state["call_log"], task):
                ok = exact.get(row["task"])
                L.append(f"| {row['task']} | {row['family']} | {row['calls']} | {row['enc']} | {row['search']} | "
                         f"{row['read']} | {row['lma']} | {row['writes']} | {row['cancel']} | "
                         f"{'yes' if ok and ok >= 1 else 'no' if ok is not None else ''} |")
            if rollouts and r.get("run_dir") and Path(r["run_dir"]).exists():
                ev = rollout_events(Path(r["run_dir"]))
                if ev:
                    L += ["", "Rollout events:", ""] + [f"- {e}" for e in ev]
    return "\n".join(L) if L else "No marathon runs found."


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--no-rollout", action="store_true", help="skip the Codex rollouts")
    ap.add_argument("--lookups", action="store_true",
                    help="folders are `ours` run folders: apply each Codex tool lookup with and without --proxy-findable")
    ap.add_argument("--task", default=None, help="with --lookups: task file to use if the run's has moved")
    args = ap.parse_args()
    if args.lookups:
        dirs = [Path(f).expanduser() for f in args.folders if Path(f).expanduser().is_dir()]
        print(findability(dirs, Path(args.task).expanduser() if args.task else None))
        return
    print(report([Path(f).expanduser() for f in args.folders if Path(f).expanduser().exists()], not args.no_rollout))


if __name__ == "__main__":
    main()
