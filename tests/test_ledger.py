import io
import json
import re
import sys

import pytest

from ehr.env import EHREnv
from ehr.grade import grade
from ehr.ledger import MAX_CHARS, ActionLedger
from ehr.mcp_server import call_tool, serve, tool_list
from ehr.output_proxy import OutputProxy
from tests.test_ehr import build
from tests.test_headtohead import args_for, make_task
from tests.test_proxy import allergy_patient

AMOX = "amoxicillin 500 MG oral capsule"
AZI = "azithromycin 250 MG oral tablet"


def session(task, proxy=True):
    env, px, lg = EHREnv(task), OutputProxy(8000) if proxy else None, ActionLedger()
    return env, lambda name, args: call_tool(env, px, name, args, lg)


def serve_calls(task_path, state, calls, **kw):
    msgs = [{"jsonrpc": "2.0", "id": i + 1, "method": "tools/call", "params": {"name": n, "arguments": a}}
            for i, (n, a) in enumerate(calls)]
    out = io.StringIO()
    serve(str(task_path), str(state), io.StringIO("\n".join(json.dumps(m) for m in msgs) + "\n"), out, **kw)
    return [json.loads(x)["result"]["content"][0]["text"] for x in out.getvalue().splitlines()]


def test_off_by_default(tmp_path):
    task = build("distance", 4)
    assert "list_my_actions" not in {t["name"] for t in tool_list(task)}
    assert "list_my_actions" not in {t["name"] for t in tool_list(task, proxy=True)}
    assert "list_my_actions" in {t["name"] for t in tool_list(task, ledger=True)}
    p = tmp_path / "t.json"
    p.write_text(json.dumps(task))
    out = serve_calls(p, tmp_path / "s.json", [("list_my_actions", {})])
    assert out[0].startswith("Error: unknown tool")
    assert "ledger" not in json.loads((tmp_path / "s.json").read_text())


def test_evidence_with_proxy_handle_and_search():
    task = build("distance", 4)
    pid = allergy_patient(task)
    other = next(p for p in sorted(task["patients"]) if p != pid)
    env, c = session(task)
    c("get_allergies", {"patient_id": pid})
    assert "OUT-1" in c("get_encounters", {"patient_id": pid})
    c("get_labs", {"patient_id": other, "test_name": "Potassium"})  # another patient: not evidence for pid
    c("search_output", {"handle": "OUT-1", "query": "penicillin"})
    c("order_medication", {"patient_id": pid, "medication": AZI, "reason": "penicillin allergy in old note"})
    c("order_medication", {"patient_id": other, "medication": AMOX})
    out = c("list_my_actions", {})
    assert len(out) <= 8000
    a1, a2 = out.split("\nA002")
    assert "A001  " + pid in a1 and "order azithromycin  active  (call #5)" in a1
    assert "reason: penicillin allergy in old note" in a1
    assert '#1 get_allergies; #2 get_encounters -> OUT-1 [searched "penicillin"]' in a1
    assert "get_labs" not in a1
    assert "#3 get_labs(test_name=Potassium)" in a2


def test_evidence_without_proxy_and_cancel():
    task = build("distance", 0)
    pid, other = sorted(task["patients"])[:2]
    env, c = session(task, proxy=False)
    c("get_allergies", {"patient_id": pid})
    c("order_medication", {"patient_id": pid, "medication": AMOX})
    c("get_encounters", {"patient_id": pid, "limit": 5})
    c("cancel_action", {"action_id": "a001"})
    c("order_medication", {"patient_id": pid, "medication": AZI})
    c("send_message", {"provider_id": sorted(task["providers"])[0], "patient_id": pid, "text": "switched"})
    c("get_allergies", {"patient_id": "NOPE"})  # failed reads are not evidence
    c("order_medication", {"patient_id": pid, "medication": "nope"})  # failed writes make no record
    out = c("list_my_actions", {"patient_id": pid.lower()})
    assert "OUT-" not in out and "3 (2 active, 1 cancelled)" in out
    assert "A001  " + pid + "  order amoxicillin  CANCELLED at call #4  (call #2)" in out
    assert "cancel evidence: #3 get_encounters(limit=5)" in out
    # the cancel does not end the window: the replacement order shares that evidence
    assert re.search(r"A002 .*order azithromycin.*\n\s+evidence: #3 get_encounters\(limit=5\)", out)
    assert re.search(r"A003 .*message to DR\d+ \"switched\".*\n\s+evidence: no new reads of this patient since A002", out)
    active = c("list_my_actions", {"patient_id": pid, "active_only": True})
    assert "A001" not in active and "A002" in active
    assert "No actions yet" in c("list_my_actions", {"patient_id": other})


