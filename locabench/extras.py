"""LOCA versions of the EHR server's findable and ledger2 parts, for locabench/aggregate_server.py (both off by default).

LocaProxy (--findable-loca): the output proxy with general tool text. Descriptions name the words found in the task's
own server and tool names, and the note on a cut output names the hidden lines and the tools that read them. What is
stored and how search works are unchanged; only the preview can be a little shorter, so the longer note still fits.

ActionLog (--action-log, --action-push, --action-finish): an automatic log of calls to tools that can change things, which
returned no error, with a tool to list it, short notes (a second text item, so the result itself is untouched) on later
reads that use the same ID or path, and one summary at the first claim_done.

The rules are general guesses from names and arguments, not from any task's data. The one LOCA name is claim_done; the
word lists were checked against LOCA's public tool names, argument names and error wording.
- What is a write (kind): the MCP annotation readOnlyHint if given, else a verb in the tool's name (first word, else last
  word, else the first in between). Extract, export and download count only with an output path. A tool with no known verb
  counts only if its query or sql argument starts with a changing SQL word. A dry run is never a write. Anything else is
  unknown: not logged, no notes. Changes made inside code or a terminal are not seen.
- What failed (failed): isError, or any part of the result that reads like an error. When in doubt it is not logged.
- What is the same thing (items, same): arguments that hold an ID, a name or a path. A read matches a write on the same
  server if all its IDs were in the write, or if both used the same path (full paths match across servers).
The log says which calls happened. It does not know what a later call undid, so nothing is marked cancelled.
"""

from __future__ import annotations

import itertools
import json
import os
import re
from collections import Counter

from ehr.output_proxy import ALERT_SEP, OutputProxy

READ_VERBS = set("get list read search find fetch show view describe check count lookup open validate verify preview "
                 "browse inspect summarize".split())
WRITE_VERBS = set("create add update delete remove write edit send reply forward move rename copy insert append set put "
                  "post upload save submit publish unpublish mark enroll unenroll assign unassign share unshare import "
                  "load replace merge unmerge apply format upsert patch modify change enable disable start stop restart "
                  "cancel archive restore complete approve reject invite revoke grant close reopen clear".split())
OUTPUT_VERBS = {"extract", "export", "download"}  # writes only when told where to save
SOURCE_VERBS = {"copy", "upload", "merge", "import", "load"}  # what they read from does not change
SOURCES = {"source", "src", "from", "input", "local", "original"}
TARGETS = {"output", "destination", "dest", "dst", "target", "save", "out"}
NOT_NOUNS = READ_VERBS | WRITE_VERBS | OUTPUT_VERBS | set(
    "a an and as at batch bulk by do execute for from generate in into many multiple of on or query run the to with wait "
    "login logout".split())
NAMING = {"id", "uuid", "guid", "name", "key", "slug", "code"}  # last word of an argument that names one thing
PATHS = {"path", "file", "filename", "filepath", "directory", "source", "destination"}  # ... that holds a path
SHEETS = {"sheet", "tab", "worksheet"}
FINISH_TOOLS = {"claim_done"}  # LOCA's own end-of-task tool
LIST_TOOL = "list_my_actions"
RESULT_BUDGET = 8000  # without the proxy
MAX_PAGE, PUSH_ACTIONS, PUSH_CHARS, FINISH_CHARS = 7600, 4, 1200, 2000  # as in ehr/ledger.py
VALUE_CHARS, ENTRY_CHARS, MAX_ITEMS, MAX_VALUE, MAX_DEPTH = 80, 240, 50, 500, 3
CALLS = "calls to tools that can change things, which returned no error"
MAY_MISS = ("The log may be incomplete: it can miss changes made through code, the terminal, database queries, exports or "
            "downloads, tools it does not recognize, and calls whose results look like errors.")

_ERROR_START = re.compile(r"[\W_]*(error|failed|failure|fatal|exception|traceback|invalid|unable|cannot|could not|missing|"
                          r"access denied|permission denied|not found|unknown|no such|time(d )?out|\w*(Error|Exception)\b:?$|"
                          r"[45]\d\d (bad|unauth|forbid|not|method|request|conflict|gone|payment|unproc|too many|internal|"
                          r"service|gateway)\w*)", re.I)
