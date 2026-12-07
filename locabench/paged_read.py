"""--paged-read for locabench/aggregate_server.py (off by default): long results that cannot be mistaken for the data, and
a way to read all of them from a script.

Agents often call tools from a script and parse the result. A cut result that still parses is dangerous: the script computes
on a part, or finds nothing, and looks fine. With this option (PagedRead, put in front of OutputProxy or LocaProxy):
- Long JSON that fits once the spaces between values are removed is sent whole that way.
- Longer JSON becomes prose that does not parse, not even from its first bracket to its last (MARK), with the exact
  read_output call to use. A preview, which does not parse either, is a second text item.
- A long result that is not one JSON value (text, CSV, JSON lines) is cut as before, with the same MARK and call in front.
- read_output with char_offset returns valid JSON with a chunk of text; the chunks join to the exact value. With path it returns
  whole items, copied as text, so numbers, repeated keys and escapes stay as they were. An item too long for a page, or a limit
  that does not fit, is an error, never a quietly shorter page.
- The call recommended for a JSON result reads all of it: a path only if over 90% of the characters are in it and every other
  value is shown whole in the second item; else the text.
Short results and what is stored are unchanged. Every reply fits the budget."""

from __future__ import annotations

import json
import re
from collections import OrderedDict

from ehr.output_proxy import ALERT_SEP

MARK = '[{"PARTIAL RESULT, not the data"}'
MIN_BUDGET = 2000
SMALL, MAX_PARTS, MAX_PATH, MAX_LISTED, MAX_TAG, MAX_OTHERS = 200, 30, 500, 12, 120, 1000
CACHE_CHARS = 32_000_000
_SPACE = re.compile(r'("[^"\\]*(?:\\.[^"\\]*)*")|[ \t\n\r]+')
_SURROGATE = re.compile("[\ud800-\udfff]")
_CAP_TAIL = "\n[Result cut to fit the budget; narrow the query.]"


def _no_constant(name):
    raise ValueError(name)  # NaN and Infinity are not JSON


_DEC = json.JSONDecoder(parse_int=str, parse_float=str, parse_constant=_no_constant)  # no size limit on numbers


def _safe(text: str) -> str:
    """Lone surrogates (half characters) cannot be sent as UTF-8, so they are written as JSON escapes."""
    return _SURROGATE.sub(lambda m: f"\\u{ord(m.group()):04x}", text)


def _dump(x) -> str:
    return _safe(json.dumps(x, ensure_ascii=False, separators=(",", ":")))


def _values(text: str) -> list[str]:
    """The JSON value that is the whole text, or the objects and arrays in a row that make it up, without spaces between
    values; [] if it is something else."""
    text, pos, out = text.strip(" \t\n\r"), 0, []
    try:
        while pos < len(text):
            _, end = _DEC.raw_decode(text, pos)
            out.append(_safe(_SPACE.sub(lambda m: m.group(1) or "", text[pos:end])))
            while end < len(text) and text[end] in " \t\n\r":
                end += 1
            pos = end
    except (ValueError, RecursionError):
        return []
    return out if len(out) == 1 or all(v[0] in "{[" for v in out) else []


def _kids(text: str, start: int) -> list[tuple]:
    """(key or index, raw key, start, end) of each value in the container at start of compact JSON text."""
    out, i, obj = [], start + 1, text[start] == "{"
    while text[i] not in "]}":
        i += text[i] == ","
        key, raw = len(out), ""
        if obj:
            key, end = _DEC.raw_decode(text, i)
            raw, i = text[i:end], end + 1
        _, end = _DEC.raw_decode(text, i)
        out.append((key, raw, i, end))
        i = end
    return out


def _kind(text: str, start: int) -> str:
    return {"{": "object", "[": "array", '"': "string", "t": "boolean", "f": "boolean", "n": "null"}.get(text[start], "number")


def _join(path: str, key) -> str:
    return f"{path}/{str(key).replace('~', '~0').replace('/', '~1')}"


