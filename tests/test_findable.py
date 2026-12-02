"""--proxy-findable: tool descriptions that keyword tool lookups find, and the offline lookup check.
No data, keys or network."""

import json

import pytest

from ehr.env import EHREnv
from ehr.ledger import LEDGER_TOOL_SPECS, ActionLedger
from ehr.mcp_server import build_parser, call_tool, tool_list
from ehr.output_proxy import PROXY_TOOL_SPECS, SEARCH_METHODS, OutputProxy, proxy_tool_specs
from headtohead.calls import codex_tools, compile_filter, lookup_returns, tools_for
from tests.test_ehr import build
from tests.test_headtohead import args_for, make_task
from tests.test_ledger import AMOX
from tests.test_proxy import allergy_patient

# Real lookups production Codex made on Dec 1 (rollouts under ~/ours-work/runs/*codex-shipped*). The first three came
# after a compaction in marathon-L4-000 (ledger_l4_long16, 11 of 16) and missed search_output.
NARROW = [
    'text(ALL_TOOLS.filter(x=>/ehr/i.test(x.name) && /allerg|patient|encounter|medication|order|note/i.test('
    'x.description+" "+x.name)));',
    'text(ALL_TOOLS.filter(x=>/ehr/i.test(x.name)&&/inbox|message|cancel/i.test(x.name+" "+x.description)));',
    'text(ALL_TOOLS.filter(x=>/ehr/i.test(x.name)&&/lab|medication|cancel_action|message|finish/i.test('
    'x.name+" "+x.description)));',
]
BY_NAME = [  # look for specific tools by name: no description can make these return search_output
    'const xs = ALL_TOOLS.filter(x => /ehr.*(schedule_appointment|finish)/i.test(x.name)); text(xs);',
    'text(ALL_TOOLS.filter(x=>/ehr__get_(labs|encounters)|schedule_appointment|finish/.test(x.name)));',
]
BROAD = [
    'const xs = ALL_TOOLS.filter(x => /ehr/i.test(x.name+" "+x.description));\ntext(xs);',
    'text(ALL_TOOLS.filter(x=>x.name.startsWith("mcp__ehr__")).map(x=>x.name));',
    'const t=ALL_TOOLS.filter(x=>x.name.includes("ehr")); text(t);',
]
PROXY_LEDGER = ["--task", "t", "--state", "s", "--proxy-budget", "8000", "--ledger"]


def names(tools):
    return {t["name"]: t for t in tools}


def test_off_by_default_specs_and_note_unchanged():
    task = build("distance", 4)
    assert proxy_tool_specs() is PROXY_TOOL_SPECS
    assert OutputProxy(8000).tool_specs() == PROXY_TOOL_SPECS
    assert tool_list(task, OutputProxy(8000), True) == tool_list(task, OutputProxy(8000), True, False)
    assert tool_list(task, OutputProxy(8000), True)[-1]["description"] == LEDGER_TOOL_SPECS[0][1]
    long = "\n".join(f"line {i} " + "x" * 40 for i in range(500))
    assert OutputProxy(8000).wrap(long) == OutputProxy(8000, findable=False).wrap(long)
    assert "Use search_output with handle OUT-1 to find specific text" in OutputProxy(8000).wrap(long)
    ns = build_parser().parse_args(["--task", "t", "--state", "s"])
    assert ns.proxy_findable is False


@pytest.mark.parametrize("v2", [False, True])
@pytest.mark.parametrize("method", SEARCH_METHODS)
def test_findable_keeps_names_and_arguments(v2, method):
    plain = proxy_tool_specs(v2, method, method == "bm25")
    found = proxy_tool_specs(v2, method, method == "bm25", findable=True)
    assert [(n, p, r) for n, _, p, r in plain] == [(n, p, r) for n, _, p, r in found]
    for (n, d, *_), (_, fd, *_) in zip(plain, found):
        assert d != fd
        for word in ("patient", "chart", "encounter", "note", "allerg", "medication", "lab", "order", "message",
                     "history", "EHR"):
            assert word in fd, (n, word)
    if v2 and method == "bm25":  # the method-specific part is kept
        assert "BM25" in found[0][1] and "penicillin also finds PCN" in found[0][1]


def test_findable_ledger_description():
    task = build("distance", 4)
    plain, found = names(tool_list(task, None, True)), names(tool_list(task, None, True, True))
    assert plain["list_my_actions"]["inputSchema"] == found["list_my_actions"]["inputSchema"]
    d = found["list_my_actions"]["description"]
    assert all(w in d for w in ("patient", "encounter", "note", "allerg", "medication", "lab", "order", "message"))
    assert plain["get_encounters"] == found["get_encounters"]  # EHR tools themselves untouched


@pytest.mark.parametrize("v2", [False, True])
def test_findable_note_names_hidden_lines_and_tools_and_gap_still_parses(v2):
    task = build("distance", 4)
    pid = allergy_patient(task)
    env, px = EHREnv(task), OutputProxy(8000, v2=v2, findable=True)
    lg = ActionLedger(gap=True)
    out = call_tool(env, px, "get_encounters", {"patient_id": pid}, lg)
    assert len(out) <= 8000
    assert "are shown; lines " in out and "are hidden" in out and "EHR server's search_output" in out
    assert "read_output (handle OUT-" in out
    assert "penicillin" in call_tool(env, px, "search_output", {"handle": "OUT-1", "query": "penicillin"}, lg).lower()
    env2, px2 = EHREnv(task), OutputProxy(8000, v2=v2, findable=True)
    lg2 = ActionLedger(gap=True)
    call_tool(env2, px2, "get_encounters", {"patient_id": pid}, lg2)
    order = call_tool(env2, px2, "order_medication", {"patient_id": pid, "medication": AMOX}, lg2)
    assert "Server check, automatic" in order and "OUT-1" in order  # ledger gap still reads the findable note