_ERROR_PHRASE = re.compile(r"\b(not found|failed to|does not exist|doesn't exist|already exists|could not|cannot|unable to|"
                           r"permission denied|access denied|not allowed|no such|timed out|deadline exceeded|"
                           r"(execution|creation|request) failed|timeout (error|exceeded|expired)|"
                           r"(http(/[\d.]+)?|status code)[ :=]*(error )?[45]\d\d)\b|\berror:", re.I)
_DIFF = re.compile(r"```diff|diff |index:|--- |\+\+\+ |@@ ", re.I)
_CELLS = re.compile(r"('[^']*'!|\w+!)?\$?[A-Z]{1,3}\$?\d*(:\$?[A-Z]{1,3}\$?\d*)?")
_SQL_WRITES = {"insert", "update", "delete", "merge", "create", "alter", "drop", "truncate"}


def words(name: str) -> list[str]:
    """create_orderItems -> [create, order, items]"""
    return [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)]


def singular(w: str) -> str:
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("sses", "xes", "ches", "shes", "zzes")):
        return w[:-3] if w.endswith("zzes") else w[:-2]
    return w[:-1] if w.endswith("s") and not w.endswith(("ss", "us", "is")) and len(w) > 2 else w


def tool_words(server: str, tool: str) -> list[str]:
    """The words of a tool's name, without the server's own name in front."""
    ws, sw = words(tool), words(server)
    while sw and len(ws) > len(sw) and ws[:len(sw)] == sw:
        ws = ws[len(sw):]
    return ws


def verb(server: str, tool: str) -> str:
    ws = tool_words(server, tool)
    return next((w for w in ws[:1] + ws[-1:] + ws[1:-1] if w in READ_VERBS | WRITE_VERBS | OUTPUT_VERBS), "")


def _true(v) -> bool:
    return v is True or isinstance(v, str) and v.strip().lower() in {"true", "1", "yes"}


def _is_target(key: str) -> bool:
    ws = words(key)
    return bool(TARGETS & set(ws)) and (len(ws) == 1 or ws[-1] in PATHS | {"dir", "folder", "uri"})


def _sql_word(q: str) -> str:
    """The first word of a query, after spaces and comments."""
    while True:
        q = q.lstrip()
        end = "*/" if q.startswith("/*") else "\n" if q.startswith(("--", "#")) else None
        if end is None:
            return (re.match(r"[A-Za-z]*", q) or [""])[0].lower()
        q = q[2:].partition(end)[2] if end == "*/" else q.partition(end)[2]


def kind(server: str, spec: dict, args: dict | None = None) -> str:
    """read, write, finish or unknown, for one call."""
    args = args or {}
    if spec["name"] in FINISH_TOOLS:
        return "finish"
    v, hint = verb(server, spec["name"]), (spec.get("annotations") or {}).get("readOnlyHint")
    if isinstance(hint, bool):
        k = "read" if hint else "write"
    elif v in OUTPUT_VERBS:
        saves = any(_is_target(str(a)) and isinstance(x, str) and x.strip()
                    or words(str(a))[:1] == [v] and words(str(a))[-1:] == ["path"] and x for a, x in args.items())
        k = "write" if saves else "read" if v == "extract" else "unknown"
    elif v:
        k = "read" if v in READ_VERBS else "write"
    else:
        sql = [x for a, x in args.items() if str(a).lower() in {"query", "sql"} and isinstance(x, str)]
        k = "write" if any(_sql_word(q) in _SQL_WRITES for q in sql) else "unknown"
    dry = any("".join(words(str(a))) == "dryrun" and _true(x) for a, x in args.items())
    return "unknown" if k == "write" and dry else k


def nouns(server: str, tool: str) -> list[str]:
    return [singular(w) for w in tool_words(server, tool) if w not in NOT_NOUNS and len(w) > 2]