def test_ledger_is_not_a_write_and_keeps_event_timing():
    """list_my_actions counts as a call for timed events, like every other read, but never as a write."""
    task = build("update", 2)
    ev = task["events"][0]
    pid = ev["trigger"]["patient"]
    filler = sorted(task["patients"])[0]

    def run(extra):
        env, c = session(task)
        c("get_labs", {"patient_id": pid, "test_name": "potassium"})
        outs = [c(*extra), c("get_patient", {"patient_id": filler})]
        return env, outs

    env_a, outs_a = run(("list_my_actions", {}))
    env_b, outs_b = run(("get_patient", {"patient_id": filler}))
    fired = lambda env: [e.get("fired_at_call") for e in env.events]
    assert fired(env_a) == fired(env_b) and fired(env_a)[0] == 3
    assert ev["alert"] in outs_a[1] and ev["alert"] in outs_b[1]
    assert env_a.n_writes == 0 and env_a.actions == [] and grade(env_a) == grade(env_b)
    # the alert is evidence for the next action on that patient
    _, c = session(task)
    c("get_labs", {"patient_id": pid, "test_name": "potassium"})
    c("get_patient", {"patient_id": filler})
    c("get_patient", {"patient_id": filler})
    c("hold_medication", {"patient_id": pid, "medication": "lisinopril", "reason": "K high"})
    out = c("list_my_actions", {})
    assert f"#1 get_labs(test_name=potassium); #3 {ev['alert']}" in out


def test_ledger_calls_do_not_fire_write_events():
    task = build("interleave", 2)
    env, c = session(task)
    c("read_inbox", {})
    for _ in range(5):
        c("list_my_actions", {})
    assert env.pending_events() == 1 and env.n_writes == 0


def test_inbox_messages_are_evidence():
    task = build("interleave", 0)
    msg = task["inbox"][0]
    kind, pid, what = msg["_action"]["key"]
    env, c = session(task, proxy=False)
    c("read_inbox", {})
    if kind == "schedule":
        c("schedule_appointment", {"patient_id": pid, "appointment_type": what})
    elif kind == "hold":
        c("hold_medication", {"patient_id": pid, "medication": what})
    else:
        c("order_medication", {"patient_id": pid, "medication": what})
    out = c("list_my_actions", {})
    assert f"evidence: #1 read_inbox ({msg['id']}" in out


def test_ledger_survives_server_restart(tmp_path):
    task = build("distance", 4)
    p = tmp_path / "t.json"
    p.write_text(json.dumps(task))
    state = tmp_path / "s.json"
    pid = allergy_patient(task)
    serve_calls(p, state, [("get_encounters", {"patient_id": pid}), ("order_medication", {"patient_id": pid, "medication": AMOX})],
                proxy_budget=8000, ledger=True)
    saved = json.loads(state.read_text())["ledger"]
    assert saved["records"]["A001"]["call"] == 2 and saved["handles"] == {"OUT-1": pid}
    out = serve_calls(p, state, [("search_output", {"handle": "OUT-1", "query": "penicillin"}),
                                 ("cancel_action", {"action_id": "A001"}),
                                 ("order_medication", {"patient_id": pid, "medication": AZI}),
                                 ("list_my_actions", {})], proxy_budget=8000, ledger=True)
    listing = out[-1]
    assert "#1 get_encounters -> OUT-1" in listing  # recorded by the first server process
    assert "CANCELLED at call #4" in listing and "(call #5)" in listing
    assert listing.count('#3 search_output(OUT-1, "penicillin")') == 2  # cancel and replacement
    assert json.loads(state.read_text())["n_calls"] == 6