def _fit(s: str, start: int, room: int) -> str:
    """The longest piece of s from start whose JSON form fits in room (at least one character)."""
    lo, hi = 1, max(1, min(room, len(s) - start))
    while lo < hi:
        mid = (lo + hi + 1) // 2
        lo, hi = (mid, hi) if len(_dump(s[start:start + mid])) <= room else (lo, mid - 1)
    return s[start:start + lo]


def _int(args: dict, key: str, low: int, default):
    if args.get(key) in (None, ""):
        return default
    try:
        return max(low, int(args[key]))
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{key} must be an integer")


def _js(handle: str, path: str | None = None, **more) -> str:
    """A call as JavaScript. Its keys have no quotes, so it is not JSON that a script could parse by mistake."""
    bits = [f'handle: "{handle}"'] + ([f"path: {_dump(path)}"] if path is not None else []) + [f"{k}: {v}" for k, v in more.items()]
    return f"read_output({{{', '.join(bits)}}})"


class _Cache(OrderedDict):
    """Keeps the newest entries, up to about CACHE_CHARS in all."""

    def add(self, key, value, cost: int):
        self[key] = (value, cost)
        while len(self) > 1 and sum(c for _, c in self.values()) > CACHE_CHARS:
            self.popitem(last=False)
        return value

    def find(self, key):
        if key in self:
            self.move_to_end(key)
            return self[key][0]