def _parsed(text: str):
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def _text_bad(text: str) -> bool:
    """Error wording at the start of some text (its first line). A diff shows file contents, so it is never judged."""
    first = (text.lstrip().split("\n", 1)[0])[:200]
    return not _DIFF.match(first) and bool(_ERROR_START.match(first) or _ERROR_PHRASE.search(first)
                                           or re.search(r"""["'](success|ok)["']\s*:\s*false""", first, re.I))


def _bad(data, top: bool = True, depth: int = 4) -> bool:
    if isinstance(data, list):
        return depth > 0 and any(_bad(x, top, depth - 1) for x in data)
    if isinstance(data, str):
        return top and _text_bad(data)
    if not isinstance(data, dict):
        return False
    if any(data.get(k) for k in ("error", "errors", "isError")) or data.get("success") is False or data.get("ok") is False:
        return True
    if top:
        if any(isinstance(data.get(k), str) and _text_bad(data[k]) for k in ("message", "error", "result", "detail")):
            return True
        record = any(words(str(k))[-1:] == ["id"] for k in data)  # a record's own status is data, not the call's outcome
        codes = [data.get(k) for k in ("code", "status", "statusCode", "status_code")]
        if not record and (str(data.get("status")).lower() in {"error", "failed", "failure"}
                           or any(isinstance(c, int) and c >= 400 for c in codes)):
            return True
    return depth > 0 and any(_bad(x, False, depth - 1) for x in data.values() if isinstance(x, (dict, list)))


def failed(result: dict) -> bool:
    """Whether an MCP tools/call result reads like an error; each part of it is judged on its own."""
    parts = [c.get("text", "") for c in result.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]
    parsed = [(t, _parsed(t)) for t in parts]
    return bool(result.get("isError")) or _bad(result.get("structuredContent")) or any(
        _bad(d) if d is not None else _text_bad(t) for t, d in parsed)


def _named(server: str, tool: str, args: dict, cwd: str | None):
    """Every [server, argument, value] that names something, top level first."""
    last = (nouns(server, tool) or ["item"])[-1]

    def one(ws, x, depth):
        x = str(x).strip() if isinstance(x, (str, int)) and not isinstance(x, bool) and len(str(x)[:MAX_VALUE + 1]) <= MAX_VALUE else ""
        if not ws or not x:
            return None
        if depth > 1 and ws[-1] not in {"id", "uuid", "guid"}:
            return None  # below the top level only IDs count
        if ws[-1] in SHEETS or ws[-1] == "name" and ws[-2:-1] and ws[-2] in SHEETS:
            return [server, "sheet", x]
        if ws[-1] in PATHS:
            if _CELLS.fullmatch(x) or (ws[-1] in {"source", "destination"} and "/" not in x and "." not in x):
                return None
            if "://" not in x:
                x = os.path.normpath(os.path.join(cwd, x) if cwd else x)
            return ["" if "://" in x or os.path.isabs(x) else server, "path", x]
        return [server, "_".join(ws), x] if ws[-1] in NAMING else None

    def walk(d, noun, depth):
        deeper = []
        for k, v in d.items():
            ws = [singular(w) for w in words(str(k))]
            key = [noun, *ws] if len(ws) == 1 and ws[0] in NAMING else ws
            if isinstance(v, dict):
                deeper.append((ws, v))
                continue
            for x in (v if isinstance(v, list) else [v]):
                if isinstance(x, dict):
                    deeper.append((ws, x))
                elif got := one(key, x, depth):
                    yield got
        if depth < MAX_DEPTH:
            for ws, v in deeper:
                own = [w for w in ws if w not in NOT_NOUNS and w not in {"data", "record", "input", "payload", "body", "param", "arg"}]
                yield from walk(v, own[-1] if own else last, depth + 1)

    yield from walk(args, last, 1)


