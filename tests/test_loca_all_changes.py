"""LOCA versions of findable and ledger2 (locabench/extras.py), through the real aggregate server with fake stdio MCP
child servers. No data, keys, network or LOCA install."""

import importlib
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

from headtohead.run import server_args, split_condition
from locabench.extras import ActionLog, LocaProxy, note_for, failed as failed_result, items, kind, same, vocabulary

REPO = Path(__file__).resolve().parent.parent
COND = "codex-shipped+proxy3p+findable-loca+ledger2-loca"
P3P = ["--proxy-budget", "8000", "--proxy-v2", "--proxy-search", "concept", "--proxy-synonyms", "--proxy-patient-labels"]
ALL = P3P + ["--findable-loca", "--action-log", "--action-push", "--action-finish"]
MEDICAL = ("patient", "ehr", "chart", "clinician", "drug", "medication", "allerg", "penicillin", "encounter")


def failed(text, is_error):
    return failed_result({"content": [{"type": "text", "text": text}], "isError": is_error})


# A child whose reply is the call's own "reply" argument (or "done"), with isError from "bad". argv: JSON tool list.
CHILD = r'''
import json, sys
tools = json.loads(sys.argv[1])
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    if m["method"] == "tools/list": r = {"tools": tools}
    elif m["method"] == "tools/call":
        a = m["params"]["arguments"]
        if a.get("rpc_error"):
            print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "error": {"message": "boom"}}), flush=True); continue
        text = a.get("reply", "done") * int(a.get("times", 1))
        if a.get("die"): sys.exit(1)
        r = {"content": [{"type": "text", "text": t} for t in a.get("blocks", [text])], "isError": bool(a.get("bad"))}
        if "structured" in a: r["structuredContent"] = a["structured"]
    else: r = {}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''
SERVERS = {"shop": ["shop_orders_create", "shop_orders_update", "shop_orders_get", "list_products", "run_report"],
           "files": ["write_file", "read_text_file"], "claim_done": ["claim_done"]}


def spec(name, **annotations):
    return {"name": name, "description": name, "inputSchema": {"type": "object"},
            **({"annotations": annotations} if annotations else {})}


class Server:
    def __init__(self, tmp, flags, servers=None):
        self.state = tmp / "state.json"
        cfg = {}
        for n, ts in (servers or SERVERS).items():
            extra = {"cwd": ts["cwd"]} if isinstance(ts, dict) else {}
            ts = ts["tools"] if isinstance(ts, dict) else ts
            cfg[n] = {"command": sys.executable, "args": ["-c", CHILD, json.dumps([t if isinstance(t, dict) else spec(t) for t in ts])], **extra}
        (tmp / "children.json").write_text(json.dumps({"mcpServers": cfg}))
        self.p = subprocess.Popen([sys.executable, str(REPO / "locabench/aggregate_server.py"), "--children",
                                   str(tmp / "children.json"), "--state", str(self.state), *flags],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.n = 0

    def rpc(self, method, params=None):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())["result"]

    def tools(self):
        return {t["name"]: t for t in self.rpc("tools/list")["tools"]}

    def blocks(self, name, **args):
        return [c["text"] for c in self.rpc("tools/call", {"name": name, "arguments": args})["content"]]

    def __call__(self, name, **args):
        return "\n\n".join(self.blocks(name, **args))

    def log(self):
        return json.loads(self.state.read_text())["action_log"]["entries"]

    def logs(self, name, **args):
        """Whether this call is added to the log."""
        before = len(self.log()) if self.state.exists() else 0
        self(name, **args)
        return len(self.log()) > before

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)
        self.p.stdout.close()


@pytest.fixture
def start(tmp_path):
    made = []

    def make(flags, servers=None):
        made.append(Server(tmp_path, flags, servers))
        return made[-1]
    yield make
    for s in made:
        if s.p.poll() is None:
            s.close()


def long_text(n=2000):
    return "\n".join(f"line {i} " + "x" * 40 for i in range(n))


# ---------------------------------------------------------------- rules
def test_reads_writes_and_unknown_calls():
    def k(server, name, **hints):
        return kind(server, spec(name, **hints))

    for s, n in [("canvas", "canvas_create_quiz"), ("shop", "shop_orders_batch_update"), ("g", "storage_upload_file"),
                 ("email", "send_email"), ("x", "moveFile"), ("log", "logging_write_log"), ("x", "createItem")]:
        assert k(s, n) == "write", n
    for s, n in [("canvas", "canvas_get_quiz"), ("shop", "orders_list"), ("x", "readFile"), ("x", "get_update_history"),
                 ("x", "data_set_list"), ("x", "list_created")]:
        assert k(s, n) == "read", n
    for n in ["python_execute", "run_command", "run_query", "export_emails", "login", "wait", ""]:
        assert k("srv", n) == "unknown", n
    assert k("create", "create_thing") == "unknown"  # the server's own name is not a verb
    assert k("x", "create_thing", readOnlyHint=True) == "read" and k("x", "frobnicate", readOnlyHint=False) == "write"
    assert k("x", "create_thing", readOnlyHint=None) == "write"
    assert k("claim_done", "claim_done") == "finish"


def test_failed_results():
    for t in ["Error: no", "error creating event", "Failed to rename", "Quiz not found: 5 in course 1", '{"error": "x"}',
              '{"success": false}', '{"status": "failed"}', "{'success': False}", "[ERROR] x", "Query execution failed: x",
              '{"updated": [{"id": 1}, {"id": 2, "error": {"code": 404}}]}', "Traceback (most recent call last)"]:
        assert failed(t, False), t
    for t in ["done", "", '{"id": 5, "error": null}', '{"success": true}', "Successfully wrote to /x/failed_students.csv",
              "Successfully wrote to /x/invalid.csv", "5", "[]"]:
        assert not failed(t, False), t
    assert failed("done", True) and failed('{"status": "error"}', False)


def test_same_item():
    w = items("shop", "orders_update", {"id": 5, "status": "done"})
    assert same(items("shop", "orders_get", {"orderId": "5"}), w)
    assert not same(items("shop", "products_get", {"id": 5}), w)  # another kind of thing with the same number
    assert not same(items("mail", "orders_get", {"id": 5}), w)  # another server
    assert not same(items("shop", "orders_list", {"page": 5}), w)  # names nothing
    made = items("canvas", "create_quiz", {"course_id": 1, "title": "x"}, '{"id": 9}')
    assert same(items("canvas", "get_quiz", {"course_id": 1, "quiz_id": 9}), made)
    assert same(items("canvas", "list_quizzes", {"course_id": 1}), made, same_noun=True)
    assert not same(items("canvas", "get_course", {"course_id": 1}), made)
    assert not same(items("canvas", "get_quiz", {"course_id": 1, "quiz_id": 8}), made)
    assert same(items("email", "read_email", {"email_id": "3"}), items("email", "delete_emails", {"email_ids": [2, 3]}))
    abs_w = items("excel", "write_data", {"filepath": "/w/a/../b.xlsx", "data": [[1]]})
    assert same(items("files", "read_file", {"path": "/w/b.xlsx"}), abs_w)
    assert not same(items("files", "read_file", {"path": "b.xlsx"}), items("excel", "write_data", {"filepath": "b.xlsx"}))


def test_note_ceiling():
    for n in (0, 5000, 7800, 7900, 7999, 8000, 9000):
        note = note_for("x" * n, "[" + "n" * 1198 + "]", 8000)
        assert n + len(note) <= max(8000, n) and (not note or note.endswith("]"))
    assert note_for("x", "", 8000) == ""


# ---------------------------------------------------------------- off
def test_off_tools_outputs_and_state_unchanged(start, tmp_path):
    s = start(P3P)
    t = s.tools()
    assert list(t) == [f"{n}_{x}" for n, xs in SERVERS.items() for x in xs] + ["search_output", "read_output", "list_outputs"]
    from ehr.output_proxy import OutputProxy
    px = OutputProxy(8000, v2=True, search="concept", synonyms=True, patient_labels=True)
    assert [t[n]["description"] for n, *_ in px.tool_specs()] == [d for _, d, *_ in px.tool_specs()]
    for name, args in [("shop_shop_orders_update", {"id": 5}), ("shop_shop_orders_get", {"id": 5}),
                       ("files_read_text_file", {"path": "/a", "reply": long_text()}), ("claim_done_claim_done", {})]:
        assert s(name, **args) == px.wrap(args.get("reply", "done"), name, args)
        assert s.state.read_text() == json.dumps({"stored_outputs": px.store, "stored_meta": px.meta})
    assert s("list_my_actions") == "Error: unknown tool list_my_actions"
    s.close()
    s = start([])  # no proxy either: no state file at all
    s.state.unlink()
    assert s("shop_shop_orders_get", id=5, reply=long_text()) == long_text() and not s.state.exists()


# ---------------------------------------------------------------- log, push, finish
def test_log_push_and_finish(start):
    s = start(ALL)
    assert "0 recorded" in s("list_my_actions")
    assert s("shop_shop_orders_get", id=5) == "done"
    s("shop_shop_orders_update", id=5, note="n" * 5000)
    s("shop_run_report", id=5)  # unknown: not logged, no note
    for bad in ({"reply": "Error: no"}, {"bad": True}, {"reply": '{"success": false}'}, {"rpc_error": 1}):
        s("shop_shop_orders_update", id=6, **bad)
    log = s("list_my_actions")
    assert "recorded by the server: 1." in log and "#3 shop_shop_orders_update(id=5, note=nnn" in log
    assert "(5000 chars)" in log and len(log) < 800
    out = s("shop_shop_orders_get", id=5)
    assert out.startswith("done\n\n[Server record, automatic: your earlier calls to tools that can change things, which returned no error, and that used the same ID or path: #3 shop_")
    assert s("shop_shop_orders_get", id=6) == "done" and s("shop_list_products", page=5) == "done"
    assert "Server record" not in s("shop_shop_orders_get", id=5, reply="Error: no")
    assert "Server record" not in json.dumps(json.loads(s.state.read_text())["stored_outputs"])
    assert "Server record" not in s("claim_done_claim_done", bad=True)  # a failed claim_done does not use it up
    fin = s("claim_done_claim_done")
    assert fin.startswith("done\n\n[Server record, automatic: 1 calls to tools that can change things, which "
                          "returned no error, in this session: shop_shop_orders_update x1. Newest: #3 ") and fin.endswith("look like errors.]")
    assert s("claim_done_claim_done") == "done"  # shown once
    assert "recorded by the server: 1." in s("list_my_actions", query="update")
    assert "0 recorded" in s("list_my_actions", query="zzz") and s("list_my_actions", offset="x").startswith("Error")


def test_each_option_alone(start):
    s = start(["--action-log"])  # log only, no proxy
    s("shop_shop_orders_update", id=5)
    assert s("shop_shop_orders_get", id=5) == "done" and s("claim_done_claim_done") == "done"
    assert set(json.loads(s.state.read_text())) == {"action_log"} and "#1 shop" in s("list_my_actions")
    s.close()
    s.state.unlink()
    s = start(["--action-push"])
    s("shop_shop_orders_update", id=5)
    assert "Server record" in s("shop_shop_orders_get", id=5) and s("claim_done_claim_done") == "done"
    s.close()
    s.state.unlink()
    s = start(["--action-finish"])
    assert s("claim_done_claim_done") == "done"  # nothing logged yet
    s("shop_shop_orders_update", id=5)
    assert "1 calls to" in s("claim_done_claim_done") and s("claim_done_claim_done") == "done"


@pytest.mark.parametrize("flags", [ALL, P3P + ["--action-push", "--action-finish"], ["--action-push", "--action-finish"]])
def test_budget_ceiling(start, flags):
    s = start(flags)
    for i in range(60):
        s("shop_shop_orders_update", id=5, **{f"arg{j}_{i}": "v" * 3000 for j in range(6)})
    for reply, times in [("a", 100), ("b", 6000), ("c", 7900), ("d", 8000), (long_text(), 1),
                         ("short\n" * 30 + ("e" * 700 + "\n") * 40, 1), ("f" * 7000 + "\n" + "g" * 7000, 1)]:
        out = "".join(s.blocks("shop_shop_orders_get", id=5, reply=reply, times=times))
        assert len(out) <= 8000 or ("--proxy-v2" not in flags and out == reply * times), (reply[:5], len(out))
    assert "Server record" in s("shop_shop_orders_get", id=5, reply=long_text() if "--proxy-v2" in flags else "ok")
    one_line = s("shop_shop_orders_get", id=5, reply="h", times=20000)  # whole lines only: the proxy shows it as before
    assert "Server record" not in one_line and one_line.startswith("h" * 20000)
    fin = "".join(s.blocks("claim_done_claim_done", reply="z", times=7000))
    assert len(fin) <= 8000 and "60 calls to" in fin
    page, seen = s("list_my_actions"), 0
    while True:
        assert len(page) <= 8000
        seen += page.count("\n#")
        if "Call list_my_actions with offset=" not in page:
            break
        page = s("list_my_actions", offset=int(page.split("offset=")[1].split()[0]))
    assert seen == 60


def test_log_survives_restarts(start):
    s = start(ALL)
    s("shop_shop_orders_update", id=5)
    s("files_read_text_file", path="/a", reply=long_text())
    s.p.kill()  # no clean shutdown
    s.p.wait()
    s = start(ALL)
    assert "#1 shop_shop_orders_update(id=5)" in s("shop_shop_orders_get", id=5)
    assert "line 1999" in s("read_output", handle="OUT-2", offset=1999)
    assert "1 calls to " in s("claim_done_claim_done")
    s.close()
    s = start(ALL)
    assert s("claim_done_claim_done") == "done"
    s("shop_shop_orders_update", id=7)
    assert "#7 shop_shop_orders_update(id=7)" in s("list_my_actions")  # call numbers continue


def test_tool_name_collisions(start):
    servers = {"list": ["my_actions"], "a": ["b_update_item"], "a_b": [spec("update_item", readOnlyHint=True)], **SERVERS}
    s = start(ALL, servers)
    names = list(s.tools())
    assert names.count("list_my_actions") == 1 and "loca_list_my_actions" in names
    assert s("list_my_actions", reply="the task's own tool") == "the task's own tool"
    s("a_b_update_item", item_id=1)  # two servers give this name: the call and its kind come from the same (last) one
    assert "0 recorded" in s("loca_list_my_actions")
    for i in range(6):
        s("shop_shop_orders_update", id=5)
    assert "2 older in loca_list_my_actions" in s("shop_shop_orders_get", id=5)


# ---------------------------------------------------------------- findable
@pytest.mark.parametrize("search", ["literal", "concept"])
def test_findable_text(start, search):
    flags = ["--proxy-budget", "8000", "--proxy-v2", "--proxy-search", search, "--findable-loca", "--action-log"]
    t = start(flags).tools()
    for n in ("search_output", "read_output", "list_outputs", "list_my_actions"):
        d = t[n]["description"]
        assert all(w in d for w in ("shop", "order", "product", "files", "file")) and "claim" not in d
        assert not any(w in d.lower() for w in MEDICAL), d
    from ehr.output_proxy import OutputProxy
    plain = OutputProxy(8000, v2=True, search=search).tool_specs()
    assert [(n, p) for n, _, p, _ in plain] == [(n, t[n]["inputSchema"]["properties"]) for n, *_ in plain]


def test_findable_note(start):
    s = start(ALL)
    out = s("files_read_text_file", path="/a", reply=long_text())
    note = out[out.index("[Output stored as"):]
    end = int(note.split("lines 0 to ")[1].split()[0])
    assert f"line {end} " in out and f"line {end + 1} " not in out
    assert f"lines {end + 1} to 1999 are hidden" in note and "the loca server's search_output" in note and "read_output (handle OUT-1" in note
    assert not any(w in note.lower() for w in MEDICAL)
    assert s("read_output", handle="OUT-1", offset=end + 1, limit=1).splitlines()[-2].startswith(f"line {end + 1} ")


def test_findable_note_on_one_long_line_says_nothing_is_hidden():
    out = LocaProxy(8000, v2=True).wrap("h" * 20000, "t", {})
    assert out.startswith("h" * 20000) and "All lines are shown" in out and "hidden" not in out


def test_vocabulary_is_capped_and_covers_every_server():
    tools = [(f"srv{i}", spec(f"get_{chr(97 + i)}thing{'abcdefgh'[j]}word")) for i in range(8) for j in range(8)]
    v = vocabulary(tools)
    assert len(v) <= 900 and all(f"srv{i}" in v for i in range(8))
    assert vocabulary([]) == "the connected servers" and ActionLog().spec()["name"] == "list_my_actions"


# ---------------------------------------------------------------- review fixes
MANY = {"shop": ["orders_create", "orders_update", "orders_get", "orders_batch_update", "customers_get", "list_orders"],
        "lms": ["create_quiz", "update_quiz", "get_course", "list_quizzes", "get_quiz", "update_course"],
        "files": ["write_file", "read_file", "copy_file", "move_file", "upload_file", "merge_files", "edit_file"],
        "sheets": ["update_cells", "get_sheet_data", "copy_range"], "mail": ["send_email"],
        "db": ["run_query", "run_report", "extract_pages", "export_table", "download_file"],
        "claim_done": ["claim_done"]}


def noted(s, name, **args):
    return "Server record" in s(name, **args)


def test_notes_are_a_second_item_and_json_still_parses(start):
    s, data = start(ALL, MANY), json.dumps({"id": 5, "total": 3})
    s("shop_orders_update", id=5)
    out = s.blocks("shop_orders_get", id=5, reply=data)
    assert json.loads(out[0]) == {"id": 5, "total": 3} and out[0] == data
    assert len(out) == 2 and out[1].startswith("[Server record, automatic: ")
    big = s.blocks("shop_orders_get", id=5, reply=long_text())
    assert big[0] == LocaProxy(8000, v2=True, search="concept", patient_labels=True).wrap(long_text(), "shop_orders_get", {}).replace(
        "OUT-1", "OUT-3").replace("(orders_get", "(shop_orders_get") and len(big) == 2
    assert sum(map(len, big)) <= 8000
    fin = s.blocks("claim_done_claim_done")
    assert fin[0] == "done" and len(fin) == 2 and s.blocks("claim_done_claim_done") == ["done"]
    assert len(s.blocks("files_read_file", path="/nothing")) == 1


def test_log_lines_keep_the_file_name(start):
    s = start(ALL, MANY)
    s("files_write_file", path="/Users/someone/work/jobs/" + "deep/" * 40 + "final_report.xlsx", content="c" * 3000 + " THE END")
    line = s.log()[0]["text"]
    assert "final_report.xlsx" in line and "THE END" in line and "/Users" in line and len(line) <= 240


@pytest.mark.parametrize("offset", [float("inf"), float("-inf"), float("nan"), 1e300, "x", [1], {}])
def test_odd_offsets_do_not_stop_the_server(start, offset):
    s = start(ALL, MANY)
    s("shop_orders_update", id=5)
    s("list_my_actions", offset=offset)
    s("read_output", handle="OUT-1", offset=offset)
    assert "#1 shop_orders_update" in s("list_my_actions")


@pytest.mark.parametrize("damaged", [None, [], "x", {"entries": None}, {"entries": [1]}, {"entries": [{"call": 1}]},
                                     {"calls": "7", "entries": []}, {"calls": float("inf")}, {"entries": [
                                         {"call": 1, "tool": "t", "text": "x", "items": [["a"]]}]}])
def test_damaged_log_is_empty_but_the_proxy_store_stays(start, tmp_path, damaged):
    (tmp_path / "state.json").write_text(json.dumps({"stored_outputs": {"OUT-1": "kept"}, "stored_meta": {}, "action_log": damaged}))
    s = start(ALL, MANY)
    s("shop_orders_get", id=5)
    assert "kept" in s("read_output", handle="OUT-1")
    s("shop_orders_update", id=5)
    assert len(s.log()) == 1 and noted(s, "shop_orders_get", id=5)


def test_huge_id_lists_are_quick():
    import time
    t = time.time()
    got = items("mail", "delete_emails", {"email_ids": list(range(200_000))})
    assert len(got) == 50 and time.time() - t < 1


def test_one_dead_child_does_not_stop_the_others(start):
    s = start(ALL, MANY)
    for _ in range(3):
        assert s("mail_send_email", die=1).startswith("Error")
    assert s("shop_orders_get", id=5) == "done" and s.log() == []


def test_note_never_exceeds_where_the_plain_proxy_does_not():
    import random
    from ehr.output_proxy import OutputProxy
    rng = random.Random(7)
    for i in range(1500):
        if i % 2:
            lines = ["a" * rng.randint(7600, 7720)] + ["b" * rng.randint(100, 9000) for _ in range(rng.randint(1, 2000 if i % 50 == 1 else 6))]
        else:
            lines = ["c" * rng.choice([0, 5, 60, 700, 3000, 7900]) for _ in range(rng.randint(2, 60))]
        text, args = "\n".join(lines), {"x": 1}
        opts = {"v2": bool(i % 3), "patient_labels": bool(i % 3)}
        tool = "server_" + "t" * rng.choice([3, 60])
        plain = OutputProxy(8000, **opts).wrap(text, tool, args)
        mine = LocaProxy(8000, **opts).wrap(text, tool, args)
        assert len(mine) <= max(8000, len(plain)) and (len(plain) > 8000 or len(mine) <= 8000), (i, len(plain), len(mine))


def test_wording_claims_no_more_than_is_known(start):
    s = start(ALL, MANY)
    texts = [s.tools()["list_my_actions"]["description"], s("list_my_actions")]
    assert "0 recorded; this log may be incomplete" in texts[1]
    assert s("claim_done_claim_done") == "done"  # nothing logged: no note
    for _ in range(6):
        s("shop_orders_update", id=5)
    texts += [s("shop_orders_get", id=5), s("claim_done_claim_done"), s("list_my_actions")]
    for t in texts:
        low = t.lower()
        assert not any(w in low for w in ("successful", "every ", "same item", "all of them", "partly")), t
    for t in texts[:1] + texts[2:]:
        assert "tools that can change things, which returned no error" in t
    assert "that used the same ID or path" in texts[2]
    for t in (texts[0], texts[3], texts[4]):
        assert "may be incomplete" in t and all(w in t for w in ("code", "terminal", "database", "export", "download", "look like errors"))


def test_dry_run_extract_export_and_sql(start):
    s = start(ALL, MANY)
    assert s.logs("shop_orders_update", id=5) and s.logs("shop_orders_update", id=5, dry_run=False)
    assert not s.logs("shop_orders_update", id=5, dry_run=True) and not s.logs("shop_orders_update", id=5, dryRun="true")
    for t in ("db_extract_pages", "db_export_table", "db_download_file"):
        assert not s.logs(t, path="/in.pdf") and not s.logs(t, path="/in.pdf", output_format="csv")
        for k in ("output_path", "destination", "savePath", "output_file"):
            assert s.logs(t, path="/in.pdf", **{k: "/out.pdf"}), (t, k)
    for q in ("INSERT INTO t VALUES (1)", "  -- note\n/* select */ update t set a=1", "\n# x\nDELETE FROM t", "MERGE t", "create table x",
              "Alter table t", "DROP TABLE t", "truncate t"):
        assert s.logs("db_run_query", query=q) and s.logs("db_run_query", sql=q), q
    for q in ("SELECT * FROM t -- insert", "with x as (select 1) select 1", "", "-- insert", "/* unclosed", "inserted", "/*" * 50000):
        assert not s.logs("db_run_query", query=q), q[:20]
    assert not s.logs("db_run_query", query="INSERT x", dry_run=True) and not s.logs("db_run_report", text="INSERT x")


def test_failures_seen_in_each_block(start):
    s = start(ALL, MANY)

    def ok(**a):
        return s.logs("shop_orders_update", id=5, **a)

    for a in [{"blocks": ["done", "Error: no"]}, {"blocks": ['{"a": 1}', '{"error": "x"}']}, {"structured": {"success": False}},
              {"reply": '{"message": "Order not found"}'}, {"reply": '{"result": "Error: no"}'}, {"reply": '{"detail": "Invalid id"}'},
              {"reply": "Request timed out after 30s"}, {"reply": "TimeoutError"}, {"reply": "HTTP 404"}, {"reply": "HTTP/1.1 503 x"},
              {"reply": "500 Internal Server Error"}, {"reply": "401 Unauthorized"}, {"reply": "503 Service Unavailable"}, {"reply": "Request refused with status code 429"}, {"reply": '{"code": 404}'},
              {"reply": '{"status": 500}'}, {"reply": '{"statusCode": 422}'}, {"reply": '{"status": "failed"}'},
              {"reply": '[{"success": false}]'}]:
        assert not ok(**a), a
    for a in [{"reply": "Saved.\nError: is the first word of the second line"}, {"reply": '{"id": 5, "status": "failed"}'},
              {"reply": '{"order_id": 5, "status": "failed", "total": 1}'}, {"reply": '{"id": 5, "code": 450}'},
              {"reply": "```diff\nIndex: a\n-Error: cannot\n+not found\n```"}, {"reply": "--- a/error: not found.txt\n+++ b\n"},
              {"reply": "450 rows written"}, {"reply": '{"message": "Saved"}'}, {"reply": '{"code": 200, "status": 201}'},
              {"reply": '{"id": 5, "items": [{"id": 1, "status": "failed"}]}'}, {"reply": '{"note": "Error: cannot"}'}]:
        assert ok(**a), a


def test_sources_sheets_parents_and_paths(start, tmp_path):
    s = start(ALL, MANY)
    s("files_copy_file", source="/d/a.txt", destination="/d/b.txt")
    assert not noted(s, "files_read_file", path="/d/a.txt") and noted(s, "files_read_file", path="/d/b.txt")
    s("files_upload_file", local_path="/d/u.txt", destination_path="/r/u.txt")
    assert not noted(s, "files_read_file", path="/d/u.txt") and noted(s, "files_read_file", path="/r/u.txt")
    s("files_merge_files", paths=["/d/m1", "/d/m2"], output_path="/d/m3")
    assert not noted(s, "files_read_file", path="/d/m1") and noted(s, "files_read_file", path="/d/m3")
    s("files_move_file", source="/d/o.txt", destination="/d/n.txt")
    assert noted(s, "files_read_file", path="/d/o.txt") and noted(s, "files_read_file", path="/d/n.txt")
    s("sheets_update_cells", spreadsheet_id="S", sheet="One")
    assert noted(s, "sheets_get_sheet_data", spreadsheet_id="S", sheet="One") and noted(s, "sheets_get_sheet_data", spreadsheet_id="S")
    assert not noted(s, "sheets_get_sheet_data", spreadsheet_id="S", sheet="Two")
    s("sheets_update_cells", filepath="/d/x.xlsx", sheet_name="One")
    assert noted(s, "files_read_file", path="/d/x.xlsx") and not noted(s, "sheets_get_sheet_data", filepath="/d/x.xlsx", sheet_name="Two")
    s("sheets_copy_range", filepath="/d/y.xlsx", source="A1:B2", destination="C3")
    assert noted(s, "files_read_file", path="/d/y.xlsx") and not noted(s, "files_read_file", path="C3")
    assert items("sheets", "copy_range", {"source": "A1:B2", "destination": "Sheet1!C3"}) == []
    s("lms_create_quiz", course_id=1, reply='{"id": 9}')
    assert not noted(s, "lms_get_course", course_id=1) and noted(s, "lms_list_quizzes", course_id=1)
    assert noted(s, "lms_get_quiz", course_id=1, quiz_id=9) and not noted(s, "lms_get_quiz", course_id=1, quiz_id=8)
    s("lms_update_course", course_id=2, course_name="New", teacher_id=4)
    assert noted(s, "lms_get_course", course_id=2)
    s("shop_orders_batch_update", update=[{"id": 31, "line_items": [{"id": 77}]}], deep={"a": {"customer_id": 5}})
    assert noted(s, "shop_orders_get", id=31) and not noted(s, "shop_orders_get", id=77)
    assert not noted(s, "shop_customers_get", customer_id=5)  # a more specific ID of another kind is there


def test_relative_paths_use_the_childs_folder(tmp_path, start):
    (tmp_path / "ws").mkdir()
    s = start(ALL, {"files": {"cwd": str(tmp_path / "ws"), "tools": ["write_file", "read_file"]}, "other": ["read_file"]})
    s("files_write_file", path="a.txt")
    assert noted(s, "files_read_file", path=str(tmp_path / "ws/a.txt")) and noted(s, "other_read_file", path=str(tmp_path / "ws/a.txt"))
    assert not noted(s, "other_read_file", path="a.txt")


# ---------------------------------------------------------------- conditions
@pytest.fixture
def run_loca(monkeypatch):
    stub = types.ModuleType("inference.run_claude_agent")
    stub.dynamic_import_class = stub.setup_mcp_servers = None
    monkeypatch.setattr(sys, "path", list(sys.path))
    for n, m in [("inference", types.ModuleType("inference")), ("inference.run_claude_agent", stub),
                 ("claude_agent_sdk", types.ModuleType("x")), ("claude_agent_sdk.types", types.ModuleType("x"))]:
        monkeypatch.setitem(sys.modules, n, m)
    monkeypatch.delitem(sys.modules, "locabench.run_loca", raising=False)
    yield importlib.import_module("locabench.run_loca")
    sys.modules.pop("locabench.run_loca", None)


def test_conditions(run_loca):
    assert split_condition(COND) == ("codex-shipped", "proxy3p+findable-loca+ledger2-loca")
    assert run_loca.server_flags(COND) == ALL
    old = {"codex-shipped": [], "codex-shipped+proxy": P3P[:2],
           "codex-shipped+proxy2": P3P[:3], "codex-shipped+proxy3": P3P[:6], "codex-shipped+proxy3p": P3P}
    for c, flags in old.items():
        assert run_loca.server_flags(c) == flags
    for v in ["findable", "ledger2", "ledger", "proxy2-bm25", "nonsense", "findable-loca", "proxy3p+findable", "proxy+proxy"]:
        with pytest.raises(SystemExit):
            run_loca.server_flags(f"codex-shipped+{v}")
    for v in ["findable-loca", "ledger2-loca", "proxy3p+findable-loca+ledger2-loca"]:
        with pytest.raises(SystemExit):
            server_args(f"codex-shipped+{v}")  # the EHR runner
    p = Path("/w")
    assert run_loca.prompt_for("do it", p, COND) == run_loca.prompt_for("do it", p, "codex-shipped")


def test_bad_condition_stops_before_any_run(run_loca, monkeypatch, tmp_path):
    monkeypatch.setattr(run_loca, "run_job", lambda *a: pytest.fail("ran"))
    monkeypatch.setattr(sys, "argv", ["x", "--harnesses", "codex-shipped", "codex-shipped+ledger2", "--out", str(tmp_path / "o")])
    with pytest.raises(SystemExit, match="ledger2"):
        run_loca.main()
    assert not (tmp_path / "o").exists()


def test_job_folders_and_run_folders_do_not_collide(run_loca, tmp_path):
    vs = ["", "+proxy", "+proxy2", "+proxy3", "+proxy3p", "+ledger2-loca", "+proxy+ledger2-loca", "+proxy3p+findable-loca",
          "+proxy3p+ledger2-loca", "+proxy3p+findable-loca+ledger2-loca"]
    conds = [f"codex-shipped{v}" for v in vs]
    assert len({run_loca.job_id("8k", 0, {"name": "T"}, c).lower() for c in conds}) == len(conds)
    ids = [run_loca.run_task_id("T", "8k", 0, c) for c in conds]
    assert ids[0] == "loca-T-8k-0-codex-shipped".replace("-0-", "-s0-") and ids[4] == "loca-T-8k-s0-codex-shipped-proxy3p"
    for i in ids[5:]:  # find_run_dir looks folders up by prefix
        assert not any(j != i and (j.startswith(i) or i.startswith(j)) for j in ids)
