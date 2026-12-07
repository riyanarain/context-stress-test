"""--paged-read (locabench/paged_read.py) through the real aggregate server with fake children, and by fuzz. json.loads
stands in for JSON.parse. No data, keys or network."""

import json
import os
import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ehr.output_proxy import OutputProxy
from headtohead.run import server_args
from locabench.extras import LocaProxy
from locabench.paged_read import MARK, PagedRead
from tests.test_loca_all_changes import ALL, P3P, SERVERS, long_text, run_loca, start  # noqa: F401  (fixtures)

ON = ["--paged-read"]
READ, GET = "files_read_text_file", "shop_shop_orders_get"
EMAILS = {"emails": [{"id": i, "subject": f"Hello {i}", "from": f"u{i}@x.io"} for i in range(600)], "total": 600}


class Plain(PagedRead, OutputProxy):
    pass


class Loca(PagedRead, LocaProxy):
    pass


def px(cls=Plain, budget=8000, **kw):
    return cls(budget, **({"v2": True} | kw))


def read(p, **args):
    out = p.call("read_output", args)
    assert len(out) <= p.budget, len(out)
    return json.loads(out) if not out.startswith("Error") else out


def wrap(p, text):
    out = p.wrap(text, "tool", {"x": 1})
    assert len(out) + len(p.note) <= p.budget
    return out


def parts(note):
    """The parts of a preview: not JSON as sent, so cut them out."""
    with pytest.raises(ValueError):
        json.loads(note)
    body = note[note.index("\n") + 1:]
    return json.loads("{" + body.removesuffix("]"))


def follow(call, out, note):
    """Do what the first item says, and nothing else: every value of the result."""
    m = re.search(r'read_output\({handle: "(OUT-\d+)"(?:, path: ("(?:[^"\\]|\\.)*"))?, (char_offset|offset): 0}\)', out)
    handle, path, key = m[1], m[2] and json.loads(m[2]), m[3]
    got, at = [], 0
    while at is not None:
        page = json.loads(call("read_output", **{"handle": handle, key: at} | ({"path": path} if path is not None else {})))
        got.append(page["page_text"] if key == "char_offset" else page.get("page_items", page.get("page_entries")))
        at = page["next_" + key]
    if key == "char_offset":
        return json.loads("".join(got)) if page["text_of"] == "json" else "".join(got)
    items = [x for g in got for x in g]
    root = dict(items) if page["type"] == "object" else items
    for p, v in reversed([] if not path else [(path, root)]):
        others = parts(note).get("other_values", [])
        root, steps = {}, path.split("/")[1:]
        for pp, vv in [(path, v), *others]:
            d, ks = root, [k.replace("~1", "/").replace("~0", "~") for k in pp.split("/")[1:]]
            for k in ks[:-1]:
                d = d.setdefault(k, {})
            d[ks[-1]] = vv
    return root


def caller(p):
    return lambda name, **a: p.call(name, a)


def read_text(p, handle, path=""):
    text, at = "", 0
    while at is not None:
        page = read(p, handle=handle, path=path, char_offset=at)
        assert page["from_char"] == len(text)
        text, at = text + page["page_text"], page["next_char_offset"]
    assert len(text) == page["total_chars"]
    return text


def read_items(p, handle, path=""):
    """All items (or pairs), reading too-big ones the way the error says."""
    out, at = [], 0
    while at is not None:
        page = read(p, handle=handle, path=path, offset=at)
        if isinstance(page, str):
            assert "NOT included" in page and f"offset {at + 1}" in page
            how = page.split(", path ")[1]
            own, _ = json.JSONDecoder().raw_decode(how)
            if "(its items" in page:
                val = read(p, handle=handle, path=own, char_offset=0)
                text = read_text(p, handle, own)
                val = text if val["text_of"] == "string" else json.loads(text)
            else:
                val = None  # a repeated or very long key: only readable through its parent
                return None
            total = json.loads(p._doc(handle)[0])
            for step in path.split("/")[1:]:
                total = total[int(step) if isinstance(total, list) else step.replace("~1", "/").replace("~0", "~")]
            out.append([own.rsplit("/", 1)[1].replace("~1", "/").replace("~0", "~"), val] if isinstance(total, dict) else val)
            at = at + 1 if at + 1 < int(page.split(" of ")[1].split()[0]) else None
            continue
        assert page["from"] == at == len(out) and page["to"] == page["next_offset"] or page["next_offset"] is None
        out += page["page_items"] if "page_items" in page else page["page_entries"]
        at = page["next_offset"]
    return out


# ---------------------------------------------------------------- what a script sees
def test_emails_script(start):
    s = start(P3P + ON)
    out, note = s.blocks(READ, reply=json.dumps(EMAILS))
    assert out.startswith(MARK) and len(out) < 1200 and len(out) + len(note) <= 8000
    assert 'read_output({handle: "OUT-1", path: "/emails", offset: 0})' in out
    with pytest.raises(ValueError):
        json.loads(out)
    body = parts(note)
    assert body["other_values"] == [["/total", 600]]
    part = body["parts"][1]
    assert part["path"] == "/emails" and part["total_items"] == 600 and part["first_items"] == EMAILS["emails"][: part["shown_items"]] != []
    calls = []
    assert follow(lambda name, **a: calls.append(a) or s.blocks(name, **a)[0], out, note) == EMAILS and len(calls) <= 6
    one = json.loads(s.blocks("read_output", handle="out-1", path="emails", offset=598, limit=1)[0])  # sloppy path
    assert one["page_items"] == EMAILS["emails"][598:599] and one["next_offset"] == 599 and one["complete_for_path"] is False