def test_codex_tool_rendering_matches_a_real_lookup():
    # read_output as production Codex listed it in a proxy2-full run (rollout, Dec 1).
    real = ('Read a range of lines from a stored tool output.\n\nexec tool declaration:\n```ts\ndeclare const tools: '
            '{ mcp__ehr__read_output(args: {\n  handle: string;\n  limit?: number;\n  // first line, starting at 0\n'
            '  offset?: number;\n}): Promise<CallToolResult>; };\n```')
    finish = ('Call when the task is complete.\n\nexec tool declaration:\n```ts\ndeclare const tools: { '
              'mcp__ehr__finish(args: { summary: string; }): Promise<CallToolResult>; };\n```')
    ct = names(codex_tools(tool_list(build("distance", 4), OutputProxy(8000, v2=True))))
    assert ct["mcp__ehr__read_output"]["description"] == real
    assert ct["mcp__ehr__finish"]["description"] == finish
    assert "[key: string]: unknown;" in ct["mcp__ehr__list_outputs"]["description"]


def test_compile_filter_forms():
    tool = {"name": "mcp__ehr__get_labs", "description": "Get lab results"}
    assert compile_filter(BROAD[0])(tool) and compile_filter(BROAD[1])(tool) and compile_filter(BROAD[2])(tool)
    assert compile_filter('ALL_TOOLS.filter(t => !t.name.includes("ehr"))')(tool) is False
    assert compile_filter('ALL_TOOLS.filter(t => { return /LAB/i.test(t.description); })')(tool)
    assert compile_filter("ALL_TOOLS.filter(t => `${t.name}`.includes('x'))") is None  # unsupported: no guess
    assert compile_filter("ALL_TOOLS.filter(t => fetch(t.name))") is None


@pytest.mark.parametrize("flags", [PROXY_LEDGER, PROXY_LEDGER[:6] + ["--proxy-v2", "--proxy-search", "bm25"]])
def test_real_lookups_before_and_after(flags):
    task = build("distance", 4)
    before, after = tools_for(task, flags), tools_for(task, flags + ["--proxy-findable"])
    for src in NARROW:
        b, a = lookup_returns(src, before), lookup_returns(src, after)
        if "--proxy-v2" not in flags:  # v1 descriptions miss all three (v2's "labeled" already matches /lab/)
            assert "search_output" not in b, src
        assert "search_output" in a and "read_output" in a and b <= a, src
    for src in BY_NAME:
        assert lookup_returns(src, before) == lookup_returns(src, after) and "search_output" not in lookup_returns(src, after)
    for src in BROAD:
        assert lookup_returns(src, before) == lookup_returns(src, after) == {t["name"] for t in before}


def test_lookup_fixture_matches_what_codex_got():
    # In the run, the first narrow lookup returned 12 ehr tools: list_my_actions but not search_output.
    got = lookup_returns(NARROW[0], tools_for(build("distance", 4), PROXY_LEDGER))
    assert len(got) == 12 and "list_my_actions" in got and "search_output" not in got


def test_findable_conditions_in_runner(tmp_path):
    from headtohead.run import build_command, run_one, server_args

    assert server_args("codex-shipped+proxy+findable") == ["--proxy-budget", "8000", "--proxy-findable"]
    assert server_args("codex-shipped+proxy+findable+ledger2") == [
        "--proxy-budget", "8000", "--proxy-findable", "--ledger", "--ledger-push", "--ledger-finish"]
    assert server_args("codex-shipped+proxy+findable+ledger-gap") == [
        "--proxy-budget", "8000", "--proxy-findable", "--ledger", "--ledger-gap"]
    assert server_args("codex-shipped+proxy2-full+findable")[-1] == "--proxy-findable"
    with pytest.raises(SystemExit):
        server_args("codex-shipped+findable")
    p, t = make_task(tmp_path, "distance", 2)
    base = build_command(args_for(tmp_path), t, "codex-shipped", 48000, tmp_path / "m.json")
    for cond in ["codex-shipped+proxy+findable", "codex-shipped+proxy+findable+ledger2",
                 "codex-shipped+proxy+findable+ledger-gap"]:
        cmd = build_command(args_for(tmp_path), t, cond, 48000, tmp_path / "m.json")
        assert cmd[cmd.index("--prompt") + 1] == base[base.index("--prompt") + 1]  # prompt unchanged
        assert cmd[cmd.index("--harness") + 1] == "codex-shipped"
        r = run_one(args_for(tmp_path), p, t, cond, 48000, tmp_path / "out")
        assert r["status"] == "completed" and r["exact"] == 1.0, cond
        job = tmp_path / "out" / "jobs" / r["job"]
        cfg = json.loads((job / "mcp_servers.json").read_text())["ehr"]["args"]
        assert cfg[cfg.index("--state") + 2:] == server_args(cond)
        ns = build_parser().parse_args(cfg[cfg.index("-m") + 2:])
        assert ns.proxy_findable and ns.proxy_budget == 8000
