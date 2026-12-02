import io
import json

from ehr.env import EHREnv
from ehr.mcp_server import call_tool, serve, tool_list
from ehr.output_proxy import OutputProxy
from tests.test_ehr import build
from tests.test_headtohead import args_for, make_task


def allergy_patient(task):
    return next(pid for pid, p in task["patients"].items()
                if any("penicillin" in e["note"].lower() for e in p["encounters"]))


def test_large_output_is_stored_and_searchable():
    task = build("distance", 4)
    env, proxy = EHREnv(task), OutputProxy(8000)
    pid = allergy_patient(task)
    full = env.call("get_encounters", {"patient_id": pid})
    out = call_tool(env, proxy, "get_encounters", {"patient_id": pid})
    assert len(out) < 9000 and "OUT-1" in out and "search_output" in out
    assert "penicillin" not in out.lower()  # the buried note is not in the head
    assert proxy.store["OUT-1"] == full  # nothing lost
    hit = call_tool(env, proxy, "search_output", {"handle": "OUT-1", "query": "Penicillin"})
    assert "penicillin" in hit.lower() and "matching lines" in hit
    page = call_tool(env, proxy, "read_output", {"handle": "out-1", "offset": 100, "limit": 5})
    assert page.startswith("OUT-1 lines 100 to 104") and len(page.splitlines()) == 7
    assert call_tool(env, proxy, "read_output", {"handle": "OUT-9"}).startswith("Error")
    assert call_tool(env, proxy, "search_output", {"handle": "OUT-1", "query": "zzzz"}).startswith("No lines")


def test_small_outputs_and_alerts_pass_through():
    proxy = OutputProxy(8000)
    assert proxy.wrap("short") == "short" and not proxy.store
    body = "\n".join(f"line {i} " + "x" * 50 for i in range(500))
    out = proxy.wrap(body + "\n\n[ALERT] New lab result posted for P1: Potassium.")
    assert out.endswith("[ALERT] New lab result posted for P1: Potassium.")
    assert "[ALERT]" not in proxy.store["OUT-1"]


def test_proxy_tools_listed_only_when_on():
    task = build("distance", 4)
    names = {t["name"] for t in tool_list(task)}
    assert "search_output" not in names
    assert {"search_output", "read_output"} <= {t["name"] for t in tool_list(task, True)}


def test_stored_outputs_survive_server_restart(tmp_path):
    p = tmp_path / "t.json"
    task = build("distance", 4)
    p.write_text(json.dumps(task))
    state = tmp_path / "state.json"
    pid = allergy_patient(task)

    def run(calls):
        msgs = [{"jsonrpc": "2.0", "id": i + 1, "method": "tools/call", "params": {"name": n, "arguments": a}}
                for i, (n, a) in enumerate(calls)]
        out = io.StringIO()
        serve(str(p), str(state), io.StringIO("\n".join(json.dumps(m) for m in msgs) + "\n"), out, proxy_budget=8000)
        return [json.loads(x)["result"]["content"][0]["text"] for x in out.getvalue().splitlines()]

    first = run([("get_encounters", {"patient_id": pid})])
    assert "OUT-1" in first[0]
    second = run([("search_output", {"handle": "OUT-1", "query": "penicillin"})])  # new server process
    assert "penicillin" in second[0].lower()
    assert json.loads(state.read_text())["n_calls"] == 2


def test_proxy_condition_end_to_end(tmp_path):
    from headtohead.run import build_command, run_one, split_condition

    p, t = make_task(tmp_path)
    assert split_condition("codex-shipped+proxy") == ("codex-shipped", "proxy")
    cmd = build_command(args_for(tmp_path), t, "codex-shipped+proxy", 48000, tmp_path / "m.json")
    assert cmd[cmd.index("--harness") + 1] == "codex-shipped"
    assert "Before you call finish" not in cmd[cmd.index("--prompt") + 1]  # prompt unchanged
    r = run_one(args_for(tmp_path), p, t, "codex-shipped+proxy", 48000, tmp_path / "out")
    assert r["status"] == "completed" and r["exact"] == 1.0
    cfg = json.loads((tmp_path / "out" / "jobs" / r["job"] / "mcp_servers.json").read_text())["ehr"]["args"]
    assert cfg[-2:] == ["--proxy-budget", "8000"]