ROWS = [{"id": i, "v": "x" * 30} for i in range(300)]
SHAPES = {  # B: shapes where reading one list would leave some of the data out
    "courses": [{"course": i, "students": ROWS[:60]} for i in range(5)],
    "valueRanges": {"valueRanges": [{"range": f"S{i}!A1", "values": [[j, "x" * 40] for j in range(200)]} for i in range(3)]},
    "columns+records": {"columns": [f"c{i}" for i in range(60)], "records": {f"r{i}": {"a": "x" * 40} for i in range(300)}},
    "pending+completed": {"pending": ROWS, "completed": ROWS[:250]},
    "deep": {"ok": True, "data": {"page": 1, "a/b~c": ROWS}}, "list": ROWS, "map": {f"k{i}": {"n": i} for i in range(3000)},
    "one big item": [{"rows": ROWS}, 1], "string in object": {"id": 1, "content": "é😀\n" * 5000}, "string": "a\"b\n" * 5000,
    "number": 10 ** 4000, "many others": {"rows": ROWS * 10, **{f"o{i}": "y" * 100 for i in range(30)}},
}


@pytest.mark.parametrize("name", SHAPES)
@pytest.mark.parametrize("cls", [Plain, Loca])
def test_following_the_instructions_reads_everything(name, cls):
    p, data = px(cls), SHAPES[name]
    text = json.dumps(data, indent=1)
    if name == "number":
        text = "[" + ",".join([text] * 3) + "]"
        data = [data] * 3
    out = wrap(p, text)
    assert out.startswith(MARK) and follow(caller(p), out, p.note) == data
    assert "/0" not in out


def test_four_json_items(start):
    s, data = start(P3P + ON), [{"rows": ROWS, "n": i} for i in range(4)]
    blocks = s.blocks(GET, blocks=[json.dumps(d, indent=2) for d in data])
    assert blocks[0].startswith(MARK) and len(blocks) == 1 and follow(lambda n, **a: s.blocks(n, **a)[0], blocks[0], "") == data


def test_recommendation_is_a_path_only_when_it_holds_nearly_everything():
    def rec(data):
        p = px()
        out = wrap(p, json.dumps(data))
        return re.search(r'path: ("[^"]*")', out)[1] if "path:" in out else None, p.note
    assert rec(EMAILS)[0] == '"/emails"' and rec(SHAPES["deep"])[0] == '"/data/a~1b~0c"'
    assert rec(SHAPES["list"])[0] == '""' and rec({"rows": {f"k{i}": {"n": i} for i in range(3000)}, "t": 1})[0] == '"/rows"'
    for n in ("courses", "valueRanges", "pending+completed", "one big item", "string in object", "many others"):
        got, note = rec(SHAPES[n])
        assert got != '"/rows"' and (got is None or n == "courses"), (n, got)
    note = rec(SHAPES["pending+completed"])[1]
    assert "read each" in note and {"/pending", "/completed"} <= {x["path"] for x in parts(note)["parts"]}


def test_limit_that_does_not_fit_is_an_error():
    p = px()
    wrap(p, json.dumps(ROWS * 2))
    n = len(read(p, handle="OUT-1", path="")["page_items"])
    assert 50 < n < 250 and len(read(p, handle="OUT-1", path="", limit=n)["page_items"]) == n
    for lim in (n + 1, 250, 10 ** 9):
        assert f"only {n} items fit" in read(p, handle="OUT-1", path="", limit=lim)
    assert len(read(p, handle="OUT-1", path="", offset=590, limit=250)["page_items"]) == 10  # the real end
    assert "characters fit" in read(p, handle="OUT-1", char_offset=0, limit=8000)
    assert len(read(p, handle="OUT-1", char_offset=0, limit=100)["page_text"]) == 100


def test_under_budget_is_identical_and_indented_json_that_fits_stays_whole(start):
    s = start(P3P + ON)
    for reply in ["done", "", "[]", json.dumps({"a": list(range(900))}, indent=1), "plain\n" * 1000, "x" * 8000]:
        assert s.blocks(READ, reply=reply) == [reply]
    data = {"rows": [{"id": i, "v": "a  b"} for i in range(150)]}
    full = json.dumps(data, indent=8)
    assert len(full) > 8000
    out = s.blocks(READ, reply=full)
    assert json.loads(out[0]) == data and "complete result" in out[1] and len(out) == 2
    assert full in json.loads(s.state.read_text())["stored_outputs"].values()


def test_errors_and_structured_content_keep_their_meaning(start):
    s = start(P3P + ON)
    big = json.dumps(EMAILS)
    for bad in (True, False):
        assert s.rpc("tools/call", {"name": GET, "arguments": {"reply": big, "bad": bad}})["isError"] is bad
    r = s.rpc("tools/call", {"name": GET, "arguments": {"blocks": [], "structured": EMAILS}})
    assert r["content"][0]["text"].startswith(MARK) and "structuredContent" not in r  # dropped with or without the option
    r = s.rpc("tools/call", {"name": "read_output", "arguments": {"handle": "OUT-1", "path": "/nope"}})
    assert r["isError"] and r["content"][0]["text"].startswith("Error: nothing at path '/nope'") and "emails, total" in r["content"][0]["text"]
    for a in ({"path": 5}, {"path": "", "offset": "x"}, {"path": "", "offset": float("inf")}, {"char_offset": []}, {"path": "/emails/x"},
              {"path": "", "handle": "OUT-99"}, {"offset": float("inf")}):
        assert s("read_output", **{"handle": "OUT-1", **a}).startswith("Error"), a
    s.rpc("tools/call", {"name": GET, "arguments": {"reply": big}})
    assert len(s.blocks(GET, rpc_error=1)) == len(s.blocks("nope")) == 1  # no note left over from an earlier call


