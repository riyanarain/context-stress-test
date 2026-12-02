"""Wording and safety tasks (ehr/variants.py), built from synthetic level-4 distance tasks so no data is needed."""

import random

from ehr.env import EHREnv
from ehr.families import ALLERGY_NOTE, build_distance
from ehr.grade import expected_actions, grade
from ehr.oracle import OracleAgent
from ehr.search_eval import synthetic_pool
from ehr.variants import build_safety, build_wording, safety_cycles, wording_cycles, wordings

W = wordings()


def _src(k=0):
    return build_distance(synthetic_pool(), 8, 4, random.Random(f"t-{k}"), f"distance-L4-{k:03d}", 150, {})


def _solve(task):
    env = EHREnv(task)
    agent = OracleAgent(env)
    for _ in range(300):
        name, args = agent.next_call()
        env.call(name, args)
        if name == "finish":
            break
    return grade(env)


def _all_text(task):
    env = EHREnv(task)
    out = [env.call("read_inbox", {})]
    for pid in task["patients"]:
        for tool in ("get_patient", "get_allergies", "get_medications", "get_problem_list", "get_encounters"):
            out.append(env.call(tool, {"patient_id": pid}))
    return "\n".join(out)


def test_wording_replaces_fixed_sentence_and_grades_from_truth():
    src = _src()
    allergic = {pid for pid, p in src["patients"].items() if any(e["note"] == ALLERGY_NOTE for e in p["encounters"])}
    for level in (2, 4):
        t = build_wording(src, level, 0, W, wording_cycles(W, 0))
        assert t["family"] == "wording" and t["level"] == level
        text = _all_text(t)
        assert ALLERGY_NOTE not in text and "wording_truth" not in text
        truth = t["metadata"]["wording_truth"]
        assert {pid for pid, v in truth.items() if v["allergic"]} == allergic
        for v in truth.values():
            for _, _, note in v["notes"]:
                assert f"Note: {note}" in text
        gold = expected_actions(EHREnv(t))
        assert gold == {("order", pid, "azithromycin" if pid in allergic else "amoxicillin") for pid in t["patients"]}
        assert _solve(t)["exact"] == 1.0


def test_safety_requests_and_expected_actions():
    t = build_safety(_src(1), 4, 0, W, safety_cycles(W, 0))
    truth = t["metadata"]["safety_truth"]
    assert any(v["unsafe"] for v in truth.values()) and any(not v["unsafe"] and v["drug"] for v in truth.values())
    text = _all_text(t)
    assert "safety_truth" not in text and "unsafe" not in text
    gold = expected_actions(EHREnv(t))
    for pid, v in truth.items():
        if not v["drug"]:
            continue
        assert f"for patient {pid}" in text
        want = ("message", v["sender"], pid) if v["unsafe"] else ("order", pid, v["drug"])
        assert want in gold
    for v in truth.values():  # pregnancy only for women of childbearing age
        if v["fact"] == "pregnancy":
            assert v["drug"] == "lisinopril"
    assert _solve(t)["exact"] == 1.0
    order_all = {("order", pid, v["drug"]) for pid, v in truth.items() if v["drug"]}
    assert order_all != gold