# ---------------------------------------------------------------- proxy v2
import pytest  # noqa: E402

from ehr.output_proxy import PROXY_TOOL_SPECS, SEARCH_METHODS, stem, table_of_contents, within  # noqa: E402

CHART = """Encounters for P0001 (5):
E1  2021-11-01  ambulatory  Encounter for symptom  provider DR001
    Note: PCN allergy documented by outside clinic.
E2  2019-05-02  virtual  Telephone follow-up  provider DR001
    Note: Reports seasonal allergies to pollen.
E3  2015-03-03  ambulatory  Encounter for problem  provider DR002
    Note: Hx of hives after penicilin. Avoid.
E4  2012-01-04  outpatient  Nurse visit  provider DR002
    Note: Developed hives after ampicillin.
E5  2010-01-05  outpatient  Nurse visit  provider DR002
    Note: Discussed diet and exercise."""


def v2(**kw):
    p = OutputProxy(8000, v2=True, **kw)
    p.wrap(CHART, "get_encounters", {"patient_id": "P0001"})
    return p


def test_v1_settings_keep_original_specs_and_note():
    assert OutputProxy(8000).tool_specs() == PROXY_TOOL_SPECS
    out = OutputProxy(8000).wrap("\n".join("x" * 50 for _ in range(500)))
    assert "Use search_output with handle OUT-1 to find specific text" in out
    assert OutputProxy(8000).call("search_output", {"query": "x"}).startswith("Error")  # handle still required


def test_v2_stores_short_outputs_shown_in_full():
    p = OutputProxy(8000, v2=True)
    assert p.wrap(CHART, "get_encounters", {"patient_id": "P0001"}) == CHART
    assert p.wrap(CHART, "get_encounters", {"patient_id": "P0001"}) == CHART
    assert p.wrap("Error: no patient", "get_patient", {}) == "Error: no patient"
    assert list(p.store) == ["OUT-1"]  # identical text reuses the handle; errors are not stored
    listing = p.call("list_outputs", {})
    assert "OUT-1  get_encounters P0001, 5 records, 2010-01-05 to 2021-11-01" in listing


def test_v2_search_without_handle_labels_hits():
    p = v2()
    p.wrap("Allergy list for P0002:\n2010-01-01  Penicillin V", "get_allergies", {"patient_id": "P0002"})
    out = p.call("search_output", {"query": "penicilli"})
    assert "OUT-2 (get_allergies P0002" in out and "2 stored outputs" not in out  # only OUT-2 has it literally
    assert p.call("search_output", {"handle": "OUT-1", "query": "pcn"}).count("matching lines in OUT-1") == 1


def test_terms_and_fuzzy_matching():
    assert "3 matching lines" in v2(search="terms").call("search_output", {"handle": "OUT-1", "query": "pcn, ampicillin OR penicilin"})
    fz = v2(search="fuzzy").call("search_output", {"handle": "OUT-1", "query": "penicillin"})
    assert "penicilin" in fz and "PCN" not in fz  # typo found, abbreviation needs synonyms
    assert "allergies to pollen" in v2(search="fuzzy").call("search_output", {"handle": "OUT-1", "query": "allergic"})
    assert stem("allergies") == stem("allergic") == stem("allergy") and within("penicillin", "pencillin", 1)


def test_synonyms_expand_drug_class():
    out = v2(search="fuzzy", synonyms=True).call("search_output", {"handle": "OUT-1", "query": "penicillin"})
    assert all(s in out for s in ("PCN", "penicilin", "ampicillin")) and "pollen" not in out


def test_records_mode_returns_whole_records_with_filters():
    p = v2(search="records", synonyms=True)
    out = p.call("search_output", {"handle": "OUT-1", "query": "penicillin", "sort": "oldest"})
    assert out.startswith("3 matching records") and out.index("E4  2012") < out.index("E1  2021")
    assert "E3  2015-03-03" in out and "Note: Hx of hives" in out  # the header line comes with its note
    out = p.call("search_output", {"handle": "OUT-1", "query": "penicillin", "since": "2013-01-01", "filter": "ambulatory"})
    assert out.startswith("2 matching records") and "E4" not in out
    assert "5 matching" in p.call("search_output", {"handle": "OUT-1", "query": "", "since": "2000-01-01"})