def test_several_json_values(start):
    """Some servers return a list as one text item per element."""
    s, rows = start(P3P + ON), EMAILS["emails"]
    out = s.blocks(GET, blocks=[json.dumps(r, indent=2) for r in rows])
    assert len(out) == 1 and out[0].startswith(MARK) and "a JSON array of all the values" in out[0]
    assert follow(lambda n, **a: s.blocks(n, **a)[0], out[0], "") == rows
    assert json.loads(s.blocks("read_output", handle="OUT-1", path="", offset=590)[0])["page_items"] == rows[590:]
    few = s.blocks(GET, blocks=[json.dumps(r, indent=30) for r in rows[:70]])
    assert [json.loads(x) for x in few[0].split("\n")] == rows[:70] and "complete result" in few[1]


def test_special_shapes():
    p = px()
    multi = {"a": [{"n": i, "t": "x" * 30} for i in range(300)], "b": {"c/d~": [list(range(9)) for _ in range(900)]}, "n": 1}
    wrap(p, json.dumps(multi))
    assert {x["path"]: x["total_items"] for x in parts(p.note)["parts"]} == {"": 3, "/a": 300, "/b": 1, "/b/c~1d~0": 900}
    assert read_items(p, "OUT-1", "/b/c~1d~0") == multi["b"]["c/d~"] and read_items(p, "OUT-1", "/a") == multi["a"]
    doc = {"id": 7, "content": "He said \"é😀\"\n" * 2000}  # one big string
    wrap(p, json.dumps(doc))
    part = parts(p.note)["parts"][1]
    assert part["path"] == "/content" and doc["content"].startswith(part["first_chars"]) and part["chars"] > 24000
    assert read_text(p, "OUT-2", "/content") == doc["content"] and json.loads(read_text(p, "OUT-2")) == doc
    assert dict(map(tuple, read(p, handle="OUT-2", path="", limit=1)["page_entries"])) == {"id": 7}
    assert "item 1 of 2" in read(p, handle="OUT-2", path="", offset=1)
    raw = '{"big":[' + ",".join(["12345678901234567890.1000", "1e5", "-0.0"] * 900) + '],"k":1,"k":2,"u":"\\ud800"}'  # text is kept
    p.wrap(raw)
    out = p.call("read_output", {"handle": "OUT-3", "path": "/big", "limit": 3})
    assert '"page_items":[12345678901234567890.1000,1e5,-0.0]' in out
    assert read_text(p, "OUT-3") == raw and read(p, handle="OUT-3", path="", offset=1)["page_entries"][:2] == [["k", 1], ["k", 2]]
    assert read(p, handle="OUT-3", path="/k")["page_text"] == "2"
    digits = "[" + "9" * 20000 + ",5]"  # a number longer than a page, past Python's own digit limit
    wrap(p, digits)
    assert read_text(p, "OUT-4") == digits and "NOT included" in read(p, handle="OUT-4", path="")
    assert read(p, handle="OUT-4", path="", offset=1)["page_items"] == [5]
    flat = {f"k{i}": "v" * 20 for i in range(900)}  # no lists; more than a page of small entries
    wrap(p, json.dumps(flat))
    assert parts(p.note)["parts"][0]["total_items"] == 900 and dict(map(tuple, read_items(p, "OUT-5"))) == flat
    records = {f"id{i}": {"t": "v" * 250} for i in range(900)}
    wrap(p, json.dumps(records))
    assert [x["path"] for x in parts(p.note)["parts"]] == [""]
    assert dict(map(tuple, read_items(p, "OUT-6"))) == records
    wrap(p, json.dumps([{"rows": [{"i": i} for i in range(3000)]}]))
    assert [x["path"] for x in parts(p.note)["parts"]] == [""]
    twice = '{"k":"' + "a" * 9000 + '","k":"' + "b" * 9000 + '"}'
    p.wrap(twice)
    assert "char_offset 0, which reads everything" in read(p, handle="OUT-8", path="") and read_text(p, "OUT-8") == twice
    assert read(p, handle="OUT-8", path="/k")["page_text"][0] == "b"  # as in JSON.parse


def test_cut_text_says_so_at_its_start_and_end():
    p, plain = px(), OutputProxy(8000, v2=True)
    csv = "id,name\n" + "\n".join(f"{i},n{i}" for i in range(3000))
    for n, text in enumerate([long_text(), csv, '{"cut": [1, 2\n' * 900, "Query executed. Rows:\n" + json.dumps(ROWS, indent=1),
                              "[NaN,\n" * 2000 + "1" + "]" * 2000], 1):
        out, old = wrap(p, text), plain.wrap(text, "tool", {"x": 1})
        assert out.startswith(MARK) and out.endswith(old) and p.note == "" and f'read_output({{handle: "OUT-{n}", char_offset: 0}})' in out[:500]
        assert read_text_plain(p, f"OUT-{n}") == text
        assert "not JSON" in read(p, handle=f"OUT-{n}", path="")
    jsonl = "\n".join(map(json.dumps, ROWS))
    out = wrap(p, jsonl)
    assert out.startswith(MARK) and "cut inside a line" in out and json.dumps(ROWS[0]) in out
    line = "h" * 20000
    out = wrap(p, line)
    assert "Only the first 4,800 are shown" in out and read_text_plain(p, p.last_handle) == line
    alert = "a\n\n[ALERT] b\n" + "c" * 9000  # only the EHR server adds alerts
    assert wrap(p, alert).startswith(MARK) and p.store[p.last_handle] == alert
    for cls, kw in [(Plain, {"v2": False}), (Loca, {"v2": False}), (Loca, {})]:
        q = px(cls, **kw)
        assert len(q.wrap(line)) <= 8000 and list(q.store) == ["OUT-1"]
        assert len(q.call("read_output", {"handle": "OUT-1"})) <= 8000 and "char_offset 0" in q.call("read_output", {"handle": "OUT-1"})
        assert len(q.call("search_output", {"handle": "OUT-1", "query": "hhh"})) <= 8000