def test_output_is_capped_and_paged():
    task = build("distance", 0)
    pids = sorted(task["patients"])
    env, c = session(task)
    for i in range(150):
        pid = pids[i % len(pids)]
        c("get_labs", {"patient_id": pid, "test_name": "Potassium " + "x" * 40})
        c("get_allergies", {"patient_id": pid})
        c("order_medication", {"patient_id": pid, "medication": AMOX, "reason": "routine strep treatment " * 8})
    seen, offset = [], 0
    for _ in range(50):
        out = c("list_my_actions", {"offset": offset})
        assert len(out) <= MAX_CHARS + 200, len(out)
        seen += re.findall(r"^(A\d{3})  ", out, re.M)
        m = re.search(r"offset=(\d+) for more", out)
        if not m:
            break
        offset = int(m.group(1))
    assert seen == [f"A{i:03d}" for i in range(1, 151)]
    assert "Error" in c("list_my_actions", {"offset": "x"})


def test_marathon_actions_show_their_task():
    from tests.test_marathon import make

    m, _ = make()
    sub = m["subtasks"][2]
    pid = sub["patient_ids"][0]
    env, c = session(m)
    c("get_allergies", {"patient_id": pid})
    c("order_medication", {"patient_id": pid, "medication": AMOX})
    assert f"(call #2, task 3 of {len(m['subtasks'])})" in c("list_my_actions", {})


def test_ledger_conditions_in_runner(tmp_path):
    from headtohead.run import build_command, run_one, server_args, split_condition

    assert split_condition("codex-shipped") == ("codex-shipped", None)
    assert split_condition("codex-shipped+proxy") == ("codex-shipped", "proxy")
    assert split_condition("codex-shipped+proxy+ledger") == ("codex-shipped", "proxy+ledger")
    assert server_args("codex-shipped") == [] and server_args("codex-shipped+verify") == []
    assert server_args("codex-shipped+ledger") == ["--ledger"]
    assert server_args("codex-shipped+proxy+ledger") == ["--proxy-budget", "8000", "--ledger"]
    for bad in ["codex-shipped+bogus", "codex-shipped+ledger+ledger"]:
        with pytest.raises(SystemExit):
            split_condition(bad)
    p, t = make_task(tmp_path)
    base = build_command(args_for(tmp_path), t, "codex-shipped", 48000, tmp_path / "m.json")
    for cond in ["codex-shipped+ledger", "codex-shipped+proxy+ledger"]:
        cmd = build_command(args_for(tmp_path), t, cond, 48000, tmp_path / "m.json")
        assert cmd[cmd.index("--harness") + 1] == "codex-shipped"
        assert cmd[cmd.index("--prompt") + 1] == base[base.index("--prompt") + 1]  # prompt unchanged
        assert "+" not in cmd[cmd.index("--task") + 1]
        r = run_one(args_for(tmp_path), p, t, cond, 48000, tmp_path / "out")
        assert r["status"] == "completed" and r["exact"] == 1.0
        cfg = json.loads((tmp_path / "out" / "jobs" / r["job"] / "mcp_servers.json").read_text())["ehr"]["args"]
        assert cfg[cfg.index("--state") + 2:] == server_args(cond)
        state = json.loads((tmp_path / "out" / "jobs" / r["job"] / "ehr_state.json").read_text())
        assert state["ledger"]["records"]  # the oracle's writes were logged


def test_demo_runs_offline(capsys, monkeypatch):
    from ehr import ledger_demo

    monkeypatch.setattr(sys, "argv", ["ledger_demo"])
    ledger_demo.main()
    out = capsys.readouterr().out
    assert "server restarted" in out and "list_my_actions() ->" in out and "OUT-1" in out
    assert "CANCELLED" in out