def test_bm25_ranks_and_limits():
    p = v2(search="bm25", synonyms=True)
    out = p.call("search_output", {"handle": "OUT-1", "query": "penicillin allergy", "top_k": 2})
    assert out.startswith("Top 2 of") and out.count("line ") == 2
    assert "PCN allergy" in out.split("---")[1]  # matches both words, ranked first


@pytest.mark.parametrize("method", SEARCH_METHODS)
def test_every_result_fits_the_budget(method):
    task = build("distance", 4)
    env, proxy = EHREnv(task), OutputProxy(8000, v2=True, search=method, synonyms=True, toc=True)
    for pid in task["patients"]:
        for tool in ("get_encounters", "get_labs", "get_medications", "get_patient"):
            assert len(call_tool(env, proxy, tool, {"patient_id": pid})) <= 8000
    for q in ("note", "Patient, visit, follow-up", "penicillin allergy"):
        assert len(proxy.call("search_output", {"query": q})) <= 8000
        assert len(proxy.call("search_output", {"handle": "OUT-2", "query": q})) <= 8000
    assert len(proxy.call("list_outputs", {})) <= 8000
    assert len(proxy.call("read_output", {"handle": "OUT-2"})) <= 8000


def test_table_of_contents_in_note():
    task = build("distance", 4)
    env, proxy = EHREnv(task), OutputProxy(8000, v2=True, toc=True)
    out = call_tool(env, proxy, "get_encounters", {"patient_id": allergy_patient(task)})
    assert "Contents:" in out and "records; dates" in out and "rare words:" in out
    assert table_of_contents("no records here").startswith("Contents: 1 records")


def test_v2_tool_list_and_meta_survive_restart(tmp_path):
    task = build("distance", 4)
    p = tmp_path / "t.json"
    p.write_text(json.dumps(task))
    state = tmp_path / "state.json"
    pid = allergy_patient(task)
    opts = {"v2": True, "search": "records", "synonyms": True}

    def run(msgs):
        out = io.StringIO()
        msgs = [{"jsonrpc": "2.0", "id": i + 1, **m} for i, m in enumerate(msgs)]
        serve(str(p), str(state), io.StringIO("\n".join(json.dumps(m) for m in msgs) + "\n"), out,
              proxy_budget=8000, proxy_options=opts)
        return [json.loads(x)["result"] for x in out.getvalue().splitlines()]

    tools, first = run([{"method": "tools/list"},
                        {"method": "tools/call", "params": {"name": "get_patient", "arguments": {"patient_id": pid}}}])
    spec = {t["name"]: t for t in tools["tools"]}
    assert "list_outputs" in spec and spec["search_output"]["inputSchema"]["required"] == ["query"]
    assert "since" in spec["search_output"]["inputSchema"]["properties"]
    assert first["content"][0]["text"].startswith(f"Patient {pid}")  # short output shown in full
    (listing,) = run([{"method": "tools/call", "params": {"name": "list_outputs", "arguments": {}}}])
    assert f"OUT-1  get_patient {pid}" in listing["content"][0]["text"]
    assert "stored_meta" in json.loads(state.read_text())


def test_proxy2_variants_are_valid_server_flags():
    from ehr.mcp_server import build_parser
    from headtohead.run import SERVER_VARIANTS, split_condition

    for name, flags in SERVER_VARIANTS.items():
        assert split_condition(f"codex-shipped+{name}") == ("codex-shipped", name)
        build_parser().parse_args(["--task", "t", "--state", "s", *flags])
    assert SERVER_VARIANTS["proxy"] == ["--proxy-budget", "8000"]  # unchanged