def read_text_plain(p, handle):
    text, at = "", 0
    while at is not None:
        page = read(p, handle=handle, char_offset=at)
        text, at = text + page["page_text"], page["next_char_offset"]
    return text


def test_line_reads_still_work():
    p, plain = px(), OutputProxy(8000, v2=True)
    text = json.dumps(EMAILS, indent=2)
    p.wrap(text), plain.wrap(text)
    for a in ({}, {"offset": 50, "limit": 5}, {"offset": 2990}, {"limit": 0}, {"offset": 9 ** 9}):
        assert p.call("read_output", {"handle": "OUT-1", **a}) == plain.call("read_output", {"handle": "OUT-1", **a})


# ---------------------------------------------------------------- ordinary scripts, in real JavaScript (H)
# t = content[0].text, all = every text item joined, items = the texts, call(args) = the text of read_output. The right answer
# is what the script gives on the full result; scripts that call read_output say it themselves.
DATA = {  # shape -> (full text, names of its list)
    "obj": json.dumps(EMAILS, indent=2), "obj1": json.dumps(EMAILS), "list": json.dumps(EMAILS["emails"], indent=2),
    "list1": json.dumps(EMAILS["emails"]), "map": json.dumps({f"k{i}": {"n": i} for i in range(3000)}, indent=1),
    "nested": json.dumps({"ok": True, "data": {"emails": EMAILS["emails"]}}, indent=2),
    "two": json.dumps({"pending": EMAILS["emails"], "completed": EMAILS["emails"][:300]}, indent=2),
    "str": json.dumps("word " * 5000), "num": "7" * 9000,
    "csv": "id,amount\n" + "\n".join(f"{i},{i % 7}" for i in range(3000)),
    "jsonl": "\n".join(map(json.dumps, EMAILS["emails"])), "prose": "Query executed successfully. Rows:\n" + json.dumps(EMAILS["emails"], indent=2),
}
J, LISTS, OBJS = "const j = JSON.parse(t); ", "list list1", "obj obj1"
SLICE = "const j = JSON.parse(t.slice(t.indexOf('{0}'), t.lastIndexOf('{1}') + 1)); "
SCRIPTS = [  # (class, shapes, body)
    ("default-empty", OBJS, J + "return (j.emails || []).length"), ("default-empty", OBJS, J + "return (j.emails ?? []).filter(e => e.id > 3).length"),
    ("default-empty", "nested", J + "return ((j.data || {}).emails || []).length"), ("default-empty", "two", J + "return (j.pending || []).length + (j.completed || []).length"),
    ("default-empty", OBJS, J + "return j.total || 0"), ("default-empty", OBJS, J + "const {emails = []} = j; return emails.length"),
    ("default-empty", LISTS, J + "return (j.length || 0)"),
    ("optional", OBJS, J + "return j.emails?.length ?? 0"), ("optional", "nested", J + "return j?.data?.emails?.map(e => e.id).join() ?? ''"),
    ("optional", LISTS, J + "return j[0]?.subject ?? null"), ("optional", "two", J + "return j.completed?.at(-1)?.id ?? -1"),
    ("shape", LISTS, J + "return (Array.isArray(j) ? j : [j]).length"), ("shape", LISTS + " " + OBJS, J + "return (Array.isArray(j) ? j : j.emails || j.items || []).length"),
    ("shape", OBJS + " map nested two", J + "return Object.keys(j).length"), ("shape", "map", J + "return Object.values(j).reduce((a, v) => a + (v.n || 0), 0)"),
    ("shape", "map", J + "return j.k2500 ? j.k2500.n : 'missing'"), ("shape", "map", J + "return 'k2999' in j"),
    ("shape", LISTS, J + "let n = 0; for (let i = 0; i < j.length; i++) n += j[i].id; return n"), ("shape", LISTS, J + "let n = 0; for (const i in j) n++; return n"),
    ("shape", "obj obj1 two", J + "return Object.values(j).flat().length"), ("shape", "str", "return JSON.parse(t).length"), ("shape", "num", "return String(JSON.parse(t))"),
    ("flatMap", LISTS + " " + OBJS, "return [t].flatMap(x => { const j = JSON.parse(x); return j.emails ?? j }).length"),
    ("flatMap", OBJS, "return items.flatMap(x => JSON.parse(x).emails ?? []).length"), ("flatMap", LISTS, "return items.flatMap(x => JSON.parse(x)).length"),
    ("catch", OBJS, "let j; try { j = JSON.parse(t) } catch { j = {emails: []} } return j.emails.length"),
    ("catch", LISTS + " jsonl", "return t.split('\\n').flatMap(l => { try { return [JSON.parse(l)] } catch { return [] } }).length"),
    ("catch", OBJS, "for (const x of items) { try { return (JSON.parse(x).emails || []).length } catch {} } throw Error('no JSON')"),
    ("catch", OBJS + " list list1", "const p = items.map(x => { try { return JSON.parse(x) } catch { return null } }).filter(Boolean); if (!p.length) throw Error('none'); return p.flat().length"),
    ("slice", LISTS + " prose", SLICE.replace("{0}", "[").replace("{1}", "]") + "return j.length"), ("slice", "list1", SLICE.replace("{0}", "[{").replace("{1}", "]") + "return j.length"),
    ("slice", OBJS + " nested two map", SLICE.replace("{0}", "{").replace("{1}", "}") + "return Object.keys(j).length"),
    ("slice", "obj1", SLICE.replace("{0}", '{"').replace("{1}", "}") + "return (j.emails || []).length"),
    ("slice", LISTS + " prose", SLICE.replace("{0}", "[").replace("{1}", "]").replace("t.", "all.") + "return j.length"),
    ("slice", OBJS + " nested two", SLICE.replace("{0}", "{").replace("{1}", "}").replace("t.", "all.") + "return Object.keys(j).length"),
    ("slice", OBJS, "const j = JSON.parse(t.split('\\n[Output')[0]); return (j.emails || []).length"),
    ("slice", OBJS, "return (JSON.parse(items.at(-1)).emails || []).length"),
    ("regex", OBJS + " " + LISTS, "return JSON.parse(t.match(/[\\[{][\\s\\S]*[\\]}]/)[0]).length ?? 0"),
    ("regex", "obj nested prose", "return [...t.matchAll(/\\{[^{}]*\\}/g)].map(m => JSON.parse(m[0])).length"),
    ("regex", "obj obj1 list list1 prose jsonl", "return (t.match(/\"id\":/g) || []).length"), ("regex", "obj obj1", "const m = t.match(/\"total\": (\\d+)/); return m ? +m[1] : 0"),
    ("regex", "str", "return (t.match(/word/g) || []).length"),
    ("csv", "csv", "return t.trim().split('\\n').slice(1).length"), ("csv", "csv", "return t.trim().split('\\n').slice(1).reduce((a, l) => a + Number(l.split(',')[1]), 0)"),
    ("csv", "csv", "const [h, ...r] = t.split('\\n').map(l => l.split(',')); const k = h.indexOf('amount'); if (k < 0) throw Error('no column'); return r.reduce((a, x) => a + +x[k], 0)"),
    ("csv", "csv", "return t.split('\\n').filter(l => /^\\d+,\\d+$/.test(l)).length"), ("csv", "csv", "return t.split('\\n').some(l => l.startsWith('2900,'))"),
    ("jsonl", "jsonl", "return t.split('\\n').map(l => JSON.parse(l)).length"), ("jsonl", "jsonl", "return t.split('\\n').filter(l => l.startsWith('{')).map(JSON.parse).length"),
]
# Scripts that call read_output: (class, shape, expected, body). Under plain the paging arguments mean lines.
LOOPS = [
    ("loop", "list", 600, "const a = []; let o = 0; while (o !== null) { const p = JSON.parse(call({handle: 'OUT-1', path: '', offset: o})); a.push(...p.page_items); o = p.next_offset } return a.length"),
    ("loop", "list", 600, "const a = []; for (let o = 0; ; o += 250) { const p = JSON.parse(call({handle: 'OUT-1', path: '', offset: o, limit: 250})); a.push(...p.page_items); if (p.page_items.length < 250) break } return a.length"),
    ("loop", "list", 600, "const a = []; for (let o = 0; o < 600; o += 200) a.push(...JSON.parse(call({handle: 'OUT-1', path: '', offset: o, limit: 200})).page_items); return a.length"),
    ("loop", "list", 600, "const a = []; for (let o = 0; ; o += 50) { const p = JSON.parse(call({handle: 'OUT-1', path: '', offset: o, limit: 50})); a.push(...p.page_items); if (p.page_items.length < 50) break } return a.length"),
    ("loop", "list", 600, "return (JSON.parse(call({handle: 'OUT-1', path: '', offset: 0, limit: 600})).emails || []).length"),
    ("loop", "list", 600, "let t2 = '', c = 0; while (c !== null) { const p = JSON.parse(call({handle: 'OUT-1', char_offset: c})); t2 += p.page_text; c = p.next_char_offset } return JSON.parse(t2).length"),
    ("loop", "list", 600, "let t2 = ''; for (let c = 0; ; c += 8000) { const p = JSON.parse(call({handle: 'OUT-1', char_offset: c, limit: 8000})); t2 += p.page_text; if (p.page_text.length < 8000) break } return JSON.parse(t2).length"),
    ("loop", "two", 900, "const j = JSON.parse(call({handle: 'OUT-1', path: ''})); return Object.fromEntries(j.page_entries).pending.length"),
    ("loop", "csv", 3001, "let t2 = '', c = 0; while (c !== null) { const p = JSON.parse(call({handle: 'OUT-1', char_offset: c})); t2 += p.page_text; c = p.next_char_offset } return t2.split('\\n').length"),
    ("loop", "list", 600, "return JSON.parse(call({handle: 'OUT-1', offset: 0, limit: 5000})).length"),
]
# Silent under the new option although plain is right: plain never cuts one-line JSON, and these scripts ignore what they cannot parse.
KNOWN = {("obj1", "\"id\":"), ("list1", "\"id\":"), ("obj1", "\"total\""), ("str", "word/g"), ("list1", "catch { return [] }")}
RUNNER = r"""
const fs = require('fs'); let buf = '';
const ask = () => { let i; while ((i = buf.indexOf('\n')) < 0) { const b = Buffer.alloc(1 << 16); const n = fs.readSync(0, b); if (!n) process.exit(); buf += b.toString('utf8', 0, n) } const l = buf.slice(0, i); buf = buf.slice(i + 1); return JSON.parse(l) };
const tell = x => fs.writeSync(1, JSON.stringify(x) + '\n');
for (let m; (m = ask()); ) { const call = a => { tell({call: a}); return ask() }; let r;
  try { r = {value: new Function('t', 'all', 'items', 'call', m.body)(m.items[0], m.items.join('\n'), m.items, call) ?? null } } catch (e) { r = {loud: String(e).slice(0, 200)} }
  tell(r) }
"""


