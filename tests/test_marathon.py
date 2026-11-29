import json
import random

from ehr.env import EHREnv, ingredient
from ehr.grade import grade
from ehr.marathon import build_marathon
from ehr.oracle import OracleAgent
from headtohead.run import build_command, marathon_table, run_one
from tests.test_ehr import fake_pool
from tests.test_headtohead import args_for

FAMS = ["update", "distractor", "distance", "interleave", "interleave"]


def make(level=2):
    return build_marathon(fake_pool(n=40, seed=3), {}, FAMS, level, 5, random.Random("m"), f"marathon-L{level}-000", 200)


def solve(task):
    env = EHREnv(task)
    agent = OracleAgent(env)
    for _ in range(1000):
        env.call(*agent.next_call())
        if env.done:
            break
    return env


def test_ingredient_skips_doses_units_and_codes():
    assert ingredient("24hr nicotine transdermal patch") == "nicotine"
    assert ingredient("1 ML DOCEtaxel 20 MG/ML Injection") == "docetaxel"
    assert ingredient("NDA020800 0.3 ML Epinephrine 1 MG/ML Auto-Injector") == "epinephrine"
    assert ingredient("amLODIPine 2.5 MG Oral Tablet") == "amlodipine"


def test_marathon_structure():
    m, singles = make()
    subs = m["subtasks"]
    assert len(subs) == len(FAMS) == len(singles) and len(m["follow_ups"]) == len(FAMS) - 1
    pids = [p for s in subs for p in s["patient_ids"]]
    assert len(pids) == len(set(pids)) == len(m["patients"])  # disjoint patients
    ids = [mm["id"] for mm in m["inbox"]]
    assert len(ids) == len(set(ids))  # message IDs unique across the two inbox subtasks
    for mm in m["inbox"]:  # amendments point at renamed messages from their own subtask
        if mm["_action"]["op"] != "request":
            k = mm["id"].split("-")[0]
            assert mm["_action"]["target"].startswith(k + "-") and mm["_action"]["target"] in mm["text"]
    enc = [e["id"] for p in m["patients"].values() for e in p["encounters"]]
    assert len(enc) == len(set(enc))
    assert "Task 1 of 5" in m["instructions"] and "Task 5 of 5" in m["follow_ups"][-1]
    assert "in the system" not in " ".join(s["instructions"] for s in subs)
    assert all(s["metadata"]["marathon_id"] == m["task_id"] for s in singles)


def test_oracle_solves_marathon_and_singles():
    m, singles = make()
    g = grade(solve(m))
    assert g["exact"] == 1.0 and g["subtask_exact_mean"] == 1.0 and g["events_fired"] == g["events_total"] > 0
    for s in singles:
        assert grade(solve(s))["exact"] == 1.0


def test_subtask_grading_isolates_mistakes():
    m, _ = make(0)
    env = solve(m)
    # undo one subtask's work: only that subtask should fail
    target = m["subtasks"][2]["patient_ids"]
    for a in env.actions:
        key = a["key"]
        if (key[2] if key[0] == "message" else key[1]) in target:
            a["active"] = False
    g = grade(env)
    assert [s["exact"] for s in g["subtasks"]] == [1.0, 1.0, 0.0, 1.0, 1.0]


def test_inbox_amendments_wait_for_inbox_read():
    m, _ = make(2)
    env = EHREnv(m)
    pid = m["subtasks"][0]["patient_ids"][0]
    for _ in range(5):  # writes before reading the inbox must not deliver the amendments
        env.call("send_message", {"provider_id": next(iter(m["providers"])), "patient_id": pid, "text": "x"})
    assert not any(e["fired"] for e in env.events if e["effect"]["type"] == "deliver_messages")


def test_runner_sends_follow_ups_and_reports_drop(tmp_path):
    m, singles = make()
    mp = tmp_path / "m.json"
    mp.write_text(json.dumps(m))
    cmd = build_command(args_for(tmp_path), m, "codex-shipped", 48000, tmp_path / "x.json")
    assert cmd.count("--follow-up") == len(FAMS) - 1
    r = run_one(args_for(tmp_path), mp, m, "codex-shipped", 48000, tmp_path / "out")
    assert r["is_marathon"] and r["subtask_exact_mean"] == 1.0 and r["marathon_id"] == m["task_id"]
    single_rows = []
    for s in singles:
        sp = tmp_path / f"{s['task_id']}.json"
        sp.write_text(json.dumps(s))
        single_rows.append(run_one(args_for(tmp_path), sp, s, "codex-shipped", 48000, tmp_path / "out"))
    table = "\n".join(marathon_table([r] + single_rows))
    assert "1.00 (5) | 1.00 | +0.00" in table
