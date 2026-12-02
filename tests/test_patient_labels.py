"""--proxy-patient-labels: a patient ID filter scopes search_output, and results name each handle's patient.
No data, keys or network."""

import io
import json

import pytest

from ehr.env import EHREnv
from ehr.mcp_server import build_parser, call_tool, serve
from ehr.output_proxy import OutputProxy, proxy_tool_specs
from tests.test_ehr import build


def chart(pid, note, n=60):
    rows = [f"Encounters for {pid} ({n + 1}):"]
    for i in range(n):
        rows += [f"E{i}  2015-01-{i % 28 + 1:02d}  ambulatory  Medication review  provider DR001",
                 "    Note: Reports seasonal allergies to pollen."]
    rows += ["E99  2012-03-03  ambulatory  Encounter for problem  provider DR006", f"    Note: {note}"]
    return "\n".join(rows)


ALLERGIC = "Patient reports a history of hives after taking penicillin. Avoid penicillin-class antibiotics."


def proxy(labels=True, budget=8000):
    p = OutputProxy(budget, v2=True, search="concept", synonyms=True, patient_labels=labels)
    p.wrap("Allergy list for P0001:\nno known allergies recorded", "get_allergies", {"patient_id": "P0001"})  # OUT-1
    p.wrap(chart("P0001", "Discussed diet and exercise."), "get_encounters", {"patient_id": "P0001"})  # OUT-2
    p.wrap("Allergy list for P0002:\nno known allergies recorded", "get_allergies", {"patient_id": "P0002"})  # OUT-3
    p.wrap(chart("P0002", ALLERGIC), "get_encounters", {"patient_id": "P0002"})  # OUT-4
    p.wrap("Inbox (2):\nNEW  MSG1  2021-12-01  from DR004: P0002 says the penicillin rash came back.\n"
           "NEW  MSG2  2021-12-01  from DR004: P0001 asks about amoxicillin.", "read_inbox", {})  # OUT-5
    return p


def test_off_by_default_and_needs_v2():
    assert build_parser().parse_args(["--task", "t", "--state", "s"]).proxy_patient_labels is False
    assert OutputProxy(8000, v2=True).patient_labels is False
    with pytest.raises(ValueError):
        OutputProxy(8000, patient_labels=True)


def test_patient_id_filter_matched_nothing_before():
    r = proxy(labels=False).call("search_output", {"query": "penicillin", "filter": "P0002", "top_k": 10})
    assert "hives after taking penicillin" not in r  # the bug: chart records never contain the patient ID


def test_patient_id_filter_scopes_the_search():
    p = proxy()
    r = p.call("search_output", {"query": "penicillin", "filter": "P0002", "top_k": 10})
    assert r.startswith("[Search limited to P0002: 2 stored outputs: OUT-3 (get_allergies P0002), "
                        "OUT-4 (get_encounters P0002), plus records naming P0002 in outputs that belong to no patient.]")
    assert "OUT-4 (get_encounters P0002" in r and "hives after taking penicillin" in r
    assert "penicillin rash came back" in r  # the inbox message names P0002
    assert "asks about amoxicillin" not in r  # the inbox message about P0001 is out of scope
    r = p.call("search_output", {"query": "penicillin", "filter": "p0001"})
    assert r.splitlines()[1].startswith("1 matching record") and "asks about amoxicillin" in r
    assert "hives" not in r
    r = p.call("search_output", {"query": "penicillin", "filter": "P0003"})
    assert r.startswith("[No stored outputs of P0003 yet") and "No records in the stored outputs of P0003" in r


def test_patient_id_in_query_scopes_the_search():
    p = proxy()
    r = p.call("search_output", {"query": "P0002 penicillin allergy"})
    assert r.startswith("[Search limited to P0002") and "hives after taking penicillin" in r
    assert p.call("search_output", {"query": "P0002"}).startswith("Error: query is required")


def test_patient_scope_with_a_handle():
    p = proxy()
    assert p.call("search_output", {"handle": "OUT-2", "query": "penicillin", "filter": "P0002"}).startswith(
        "OUT-2 (get_encounters P0001) is not a stored output of P0002")
    r = p.call("search_output", {"handle": "OUT-4", "query": "penicillin", "filter": "P0002"})
    assert r.startswith("[Search limited to P0002: 1 stored output: OUT-4 (get_encounters P0002).]")


def test_results_name_the_patient_of_each_handle():
    p = proxy()
    r = p.call("search_output", {"handle": "OUT-4", "query": "penicillin"})
    assert r.startswith("1 matching record in OUT-4 (get_encounters P0002) (1 distinct)")
    assert "\nOUT-4 (get_encounters P0002) line 121:\nE99" in r
    assert p.call("search_output", {"handle": "OUT-2", "query": "penicillin"}).startswith(
        "No records in OUT-2 (get_encounters P0001) mention penicillin-class")
    assert p.call("read_output", {"handle": "OUT-4", "offset": 0, "limit": 2}).startswith(
        "OUT-4 (get_encounters P0002) lines 0 to 1 of 123:")
    assert p.call("read_output", {"handle": "OUT-5", "limit": 1}).startswith("OUT-5 (read_inbox) lines 0 to 0")
    plain = proxy(labels=False)
    assert plain.call("search_output", {"handle": "OUT-4", "query": "penicillin"}).startswith(
        "1 matching record in OUT-4 (1 distinct)")
    assert plain.call("read_output", {"handle": "OUT-4", "limit": 2}).startswith("OUT-4 lines 0 to 1 of 123:")