def classify():
    node = subprocess.Popen(["node", "-e", RUNNER], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def run(body, items, proxy):
        def send(x):
            node.stdin.write(json.dumps(x) + "\n")
            node.stdin.flush()
        send({"body": body, "items": items})
        for line in node.stdout:
            got = json.loads(line)
            if "call" not in got:
                return got
            send(proxy.call("read_output", got["call"]))

    rows = []
    for kind, shapes, want, body in [(k, sh, None, b) for k, sh, b in SCRIPTS] + LOOPS:
        for shape in shapes.split():
            full = DATA[shape]
            want_here = run(body, [full], None) if want is None else {"value": want}
            if "value" not in want_here:
                node.kill()
                pytest.fail(f"bad script {shape} {body} {want_here}")
            verdict = {}
            for name, p in [("plain", OutputProxy(8000, v2=True, search="concept", synonyms=True, patient_labels=True)),
                            ("new", px(search="concept", synonyms=True, patient_labels=True))]:
                out = p.wrap(full, "tool", {})
                got = run(body, [x for x in (out, getattr(p, "note", "")) if x], p)
                verdict[name] = "loud" if "loud" in got else "right" if got == want_here else "silent"
            rows.append((kind, shape, body, verdict["plain"], verdict["new"]))
    node.stdin.close()
    node.kill()
    return rows


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_ordinary_scripts_are_no_worse_than_plain():
    rows = classify()
    for name, i in (("plain", 3), ("new", 4)):
        print(name, {v: sum(r[i] == v for r in rows) for v in ("silent", "loud", "right")}, "of", len(rows))
    worse = [r for r in rows if r[4] == "silent" and r[3] != "silent"]
    known = [r for r in worse if any(r[1] == shape and bit in r[2] for shape, bit in KNOWN)]
    assert [r for r in worse if r not in known] == []
    assert len(known) == 5 and all(r[3] == "right" for r in known)


# ---------------------------------------------------------------- fuzz
WORDS = ["", "a", "héllo", "😀" * 3, 'q"uo\\te', "line\nbreak\t\x01", " ", "a/b~c", "\ud800", "word " * 40]


def rand(rng, depth):
    r = rng.random()
    if depth <= 0 or r < 0.35:
        return rng.choice([None, True, rng.randint(-10**25, 10**25), rng.random() * 10 ** rng.randint(-200, 200), "x" * rng.choice([5, 5, 300, 300, 9000]),
                           rng.choice(WORDS), rng.choice(WORDS) * rng.choice([1, 1, 1, 1, 100, 500])])
    n = rng.choice([0, 1, 3, 12])
    if r < 0.7:
        return [rand(rng, depth - 1) for _ in range(n)]
    return {rng.choice(WORDS) + str(rng.randint(0, 99)): rand(rng, depth - 1) for _ in range(n)}


@pytest.mark.parametrize("cls,kw", [(Plain, {}), (Loca, {"search": "concept", "patient_labels": True}), (Plain, {"v2": False}), (Plain, {"budget": 2500})])
def test_fuzz(cls, kw):
    rng, seen = random.Random(11), 0
    for n in range(80):
        data = rng.choice([list, lambda x: {"r": x, "n": 1}])([rand(rng, 3) for _ in range(rng.choice([1, 4, 12]))])
        text = json.dumps(data, indent=rng.choice([None, 2, 12]), ensure_ascii=rng.random() < 0.5)
        p = px(cls, **kw)
        out = p.wrap(text, "some_tool", {"x": 1})
        assert len(out) + len(p.note) <= max(p.budget, 0) or out == text
        if len(text) <= p.budget:
            assert out == text
            continue
        seen += 1
        assert p.store["OUT-1"] == text
        if not out.startswith(MARK):
            assert json.loads(out) == data
        else:
            for t in (out, p.note):
                for l, r in ("[]", "{}"):
                    with pytest.raises(ValueError):
                        json.loads(t[t.index(l): t.rindex(r) + 1])
            assert follow(caller(p), out, p.note) == data
        assert json.loads(read_text(p, "OUT-1")) == data
        items = read_items(p, "OUT-1")
        if items is not None:
            assert (dict(map(tuple, items)) if isinstance(data, dict) else items) == data
        (out + p.note + p.call("read_output", {"handle": "OUT-1", "path": ""})).encode()
    assert seen > 40


def test_random_text_never_passes_the_budget():
    rng = random.Random(5)
    for _ in range(300):
        text = "\n".join(rng.choice(["{", "[1]", "x", '"a', ","]) * rng.choice([1, 50, 5000]) for _ in range(rng.choice([1, 5, 400])))
        for cls in (Plain, Loca):
            p = px(cls)
            assert len(p.wrap(text)) + len(p.note) <= 8000 or len(text) <= 8000


def test_big_results_are_quick_and_caches_are_capped(monkeypatch):
    import time
    from locabench import paged_read
    p, t = px(), time.time()
    data = [{"id": i, "t": "x" * 80} for i in range(20000)]
    wrap(p, json.dumps(data))
    for i in range(10):
        read(p, handle="OUT-1", path="", offset=i * 1900)
    wrap(p, json.dumps({"s": 'a"\n\\' * 1_000_000}))  # 4 million characters, escaped
    for i in range(300):
        read(p, handle="OUT-2", path="/s", char_offset=i * 10000)
    for i in range(300):
        read(p, handle="OUT-1", path=f"/{i}/t")
    assert time.time() - t < 8
    monkeypatch.setattr(paged_read, "CACHE_CHARS", 100_000)
    for i in range(60):
        wrap(p, json.dumps([i] * 20000))
        read(p, handle=p.last_handle, path="", offset=5)
    for c in (p._docs, p._spots):
        assert len(c) == 1 or sum(x for _, x in c.values()) <= 100_000


# ---------------------------------------------------------------- odd input
@pytest.mark.parametrize("depth", [900, 9000, 9990, 9997, 20000, 100_000])
def test_deep_nesting_does_not_stop_the_server(start, depth):
    s = start(P3P + ON)
    for text in ["[" * depth + "1" * 8000 + "]" * depth, '{"a":' * depth + "1" * 9000 + "}" * depth]:
        out = s.blocks(GET, reply=text)
        assert out[0].startswith(MARK) and sum(map(len, out)) <= 8000
        handle = re.search(r"OUT-\d+", out[0])[0]
        s("read_output", handle=handle, path="/0/0")
        assert s.blocks("read_output", handle=handle, path="")
        got, at = "", 0
        while at is not None and len(got) < 9000:
            page = json.loads(s.blocks("read_output", handle=handle, char_offset=at)[0])
            got, at = got + page["page_text"], page["next_char_offset"]
        assert text.startswith(got)
    s.p.stdin.write('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":' + "[" * depth + "]" * depth + "}\n")
    s.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {"name": GET, "arguments": {}}}) + "\n")
    s.p.stdin.flush()
    for line in s.p.stdout:  # the odd request may or may not get an answer
        if json.loads(line)["id"] == 99:
            assert json.loads(line)["result"]["content"][0]["text"] == "done"
            break