class PagedRead:
    """Mixin in front of OutputProxy. self.note is the second text item, set by each wrap()."""

    note = ""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._docs, self._spots = _Cache(), _Cache()

    def tag(self, handle: str) -> str:
        t = super().tag(handle)
        return t if len(t) <= MAX_TAG else t[: MAX_TAG - 3] + "..."

    def _doc(self, handle: str) -> tuple[str, bool]:
        """(compact JSON text, whether it is several values in a row, held as an array); text is "" if not JSON."""
        got = self._docs.find(handle)
        if got is None:
            vals = _values(self.store[handle])
            doc = vals[0] if len(vals) == 1 else f"[{','.join(vals)}]" if vals else ""
            got = self._docs.add(handle, (doc, len(vals) > 1), len(doc))
        return got

    # ------------------------------------------------------------ tools
    def tool_specs(self) -> list[tuple]:
        out = []
        for n, d, p, r in super().tool_specs():
            if n == "read_output":
                d = ('Read a partial/truncated result in full from a script: let t = "", c = 0; while (c !== null) { const p = '
                     'JSON.parse((await read_output({handle: "OUT-7", char_offset: c})).content[0].text); t += p.page_text; '
                     "c = p.next_char_offset } (call it by this tool's full name; t is then the whole text, parseable if the result is JSON). Or pass path, a JSON Pointer "
                     '("" is the top): returns page_items (or page_entries, [key, value] pairs), total_items and next_offset, the next '
                     "offset or null. A limit that does not fit is an error. Without path and char_offset, returns lines as plain text. " + d)
                p = {**p, "offset": {"type": "integer", "description": "first line, or first item with path, starting at 0"},
                     "path": {"type": "string"}, "char_offset": {"type": "integer"}}
            out.append((n, d, p, r))
        return out

    def call(self, name: str, args: dict) -> str:
        self.note = ""
        try:
            if not isinstance(args, dict):
                raise ValueError("arguments must be an object")
            if name == "read_output" and (args.get("path") is not None or args.get("char_offset") is not None):
                return self._read_part(args)
            out = super().call(name, args)
        except (ValueError, OverflowError) as e:
            out = f"Error: {e}"
        except RecursionError:
            out = "Error: the result is nested too deeply to read by path; read it with char_offset and no path"
        out = _safe(out)
        if len(out) > self.budget or name == "read_output" and out.endswith(_CAP_TAIL):
            out, tail = out.removesuffix(_CAP_TAIL), _CAP_TAIL
            if name == "read_output":
                tail = "\n[Cut inside a line to fit. To read it in full, call read_output with this handle and char_offset 0.]"
            out = out[: self.budget - len(tail)] + tail
        return out

    # ------------------------------------------------------------ results
    def wrap(self, text: str, tool: str | None = None, args: dict | None = None) -> str:
        self.note, self.last_handle = "", None
        args = args if isinstance(args, dict) else {}
        if len(text) <= self.budget:
            return super().wrap(text, tool, args)
        vals = _values(text)
        try:
            return self._long_json(text, tool, args, vals) if vals else self._cut_text(text, tool, args)
        except RecursionError:
            self.note = ""
            return self._cut_text(text, tool, args)

    def _long_json(self, text: str, tool, args, vals: list[str]) -> str:
        handle = self.last_handle = self._put(text, tool, args)
        doc, several = self._doc(handle)
        full, note = "\n".join(vals), (f"[This is the complete result; only spaces between JSON values were removed to fit. The "
                                       f"original text is stored as {self.tag(handle)}.]")
        if len(full) + len(note) <= self.budget and doc[0] in "{[":
            self.note = note
            return full
        if several:  # one value per line or per text item
            return self._cut_text(text, tool, args)
        path, others = self._main(doc)
        head = f"{MARK} The result is {len(text):,} characters, too long to show. All of it is stored as {self.tag(handle)}. "
        read = (f"call {_js(handle, char_offset=0)}, then again with char_offset = next_char_offset until that is null, and join "
                "page_text. The joined text " + ("is the string value." if doc[0] == '"' else "is the whole result as JSON."))
        if path is None:
            out = head + f"To read all of it, {read}]"
        else:
            rest = " Its only other values are whole in the second text item, under other_values." if others else ""
            out = head + (f"To read all of it, call {_js(handle, path, offset=0)}, then again with offset = next_offset until that is "
                          f"null, and add up page_{'entries' if doc[self._spot(handle, path)[0]] == '{' else 'items'}.{rest} Or, as text: {read}]")
        for room in (int(self.budget * 0.5), self.budget // 4, self.budget // 10, 0):
            self.note = self._preview(handle, doc, path, others, room)
            if len(out) + len(self.note) <= self.budget * 0.8:
                break
        if len(out) + len(self.note) > self.budget:  # very long paths or keys
            out = head + f"To read all of it, {read}]"
            self.note = self._preview(handle, doc, None, [], 0)
        return out

    def _cut_text(self, text: str, tool, args) -> str:
        """Cut text that says so at its start and at its end. It may already be stored."""
        if not self.last_handle:
            out = super().wrap(text, tool, args) if ALERT_SEP not in text else ""
            if self.last_handle is None or self.store[self.last_handle] != text:
                self.last_handle = self._put(text, tool, args)
        else:
            out = ""
        handle = self.last_handle
        kind = "a JSON array of all the values" if self._doc(handle)[1] else "the whole result"
        head = (f"{MARK} Only the start of this {len(text):,}-character result is below. All of it is stored as {self.tag(handle)}. To read "
                f"all of it, call {_js(handle, char_offset=0)}, then again with char_offset = next_char_offset until that is null, "
                f"and join page_text. The joined text is {kind}.]\n")
        out = _safe(out)
        if 0 < len(out) and len(head) + len(out) <= self.budget:
            return head + out
        n = int(self.budget * 0.6)
        while len(_safe(text[:n])) > self.budget * 0.6:
            n //= 2
        return head + _safe(text[:n]) + (f"\n[Output stored as {self.tag(handle)}: {len(text):,} characters. Only the first {n:,} are "
                                         f"shown, cut inside a line. The rest is hidden.]")

    def _main(self, doc: str) -> tuple[str | None, list]:
        """The path to recommend, and every value outside it ([path, raw text]); None if only the text reads everything."""
        path, s, e, others = "", 0, len(doc), []
        while doc[s] in "{[":
            kids = _kids(doc, s)
            big = max(kids, key=lambda k: k[3] - k[2], default=None)
            if not (doc[s] == "{" and big[3] - big[2] > 0.9 * len(doc) and doc[big[2]] in "{[" and [k[0] for k in kids].count(big[0]) == 1):
                room = self.budget - 400 - 2 * len(_dump(path))
                fits = all(len(raw) + b - a + 4 <= room for _, raw, a, b in kids)
                ok = fits and len(path) <= MAX_PATH and sum(len(_dump(p)) + len(v) for p, v in others) <= MAX_OTHERS
                return (path, others) if ok else (None, [])
            others += [(_join(path, k), doc[a:b]) for k, _, a, b in kids if a != big[2]]
            path, s, e = _join(path, big[0]), big[2], big[3]
        return None, []

    def _preview(self, handle: str, doc: str, main: str | None, others: list, room: int) -> str:
        parts, jobs, used, unlisted = [], [("", 0, len(doc))], 0, 0
        while jobs:  # top levels first
            path, s, e = jobs.pop(0)
            kind = _kind(doc, s)
            part = {"path": path, "type": kind, "chars": e - s}
            if len(parts) >= (MAX_PARTS if room else 3) or len(path) > MAX_PATH or used + len(_dump(part)) > max(400, room // 2):
                unlisted += 1
                continue
            show = []  # whole values that may be shown, as text
            if kind in ("object", "array"):
                kids = _kids(doc, s)
                part["total_items"] = len(kids)
                if kind == "object":
                    last = {k[0]: n for n, k in enumerate(kids)}  # a path to a repeated key means its last value
                    big = [n for n, (_, _, a, b) in enumerate(kids) if b - a > SMALL]
                    listed = {n for n in big if last[kids[n][0]] == n} if len(big) <= MAX_LISTED else set()
                    jobs += [(_join(path, kids[n][0]), *kids[n][2:]) for n in sorted(listed)]
                    show = [f"[{raw},{doc[a:b]}]" for n, (_, raw, a, b) in enumerate(kids) if n not in listed]
                else:
                    show = [doc[a:b] for _, _, a, b in kids]
            elif kind == "string":
                show = json.loads(doc[s:e])
            parts.append((part, show))
            used += len(_dump(part)) + 70
        texts, left = [], max(0, room - used)
        for i, (part, show) in enumerate(parts):
            share, got, size = left // (len(parts) - i), [], 0
            if isinstance(show, str):
                val = _dump(_fit(show, 0, min(share, 1000)) if show and share > 20 else "")
                name, size = "first_chars", len(val)
            else:
                for x in show:
                    if size + len(x) + 1 > share:
                        break
                    got.append(x)
                    size += len(x) + 1
                name, val = "some_entries" if part["type"] == "object" else "first_items", f"[{','.join(got)}]"
                part["shown_items"] = len(got)
            left -= size
            texts.append(_dump(part)[:-1] + f',"{name}":{val}}}')
        how = "" if main is not None else (" To read only some of it, read each large part on its own by its path; for all of it, read the text."
                                           if len(parts) > 1 else "")
        more = f" {unlisted} more parts are not listed." if unlisted else ""
        rest = ",".join(f"[{_dump(p)},{v}]" for p, v in others)
        return (f'[{{"PREVIEW, not the data"}} Large parts and some of their values.{how}{more}\n' + (f'"other_values":[{rest}],\n' if others else "")
                + f'"parts":[{",".join(texts)}]}}]')

    # ------------------------------------------------------------ reading
    def _spot(self, handle: str, path: str) -> tuple:
        """(start, end, kids or None) of the value at path."""
        got = self._spots.find((handle, path))
        if got is not None:
            return got
        doc = self._doc(handle)[0]
        if not path:
            s, e = 0, len(doc)
        else:
            up, step = path.rsplit("/", 1)
            key = step.replace("~1", "/").replace("~0", "~")
            *_, kids = self._spot(handle, up)
            hit = [k for k in kids or [] if str(k[0]) == key]
            if not hit:
                names = ", ".join(str(k[0])[:40] for k in (kids or [])[:12])
                has = "a single value" if kids is None else f"an array of {len(kids)} items" if not kids or not kids[0][1] else f"an object with keys {names}"
                raise ValueError(f"nothing at path {path[:200]!r}: step {step[:80]!r} looks in {has}. A path is a JSON Pointer such as /rows/0")
            *_, s, e = hit[-1]  # a repeated key means its last value, as in JSON.parse
        kids = _kids(doc, s) if doc[s] in "{[" else None
        return self._spots.add((handle, path), (s, e, kids), 200 * (len(kids or []) + 1))

    def _read_part(self, args: dict) -> str:
        handle = self._handle(args, required=True)
        doc, several = self._doc(handle)
        path = args.get("path")
        if path is not None and not isinstance(path, str):
            raise ValueError("path must be a string")
        path = "" if path in (None, "$") else path if path[:1] in ("/", "") else "/" + path
        chars, limit = _int(args, "char_offset", 0, None), _int(args, "limit", 1, None)
        if not doc:
            if path or chars is None:
                raise ValueError(f"{handle} is not JSON; read it with char_offset and no path, or by lines (offset, limit)")
            return self._text_page(handle, None, "text", self.store[handle], chars, limit)
        s, e, kids = (0, len(doc), ()) if not path and chars is not None else self._spot(handle, path)
        if chars is not None or kids is None:
            kind, key = _kind(doc, s), (handle, path, "text")
            text = self._spots.find(key)
            if text is None:
                text = json.loads(doc[s:e]) if kind == "string" else doc[s:e]
                self._spots.add(key, text, len(text))
            return self._text_page(handle, path, "string" if kind == "string" else "json", text, chars or 0, limit)
        kind = "json_values" if several and not path else _kind(doc, s)
        total, start = len(kids), _int(args, "offset", 0, 0)
        start = min(start, total)
        name = "page_entries" if kind == "object" else "page_items"

        def head(end):
            return {"handle": handle, "path": path if len(path) <= MAX_PATH else None, "type": kind, "from": start, "to": end,
                    "total_items": total, "next_offset": end if end < total else None, "complete_for_path": start == 0 and end == total}
        room, got, size = self.budget - len(_dump(head(max(0, total - 1)))) - len(name) - 10, [], 0
        for key, raw, a, b in kids[start: start + limit if limit else None]:
            x = f"[{raw},{doc[a:b]}]" if raw else doc[a:b]
            if size + len(x) + 1 > room:
                if not got:
                    self._too_big(handle, path, kids, start, b - a)
                if limit:
                    raise ValueError(f"limit {limit} does not fit in one page: only {len(got)} items fit from offset {start}, so nothing is "
                                     f"returned. Leave out limit to get as many as fit, and go on at next_offset.")
                break
            got.append(x)
            size += len(x) + 1
        return _dump(head(start + len(got)))[:-1] + f',"{name}":[{",".join(got)}]}}'

    def _too_big(self, handle: str, path: str, kids: list, n: int, size: int):
        own, parent = _join(path, kids[n][0]), _dump(path) if len(path) <= MAX_PATH else "(the same path)"
        repeated = any(k[0] == kids[n][0] for k in kids[n + 1:])
        how = (f"path {_dump(own)} (its items, or its text if it is not a list or object), or with that path and char_offset 0"
               if len(own) <= MAX_PATH and not repeated else f"path {parent} and char_offset 0, which reads everything at that path as text")
        raise ValueError(f"item {n} of {len(kids)} at path {parent} is {size:,} characters, too long for one page, so it is NOT included "
                         f"and nothing is returned. Read it with read_output, handle {handle}, {how}. Then continue here with offset {n + 1}.")

    def _text_page(self, handle: str, path: str | None, kind: str, text: str, start: int, limit: int | None) -> str:
        start = min(start, len(text))

        def page(part, end):
            return _dump({"handle": handle, "path": path if len(path or "") <= MAX_PATH else None, "text_of": kind, "from_char": start,
                          "to_char": end, "total_chars": len(text), "next_char_offset": end if end < len(text) else None,
                          "complete_for_path": start == 0 and end == len(text), "page_text": part})
        part = _fit(text, start, self.budget - len(page("", max(0, len(text) - 1))) - 10) if start < len(text) else ""
        if limit and len(part) < min(limit, len(text) - start):
            raise ValueError(f"limit {limit} does not fit in one page: only {len(part)} characters fit from char_offset {start}, so nothing "
                             "is returned. Leave out limit to get as many as fit, and go on at next_char_offset.")
        part = part[:limit]
        return page(part, start + len(part))