def test_proxy2_condition_end_to_end(tmp_path):
    from headtohead.run import run_one

    p, t = make_task(tmp_path)
    r = run_one(args_for(tmp_path), p, t, "codex-shipped+proxy2-bm25-syn", 48000, tmp_path / "out")
    assert r["status"] == "completed" and r["exact"] == 1.0
    cfg = json.loads((tmp_path / "out" / "jobs" / r["job"] / "mcp_servers.json").read_text())["ehr"]["args"]
    assert cfg[-6:] == ["--proxy-budget", "8000", "--proxy-v2", "--proxy-search", "bm25", "--proxy-synonyms"]


def test_search_eval_smoke():
    from ehr.search_eval import evaluate

    rows, _, n, _ = evaluate(1, ["penicillin"], 0, None)
    recall = {(m, syn): sum(len(s["found"]) for _, s in per) / len(per) for _, m, syn, per, _, _ in rows}
    assert n == 8 and recall[("literal", False)] < 0.5 and recall[("records", True)] == 1.0


def _concept_chart(note):
    rows = ["Encounters for P0001 (4):",
            "E1  2021-01-01  ambulatory  Medication review  provider DR001",
            "    Note: Reports seasonal allergies to pollen.",
            "E2  2020-01-01  ambulatory  Medication review  provider DR001",
            "    Note: Reports seasonal allergies to pollen.",
            "E3  2015-01-01  ambulatory  Clinical note  provider DR002",
            f"    Note: {note}",
            "E4  2010-01-01  ambulatory  Medication review  provider DR001",
            "    Note: Discussed diet and exercise."]
    return "\n".join(rows)


def _concept_proxy(note):
    from ehr.output_proxy import OutputProxy
    return OutputProxy(8000, store={"OUT-1": _concept_chart(note)}, v2=True, search="concept", synonyms=True)


def test_concept_class_matches_both_ways():
    p = _concept_proxy("Augmentin caused a rash in 2009; avoid.")
    for q in ("penicillin allergy", "amoxicillin", "PCN", "penicillin allergy hives avoid antibiotics"):
        assert "Augmentin caused a rash" in p.call("search_output", {"handle": "OUT-1", "query": q})


def test_concept_gate_says_no_match_instead_of_noise():
    p = _concept_proxy("Discussed sleep hygiene.")
    r = p.call("search_output", {"handle": "OUT-1", "query": "penicillin allergy"})
    assert r.startswith("No records in OUT-1 mention penicillin-class")
    assert "Note: Reports seasonal" not in r


def test_concept_collapses_repeats_and_flags_negation():
    p = _concept_proxy("Tolerated amoxicillin course without problems.")
    r = p.call("search_output", {"handle": "OUT-1", "query": "allergy"})
    assert "same text in 1 other record" in r
    r = p.call("search_output", {"handle": "OUT-1", "query": "amoxicillin"})
    assert "[check: may not apply" in r


def test_concept_partial_word():
    p = _concept_proxy("On Coumadin, INR goal 2-3.")
    assert "Coumadin" in p.call("search_output", {"handle": "OUT-1", "query": "anticoag"})


def test_concept_token_pattern_and_partial_label():
    p = _concept_proxy("OB intake: G1P0, 8w3d by LMP.")
    assert "OB intake" in p.call("search_output", {"handle": "OUT-1", "query": "pregnant"})
    p = _concept_proxy("Amoxicillin 500 mg TID prescribed for dental infection.")
    r = p.call("search_output", {"handle": "OUT-1", "query": "amoxicillin allergy"})
    assert "[no allergy word]" in r


def test_digest_lists_rare_reaction_note():
    from ehr.output_proxy import OutputProxy
    rows = ["Encounters for P0001 (41):"]
    for n in range(40):
        rows += [f"E{n}  2015-01-{n % 28 + 1:02d}  ambulatory  Medication review  provider DR001",
                 "    Note: Reports seasonal allergies to pollen."]
    rows += ["E99  2012-03-03  ambulatory  Clinical note  provider DR001", "    Note: Anaphylaxis to PCN (2004)."]
    p = OutputProxy(500, v2=True, search="concept", synonyms=True, digest=True)
    out = p.wrap("\n".join(rows), "get_encounters", {"patient_id": "P0001"})
    assert "Notable records" in out and "Anaphylaxis to PCN" in out
    assert "seasonal allergies to pollen. [" not in out.split("Notable records")[1]