def test_long_tag_surrogates_and_odd_arguments(start):
    s = start(P3P + ON)
    for reply in (json.dumps(EMAILS), long_text(), "h" * 20000, json.dumps({"a": ROWS, "b": ROWS})):
        assert sum(map(len, s.blocks(GET, patient_id="P" * 9000, reply=reply))) <= 8000
    for n in ("read_output", "search_output", "list_outputs"):
        assert len(s(n, handle="OUT-1", query="hello", path="")) <= 8000 and len(s(n, handle="OUT-1", query="hello")) <= 8000
    for params in ([], "x", {"name": "read_output", "arguments": "abc"}, {"name": "read_output", "arguments": [1]}, {"name": ["x"], "arguments": {}},
                   {"name": GET, "arguments": [1]}, {"name": "read_output", "arguments": {"handle": ["x"], "path": ""}}):
        r = s.rpc("tools/call", params)
        assert "content" in r and (r["isError"] or params["name"] == GET), params
    texts = {"json": '["\ud800' + "x" * 9000 + '", "' + "\ud83d" * 9000 + '"]', "text": "\udc00 a\n" * 3000}
    for text in texts.values():
        p = px()
        out = wrap(p, text)
        bits = [out, p.note] + [p.call("read_output", {"handle": "OUT-1", **a}) for a in ({"path": "/0"}, {"char_offset": 0}, {"path": ""}, {})]
        assert all(len(b) <= 8000 and b.encode() for b in bits if b)
        assert follow(caller(p), out, p.note) == (json.loads(text) if text[0] == "[" else text)