def items(server: str, tool: str, args: dict, result: str = "", cwd: str | None = None, changed: bool = False) -> list[list[str]]:
    """What a call is about, as [server, argument, value]; server is "" for a full path, and argument is path or sheet for
    those. result adds the ID of what a write created. changed leaves out what the call only read from (a copy's source)."""
    v = verb(server, tool)
    if changed and v in SOURCE_VERBS:
        keep = {k: x for k, x in args.items() if not SOURCES & {singular(w) for w in words(str(k))}}
        target = any(_is_target(str(k)) and list(_named(server, tool, {k: x}, cwd)) for k, x in keep.items())
        rest = {k: x for k, x in keep.items() if _is_target(str(k)) or not any(
            i[1] == "path" for i in _named(server, tool, {k: x}, cwd))}
        if target or v != "copy" and v != "merge" and any(i[1] != "sheet" for i in _named(server, tool, rest, cwd)):
            keep = rest
        args = keep
    data = _parsed(result) if result else None
    made = {"id": data["id"]} if isinstance(data, dict) and "id" in data else {}
    seen, out = set(), []
    for i in itertools.chain(_named(server, tool, made, cwd), _named(server, tool, args, cwd)):
        if tuple(i) not in seen:
            seen.add(tuple(i))
            out.append(i)
            if len(out) == MAX_ITEMS:
                break
    return out


def same(read: list[list[str]], write: list[list[str]], same_noun: bool = False) -> bool:
    """Whether a read used the same ID or path as a write. A parent ID alone (a read of a course, after a quiz in it was
    changed) counts only when both tools are about the same kind of thing (same_noun)."""
    sheets = [{i[2] for i in x if i[1] == "sheet"} for x in (read, write)]
    if all(sheets) and not sheets[0] & sheets[1]:
        return False
    if any(i[1] == "path" and i in write for i in read):
        return True
    ids = [i for i in read if i[1] not in ("path", "sheet")]
    if not ids or any(i[1] == "path" for i in read) or not all(i in write for i in ids):
        return False
    about = {i[1].rpartition("_")[0] for i in ids}
    return same_noun or all(i[1].rpartition("_")[0] in about for i in write if i[1] not in ("path", "sheet"))


def _clip(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 3] + "..."


def short_call(full: str, server: str, tool: str, args: dict) -> str:
    """The call in one short line: long values keep their start and end, and naming arguments come first."""
    naming = [k for k in args if items(server, tool, {k: args[k]})]
    bits = [f"{k}={_value(args[k])}" for k in naming + [k for k in args if k not in naming]]
    return _clip(f"{full}({', '.join(bits)})", ENTRY_CHARS)


def _value(v) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    flat = " ".join(s.split())
    if len(flat) <= VALUE_CHARS:
        return flat
    path = "/" in flat and " " not in flat or re.search(r"[/\\][^/\\]*\.\w{1,5}$", flat)
    head, tail = (10, 45) if path else (30, 25)
    return f"{flat[:head]}...{flat[-tail:]} ({len(s)} chars)"


def note_for(out: str, note: str, budget: int) -> str:
    """The note, cut to what the budget leaves after the result, or "" when there is no room for a useful one."""
    room = budget - len(out)
    if len(note) <= room:
        return note
    return note[: room - 4] + "...]" if room >= 120 else ""