@pytest.mark.parametrize("findable", [False, True])
def test_storage_note_names_the_patient(findable):
    p = OutputProxy(2000, v2=True, search="concept", synonyms=True, patient_labels=True, findable=findable)
    out = p.wrap(chart("P0536", ALLERGIC), "get_encounters", {"patient_id": "P0536"})
    assert "[Output stored as OUT-1 (get_encounters P0536): 123 lines" in out and len(out) <= 2000


def test_owner_falls_back_to_the_header_line():
    p = OutputProxy(8000, store={"OUT-1": chart("P0007", ALLERGIC)}, v2=True, search="concept", synonyms=True,
                    patient_labels=True)
    assert p.tag("OUT-1") == "OUT-1 (P0007)"
    assert "hives" in p.call("search_output", {"query": "penicillin", "filter": "P0007"})


@pytest.mark.parametrize("method", ["records", "bm25", "concept"])
def test_scoped_results_fit_the_budget(method):
    task = build("distance", 4)
    env = EHREnv(task)
    p = OutputProxy(8000, v2=True, search=method, synonyms=True, patient_labels=True)
    for pid in task["patients"]:
        for tool in ("get_encounters", "get_labs", "get_medications", "get_allergies"):
            assert len(call_tool(env, p, tool, {"patient_id": pid})) <= 8000
    for pid in task["patients"]:
        for q in ("note", "Patient, visit, follow-up", "penicillin allergy"):
            assert len(p.call("search_output", {"query": q, "filter": pid})) <= 8000
            assert len(p.call("search_output", {"query": f"{pid} {q}"})) <= 8000
    assert len(p.call("search_output", {"handle": "OUT-1", "query": "note"})) <= 8000
    assert len(p.call("read_output", {"handle": "OUT-1"})) <= 8000


@pytest.mark.parametrize("findable", [False, True])
def test_description_mentions_patient_filter_and_keeps_arguments(findable):
    plain = proxy_tool_specs(True, "concept", True, findable)
    labeled = proxy_tool_specs(True, "concept", True, findable, patient_labels=True)
    assert [(n, p, r) for n, _, p, r in plain] == [(n, p, r) for n, _, p, r in labeled]
    assert "patient ID such as P0123" in labeled[0][1] and "patient ID" not in plain[0][1]
    assert [d for _, d, *_ in plain[1:]] == [d for _, d, *_ in labeled[1:]]


def test_server_flag_end_to_end(tmp_path):
    task = build("distance", 4)
    pid = next(p for p, v in task["patients"].items() if any("penicillin" in e["note"].lower() for e in v["encounters"]))
    tp = tmp_path / "task.json"
    tp.write_text(json.dumps(task))
    ns = build_parser().parse_args(["--task", str(tp), "--state", str(tmp_path / "s.json"), "--proxy-budget", "8000",
                                    "--proxy-v2", "--proxy-search", "concept", "--proxy-synonyms",
                                    "--proxy-patient-labels"])
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "get_encounters", "arguments": {"patient_id": pid}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "search_output", "arguments": {"query": "penicillin", "filter": pid}}}]
    out = io.StringIO()
    serve(ns.task, ns.state, inp=io.StringIO("\n".join(map(json.dumps, msgs)) + "\n"), out=out,
          proxy_budget=ns.proxy_budget, proxy_options={"v2": True, "search": "concept", "synonyms": True,
                                                       "patient_labels": ns.proxy_patient_labels})
    first, second = [json.loads(line)["result"]["content"][0]["text"] for line in out.getvalue().splitlines()]
    assert f"OUT-1 (get_encounters {pid})" in first
    assert second.startswith(f"[Search limited to {pid}") and "penicillin" in second.split("\n", 1)[1].lower()


def test_runner_conditions():
    from headtohead.run import SERVER_VARIANTS, server_args

    assert SERVER_VARIANTS["proxy3p"] == SERVER_VARIANTS["proxy3"] + ["--proxy-patient-labels"]
    assert server_args("codex-shipped+proxy3p")[-1] == "--proxy-patient-labels"
    assert server_args("codex-shipped+proxy3p+findable+ledger2") == SERVER_VARIANTS["proxy3p"] + [
        "--proxy-findable", "--ledger", "--ledger-push", "--ledger-finish"]
    assert "--proxy-patient-labels" not in server_args("codex-shipped+proxy3+findable+ledger2")


def test_replay_with_patient_labels():
    from ehr import ledger_replay

    task = build("distance", 4)
    pid = next(p for p, v in task["patients"].items() if any("penicillin" in e["note"].lower() for e in v["encounters"]))
    flags = vars(build_parser().parse_args(["--task", "t", "--state", "s", "--proxy-budget", "8000", "--proxy-v2",
                                            "--proxy-search", "concept", "--proxy-synonyms"]))
    calls = [{"tool": "get_encounters", "args": {"patient_id": pid}},
             {"tool": "search_output", "args": {"query": "penicillin", "filter": pid}}]
    rows = ledger_replay.replay(task, calls, flags, {}, patient_labels=True)
    assert rows[1]["base"].startswith("No records in any stored output")  # the logged behavior
    assert rows[1]["v2"].startswith(f"[Search limited to {pid}") and "penicillin" in rows[1]["v2"].split("\n", 1)[1]