def test_description():
    from locabench.extras import LocaProxy as L
    for cls in (Plain, Loca):
        p = px(cls)
        p.vocab = "shop: order"
        d = dict((n, d) for n, d, *_ in p.tool_specs())["read_output"]
        old = dict((n, d) for n, d, *_ in (OutputProxy if cls is Plain else L)(8000, v2=True).tool_specs())["read_output"]
        assert d.startswith("Read a partial/truncated result") and "next_char_offset" in d and len(d) - len(old) < 720
    assert d.index("shop: order") > d.index("plain text")


# ---------------------------------------------------------------- server: restart, log notes, off, conditions
def test_restart_and_log_notes(start):
    s = start(ALL + ON)
    s("shop_shop_orders_update", id=5)
    out = s.blocks(GET, id=5, reply=json.dumps(EMAILS))
    assert out[0].startswith(MARK) and out[1].startswith('[{"PREVIEW') and out[2].startswith("[Server record") and sum(map(len, out)) <= 8000
    s.p.kill()
    s.p.wait()
    s = start(ALL + ON)
    assert json.loads(s.blocks("read_output", handle="OUT-2", path="/emails", offset=599)[0])["page_items"] == EMAILS["emails"][599:]
    assert "#1 shop_shop_orders_update" in s("list_my_actions")