def _count(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _valid(state) -> bool:
    return isinstance(state, dict) and _count(state.get("calls")) and isinstance(state.get("finish_shown"), bool) and isinstance(
        state.get("entries"), list) and all(
        isinstance(e, dict) and _count(e.get("call")) and all(isinstance(e.get(k), str) for k in ("tool", "text", "noun"))
        and isinstance(e.get("items"), list) and all(
            isinstance(i, list) and len(i) == 3 and all(isinstance(x, str) for x in i) for i in e["items"])
        for e in state["entries"])


class ActionLog:
    def __init__(self, state=None, push: bool = False, finish: bool = False, name: str = LIST_TOOL):
        state = state if _valid(state) else {}  # a damaged log starts empty
        self.push, self.finish, self.name = push, finish, name
        self.calls: int = state.get("calls", 0)  # calls the agent made to this server
        self.finish_shown: bool = state.get("finish_shown", False)
        self.entries: list[dict] = state.get("entries", [])  # {"call", "text", "tool", "noun", "items"}

    def to_state(self) -> dict:
        return {"calls": self.calls, "finish_shown": self.finish_shown, "entries": self.entries}

    def spec(self, vocab: str = "") -> dict:
        """vocab: findable wording, the words of the task's servers and tools."""
        what = f"List your earlier actions in this session: {CALLS}" + (f" ({vocab})" if vocab else "")
        return {"name": self.name,
                "description": what + ", recorded automatically by the server. Each line has the tool call number, the "
                f"tool, and its arguments with long values shortened. {MAY_MISS} Use it to check what you already did "
                "instead of relying on memory. Optional filter: query (text in the tool name or arguments). Long lists "
                "are paged with offset.",
                "inputSchema": {"type": "object", "required": [], "properties": {
                    "query": {"type": "string", "description": "only actions whose line contains this text"},
                    "offset": {"type": "integer", "description": "matching actions to skip (for paging)"}}}}

    def list_actions(self, args: dict) -> str:
        q = str(args.get("query") or "").strip().lower()
        try:
            offset = max(0, int(args.get("offset") or 0))
        except (TypeError, ValueError, OverflowError):
            return "Error: offset must be an integer"
        rows = [e for e in self.entries if not q or q in e["text"].lower() or any(q in i[2].lower() for i in e["items"])]
        match = f" matching {_clip(q, 80)!r}" if q else ""
        if not rows:
            return f"0 recorded{match}; this log may be incomplete. {MAY_MISS}"
        head = (f"Your {CALLS}{match}, recorded by the server: {len(rows)}. #N = tool call number. A later call may have "
                f"changed or undone an earlier one. {MAY_MISS}")
        shown, used = [], len(head)
        for e in rows[offset:]:
            line = f"#{e['call']} {e['text']}"
            if used + len(line) + 120 > MAX_PAGE:
                break
            shown.append(line)
            used += len(line) + 1
        end = min(offset, len(rows)) + len(shown)
        foot = ""
        if len(shown) < len(rows):
            foot = (f"\nShowing {min(offset + 1, end)} to {end} of {len(rows)}."
                    + (f" Call {self.name} with offset={end} for more." if end < len(rows) else ""))
        return "\n".join([head, *shown]) + foot

    def observe(self, full: str, server: str, spec: dict, args: dict, result: dict, text: str, cwd: str | None = None) -> str:
        """Record one finished call to a task tool (text is its full result). Returns the note to add, or ""."""
        k = kind(server, spec, args)
        if k == "unknown" or failed(result):
            return ""
        tool = spec["name"]
        noun = (nouns(server, tool) or [""])[-1]
        if k == "finish":
            return self._finish_note() if self.finish and self.entries and not self.finish_shown else ""
        if k == "write":
            self.entries.append({"call": self.calls, "tool": full, "text": short_call(full, server, tool, args), "noun": noun,
                                 "items": items(server, tool, args, text, cwd, changed=True)})
            return ""
        about = items(server, tool, args, cwd=cwd) if self.push else []
        hits = [e for e in self.entries if same(about, e["items"], noun == e["noun"])] if about else []
        if not hits:
            return ""
        shown = "; ".join(f"#{e['call']} {e['text']}" for e in hits[-PUSH_ACTIONS:])
        more = f"; {len(hits) - PUSH_ACTIONS} older in {self.name}" if len(hits) > PUSH_ACTIONS else ""
        note = f"[Server record, automatic: your earlier {CALLS}, and that used the same ID or path: {shown}{more}.]"
        return note if len(note) <= PUSH_CHARS else note[: PUSH_CHARS - 4] + "...]"

    def _finish_note(self) -> str:
        n = len(self.entries)
        head = f"[Server record, automatic: {n} {CALLS}, in this session: "
        tail = f". {MAY_MISS}]"
        head += _clip(", ".join(f"{t} x{c}" for t, c in Counter(e["tool"] for e in self.entries).items()), 600)
        head += ". Newest: "
        more = f"; more in {self.name}"
        lines, used = [], len(head) + len(more) + len(tail)
        for e in reversed(self.entries):
            line = f"#{e['call']} {e['text']}"
            if used + len(line) + 2 > FINISH_CHARS:
                break
            lines.insert(0, line)
            used += len(line) + 2
        return head + "; ".join(lines) + (more if len(lines) < n else "") + tail


def vocabulary(tools: list[tuple[str, dict]], max_chars: int = 900) -> str:
    """'canvas: course, quiz, ...; email: draft, ...' from (server, tool spec) pairs: each server's name and its most
    frequent tool-name nouns, shared out evenly when there is not room for all."""
    by: dict[str, Counter] = {}
    for server, spec in tools:
        if spec["name"] not in FINISH_TOOLS:
            by.setdefault(server, Counter()).update(w for w in dict.fromkeys(nouns(server, spec["name"])) if w not in words(server))
    ranked = {s: sorted(c, key=lambda w: (-c[w], w)) for s, c in by.items()}
    text = ""
    for n in range(0, 1 + max([len(r) for r in ranked.values()], default=0)):
        new = "; ".join(s + (": " + ", ".join(r[:n]) if r[:n] else "") for s, r in ranked.items())
        if len(new) > max_chars:
            break
        text = new
    return text or "the connected servers"


class LocaProxy(OutputProxy):
    """OutputProxy with findable tool text and cut-output note that fit any MCP task."""

    vocab = "the connected servers"  # set once the task's servers have listed their tools

    def tool_specs(self) -> list[tuple]:
        what = f"the stored full text of tool results from this task's servers ({self.vocab})"
        ranked = self.method in ("records", "bm25", "concept")
        how = ("Returns the matching records or lines, best first, with line numbers. " if ranked else
               "Returns matching lines with their line numbers. ")
        how += "" if self.method == "literal" else "Matching ignores case, word endings and small typos. "
        if ranked:
            how += "Optional: filter (text the record must also contain), since and until (YYYY-MM-DD), sort. "
        text = {"search_output": f"Search {what}, such as files, emails, tables, records or logs. Long results are cut and "
                                 "stored under a handle such as OUT-7. "
                                 + ("Omit handle to search all stored outputs. " if self.v2 else "") + how.strip(),
                "read_output": f"Read a range of lines from {what}, by handle such as OUT-7.",
                "list_outputs": f"List {what}: each handle with a short label (tool, record count, date range)."}
        return [(n, text[n].strip(), p, r) for n, _, p, r in super().tool_specs()]

    def wrap(self, text: str, tool: str | None = None, args: dict | None = None) -> str:
        out = super().wrap(text, tool, args)
        h = self.last_handle
        if not h or len(self.store[h]) <= self.budget:
            return out
        body = self.store[h]
        alerts = text[len(body):] if text[len(body):].startswith(ALERT_SEP) else ""
        lines = body.splitlines()
        end = max(1, int(len(self._fit(lines)[0]) * 0.6))
        how = (f"search_output (with handle {h}, or without a handle to search every stored output)" if self.v2
               else f"search_output (handle {h} and a query)")
        def made(end: int, short: bool) -> str:
            hidden = (f"Only lines 0 to {end - 1} are shown; lines {end} to {len(lines) - 1} are hidden. To see them"
                      if end < len(lines) else "All lines are shown above. To find text in it again")
            note = (f"\n[Output stored as {self.tag(h)}: {len(lines)} lines, about {len(body) // 4:,} tokens. {hidden}, call "
                    f"the loca server's {how} to find specific text, or read_output (handle {h}, offset, limit) to read a "
                    f"range of lines.]") if not short else (
                    f"\n[Output stored as {h}: {len(lines)} lines. Shown: 0 to {end - 1}. For the rest call the loca server's "
                    f"search_output or read_output with handle {h}.]")
            return "\n".join(lines[:end]) + note

        while end > 1 and len(made(end, False)) > self.budget:
            end -= 1
        for text in (made(end, False), made(end, True), out[: len(out) - len(alerts)] if alerts else out):
            if len(text) <= self.budget:
                return text + alerts
        return made(end, False) + alerts if end == len(lines) else out  # one line is never cut: no tool reads inside it