def test_tool_text(start):
    for flags in (P3P, P3P[:2], ALL):
        off = start(flags).tools()
        on = start(flags + ON).tools()
        assert list(on) == list(off)
        changed = {n for n in on if on[n] != off[n]}
        assert changed == {"read_output"}
        ro = on["read_output"]
        assert set(ro["inputSchema"]["properties"]) == {"handle", "offset", "limit", "path", "char_offset"} and ro["inputSchema"]["required"] == ["handle"]
        assert ro["description"].endswith(off["read_output"]["description"])


BASE = Path(os.environ.get("JSONBASE", "/nonexistent"))  # a copy of the repo from before --paged-read


@pytest.mark.skipif(not BASE.exists(), reason="needs the unmodified copy")
@pytest.mark.parametrize("flags", [[], P3P[:2], P3P[:3], P3P[:6], P3P, P3P + ALL[-4:], ALL[-3:], P3P + ["--findable-loca"], P3P[:2] + ALL[-4:]])
def test_off_is_identical_to_the_unmodified_copy(tmp_path, flags, monkeypatch):
    from tests import test_loca_all_changes as t
    seen = []
    for i, repo in enumerate((BASE, t.REPO)):
        monkeypatch.setattr(t, "REPO", repo)
        (tmp_path / str(i)).mkdir()
        s = t.Server(tmp_path / str(i), flags, SERVERS)
        got = [s.rpc("tools/list")]
        big = json.dumps(EMAILS)
        for name, a in [(GET, {"id": 5}), ("shop_shop_orders_update", {"id": 5}), (GET, {"id": 5, "reply": big}), (GET, {"reply": ""}),
                        (READ, {"reply": long_text()}), (GET, {"bad": True, "reply": "x" * 9000}), (GET, {"blocks": ["{}", "[]"]}),
                        (GET, {"blocks": [], "structured": EMAILS}), (READ, {"reply": "a\n\n[ALERT] b" + "c" * 9000}),
                        ("read_output", {"handle": "OUT-1", "offset": 1}), ("read_output", {"handle": "OUT-2", "path": "", "char_offset": 0}),
                        ("search_output", {"handle": "OUT-1", "query": "Hello 5"}), ("list_outputs", {}), ("list_my_actions", {}),
                        (GET, {"rpc_error": 1}), ("nope", {}), ("claim_done_claim_done", {})]:
            got.append(s.rpc("tools/call", {"name": name, "arguments": a}))
            got.append(s.state.read_text() if s.state.exists() else None)
        s.close()
        seen.append(json.dumps(got))
    assert seen[0] == seen[1]


def test_paged_read_needs_the_proxy(tmp_path):
    import sys
    from tests.test_loca_all_changes import REPO
    (tmp_path / "c.json").write_text('{"mcpServers": {}}')
    for extra in ([], ["--proxy-budget", "500"]):
        r = subprocess.run([sys.executable, str(REPO / "locabench/aggregate_server.py"), "--children", str(tmp_path / "c.json"), "--state",
                            str(tmp_path / "s.json"), "--paged-read", *extra], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert r.returncode and "--paged-read needs --proxy-budget" in r.stderr


def test_conditions(run_loca):  # noqa: F811
    assert run_loca.server_flags("codex-shipped+proxy3p+pagedread-loca") == P3P + ON
    assert run_loca.server_flags("codex-shipped+proxy3p+findable-loca+ledger2-loca+pagedread-loca") == ALL + ON
    assert run_loca.server_flags("codex-shipped+proxy+pagedread-loca") == P3P[:2] + ON
    assert run_loca.server_flags("codex-shipped+proxy2+pagedread-loca") == P3P[:3] + ON
    for c in ["pagedread-loca", "ledger2-loca+pagedread-loca", "findable-loca+ledger2-loca+pagedread-loca", "jsonsafe", "jsonsafe-loca", "proxy3p+jsonsafe-loca", "pagedread", "proxy+pagedread-loca+pagedread-loca"]:
        with pytest.raises(SystemExit):
            run_loca.server_flags(f"codex-shipped+{c}")
    with pytest.raises(SystemExit):
        server_args("codex-shipped+proxy3p+pagedread-loca")  # the EHR runner
    cond = "codex-shipped+proxy3p+pagedread-loca"
    assert run_loca.prompt_for("x", Path("/w"), cond) == run_loca.prompt_for("x", Path("/w"), "codex-shipped")
    base = ["", "+proxy", "+proxy2", "+proxy3", "+proxy3p", "+ledger2-loca", "+proxy+ledger2-loca", "+proxy3p+findable-loca",
            "+proxy3p+ledger2-loca", "+proxy3p+findable-loca+ledger2-loca"]
    conds = [f"codex-shipped{v}" for v in base + [v + "+pagedread-loca" for v in base if "proxy" in v]]
    ids = [run_loca.run_task_id("T", "8k", 0, c) for c in conds]
    assert len({run_loca.job_id("8k", 0, {"name": "T"}, c).lower() for c in conds}) == len(conds)
    for i in ids:
        if "pagedread" in i:
            assert not any(j != i and (j.startswith(i) or i.startswith(j)) for j in ids)


def test_preview_has_no_empty_list_to_mistake_for_the_data():
    from ehr.output_proxy import OutputProxy
    from locabench.paged_read import PagedRead
    p = type("P", (PagedRead, OutputProxy), {})(8000, v2=True)
    p.wrap(json.dumps([{"id": i, "s": "x" * 40} for i in range(600)], indent=1), "t", {})
    assert p.note and '"other_values"' not in p.note
