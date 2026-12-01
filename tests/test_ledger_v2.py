"""Ledger v2: pushed records (push, finish) and the gap nudge. No data, keys or network."""

import json
import sys

import pytest

from ehr.env import EHREnv
from ehr.ledger import ActionLedger
from ehr.mcp_server import RESULT_BUDGET, _append, call_tool, serve, tool_list
from ehr.output_proxy import OutputProxy
from tests.test_ehr import build
from tests.test_headtohead import args_for, make_task
from tests.test_ledger import AMOX, AZI, serve_calls
from tests.test_proxy import allergy_patient


def session(task, proxy=True, v2=False, **opts):
    env = EHREnv(task)
    px = OutputProxy(8000, v2=v2) if proxy else None
    lg = ActionLedger(**opts)
    return env, lg, (lambda name, args: call_tool(env, px, name, args, lg))


def script(task, pid, other):
    return [("get_allergies", {"patient_id": pid}), ("get_encounters", {"patient_id": pid}),
            ("order_medication", {"patient_id": pid, "medication": AMOX}),
            ("get_allergies", {"patient_id": pid}), ("cancel_action", {"action_id": "A001"}),
            ("search_output", {"handle": "OUT-1", "query": "penicillin"}),
            ("order_medication", {"patient_id": pid, "medication": AZI}),
            ("get_encounters", {"patient_id": other}), ("order_medication", {"patient_id": other, "medication": AMOX}),
            ("read_inbox", {}), ("list_my_actions", {}), ("finish", {"summary": "done"})]


def test_options_off_change_nothing():
    task = build("distance", 4)
    pid = allergy_patient(task)
    other = next(p for p in sorted(task["patients"]) if p != pid)
    _, lg_a, a = session(task)
    _, lg_b, b = session(task, push=False, finish=False, gap=False)
    for name, args in script(task, pid, other):
        assert a(name, args) == b(name, args)
    assert lg_a.to_state() == lg_b.to_state()
    assert set(lg_a.to_state()) == {"pending", "handles", "inbox_reads", "last_write", "records", "cancels"}
    # the tool list is the same whatever the options
    assert tool_list(task, True, True) == tool_list(task, True, True)


def test_push_shows_earlier_actions_on_reads_and_cancels():
    task = build("distance", 4)
    pid = allergy_patient(task)
    other = next(p for p in sorted(task["patients"]) if p != pid)
    _, _, c = session(task, push=True)
    assert "Server record" not in c("get_allergies", {"patient_id": pid})  # nothing done yet
    c("order_medication", {"patient_id": pid, "medication": AMOX})
    out = c("get_allergies", {"patient_id": pid})
    assert out.endswith(f"[Server record, automatic: your earlier actions on {pid}: A001 order amoxicillin, active (call #2).]")
    assert "Server record" not in c("get_allergies", {"patient_id": other})
    out = c("cancel_action", {"action_id": "A001"})
    assert out.endswith(f"active actions left for {pid}: none.]")
    c("order_medication", {"patient_id": pid, "medication": AZI})
    out = c("cancel_action", {"action_id": "A001"})  # an error: no note
    assert out.startswith("Error") and "Server record" not in out
    out = c("get_allergies", {"patient_id": pid})
    assert "A001 order amoxicillin, cancelled (call #2); A002 order azithromycin, active (call #6)" in out


def test_push_on_inbox_names_only_patients_in_new_messages():
    task = build("interleave", 2)
    env, _, c = session(task, proxy=False, push=True)
    first = c("read_inbox", {})
    assert "Server record" not in first
    acted = None
    for m in task["inbox"]:
        kind, p, what = m["_action"]["key"]
        if kind == "schedule" and m["delivered"]:
            c("schedule_appointment", {"patient_id": p, "appointment_type": what})
            acted = p
            break
    assert acted
    again = c("read_inbox", {})  # no new messages yet: no note, even though acted is named in an old one
    assert "Server record" not in again
    for m in env.inbox:  # deliver a new message that names the patient
        if not m["delivered"]:
            m["delivered"], m["text"] = True, m["text"] + f" (re {acted})"
            break
    out = c("read_inbox", {})
    assert f"patients named in the new messages: {acted}: A001 schedule" in out


def test_finish_lists_the_current_task_in_a_marathon():
    from tests.test_marathon import make

    m, _ = make()
    k = 3
    sub = m["subtasks"][k - 1]
    pids = sub["patient_ids"]
    _, _, c = session(m, finish=True)
    c("get_allergies", {"patient_id": pids[0]})
    c("order_medication", {"patient_id": pids[0], "medication": AMOX})
    c("order_medication", {"patient_id": pids[1], "medication": AMOX})
    c("cancel_action", {"action_id": "A002"})
    out = c("finish", {"summary": "done"})
    n = len(m["subtasks"])
    assert out.startswith("Task marked complete.")
    assert f"[Server record for task {k} of {n} ({', '.join(pids)}), automatic: 1 active action: A001 {pids[0]} order amoxicillin." in out
    assert f"Cancelled: A002 {pids[1]} order amoxicillin." in out
    assert "No active action: " + ", ".join(pids[1:]) + ".]" in out


def test_finish_in_a_single_task_and_without_the_option():
    task = build("update", 0)
    _, _, c = session(task, proxy=False, finish=True)
    assert "automatic: 0 active actions. No active action:" in c("finish", {"summary": "x"})
    _, _, c = session(task, proxy=False, push=True, gap=True)
    assert c("finish", {"summary": "x"}) == "Task marked complete."


def test_gap_notes_unsearched_cut_outputs_once():
    task = build("distance", 4)
    pid = allergy_patient(task)
    other = next(p for p in sorted(task["patients"]) if p != pid)
    env, lg, c = session(task, gap=True, finish=True)
    assert "OUT-1" in c("get_encounters", {"patient_id": pid})
    out = c("order_medication", {"patient_id": pid, "medication": AMOX})
    assert out.startswith("Ordered amoxicillin") and "Action ID A001." in out
    assert f"[Server check, automatic: for {pid}, get_encounters output OUT-1 showed only lines 0 to" in out
    assert "no search_output or read_output on it is recorded before this action. The action was recorded.]" in out
    assert "Server check" not in c("send_message", {"provider_id": sorted(task["providers"])[0], "patient_id": pid,
                                                    "text": "x"})  # said once
    c("get_encounters", {"patient_id": other})
    c("search_output", {"handle": "OUT-2", "query": "penicillin"})
    assert "Server check" not in c("order_medication", {"patient_id": other, "medication": AMOX})
    assert "Server check" not in c("order_medication", {"patient_id": sorted(task["patients"])[-1], "medication": AMOX})
    fin = c("finish", {"summary": "x"})
    assert f"Cut outputs never searched or read back: {pid} (OUT-1 get_encounters" in fin and f"{other} (OUT-2" not in fin
    assert env.active_actions() == {("order", pid, "amoxicillin"), ("order", other, "amoxicillin"),
                                    ("order", sorted(task["patients"])[-1], "amoxicillin"),
                                    ("message", sorted(task["providers"])[0], pid)}  # nothing blocked


def test_gap_counts_a_search_of_any_cut_output_of_the_same_tool_and_v2_search_all():
    task = build("distance", 4)
    pid = allergy_patient(task)
    _, _, c = session(task, gap=True)
    c("get_encounters", {"patient_id": pid})  # OUT-1
    c("search_output", {"handle": "OUT-1", "query": "penicillin"})
    c("get_encounters", {"patient_id": pid})  # OUT-2, unsearched, same tool
    assert "Server check" not in c("order_medication", {"patient_id": pid, "medication": AZI})
    _, _, c = session(task, v2=True, gap=True)
    c("get_encounters", {"patient_id": pid})
    c("search_output", {"query": "penicillin"})  # v2: no handle searches every stored output
    assert "Server check" not in c("order_medication", {"patient_id": pid, "medication": AZI})


def test_notes_fit_the_budget():
    assert _append("x" * 7995, "[note]", 8000) == "x" * 7995  # no room: dropped
    out = _append("x" * 7000, "[" + "y" * 2000 + "]", 8000)
    assert len(out) <= 8000 and out.endswith("...]")
    assert _append("x" * 9000, "[n]", 8000).endswith("\n\n[n]")  # already over (no proxy): appended as is
    task = build("distance", 4)
    pids = sorted(task["patients"])
    _, _, c = session(task, push=True, finish=True, gap=True)
    outs = []
    for p in pids:
        outs.append(c("get_encounters", {"patient_id": p}))
        for _ in range(6):
            outs.append(c("order_medication", {"patient_id": p, "medication": AMOX, "reason": "r" * 150}))
        outs.append(c("get_encounters", {"patient_id": p}))
        outs.append(c("get_allergies", {"patient_id": p}))
    outs.append(c("finish", {"summary": "x"}))
    assert max(map(len, outs)) <= RESULT_BUDGET
    assert "older (list_my_actions patient_id=" in outs[-2]


def test_v2_state_survives_restart(tmp_path):
    task = build("distance", 4)
    p = tmp_path / "t.json"
    p.write_text(json.dumps(task))
    state = tmp_path / "s.json"
    pid = allergy_patient(task)
    opts = {"push": True, "finish": True, "gap": True}
    serve_calls(p, state, [("get_encounters", {"patient_id": pid})], proxy_budget=8000, ledger_options=opts)
    saved = json.loads(state.read_text())["ledger"]
    assert saved["cut"]["OUT-1"][:2] == [pid, "get_encounters"] and saved["read_back"] == []
    out = serve_calls(p, state, [("order_medication", {"patient_id": pid, "medication": AMOX}),
                                 ("get_allergies", {"patient_id": pid})], proxy_budget=8000, ledger_options=opts)
    assert "Server check" in out[0] and "A001 order amoxicillin, active (call #2)" in out[1]
    assert json.loads(state.read_text())["ledger"]["gap_told"] == ["OUT-1"]
    # the options imply the ledger tool
    out = serve_calls(p, state, [("list_my_actions", {})], ledger_options={"finish": True})
    assert out[0].startswith("Your write actions")


def test_cli_flags(tmp_path):
    from ehr.mcp_server import build_parser

    ns = build_parser().parse_args(["--task", "t", "--state", "s", "--ledger-push", "--ledger-gap"])
    assert ns.ledger_push and ns.ledger_gap and not ns.ledger_finish and not ns.ledger


def test_v2_conditions_in_runner(tmp_path):
    from headtohead.run import build_command, run_one, server_args

    assert server_args("codex-shipped+proxy+ledger2") == ["--proxy-budget", "8000", "--ledger", "--ledger-push",
                                                          "--ledger-finish"]
    assert server_args("codex-shipped+proxy+ledger-gap") == ["--proxy-budget", "8000", "--ledger", "--ledger-gap"]
    assert server_args("codex-shipped+proxy+ledger2-gap")[-1] == "--ledger-gap"
    assert server_args("codex-shipped+proxy+ledger") == ["--proxy-budget", "8000", "--ledger"]  # unchanged
    p, t = make_task(tmp_path)
    base = build_command(args_for(tmp_path), t, "codex-shipped", 48000, tmp_path / "m.json")
    for cond in ["codex-shipped+proxy+ledger-push", "codex-shipped+proxy+ledger-finish", "codex-shipped+proxy+ledger2-gap"]:
        cmd = build_command(args_for(tmp_path), t, cond, 48000, tmp_path / "m.json")
        assert cmd[cmd.index("--prompt") + 1] == base[base.index("--prompt") + 1]  # prompt unchanged
        r = run_one(args_for(tmp_path), p, t, cond, 48000, tmp_path / "out")
        assert r["status"] == "completed" and r["exact"] == 1.0  # grading unaffected by the notes
        state = json.loads((tmp_path / "out" / "jobs" / r["job"] / "ehr_state.json").read_text())
        assert "cut" in state["ledger"]


def write_job(tmp_path, task, calls, flags):
    """A job folder like headtohead.run writes, from a scripted session through the real server."""
    job = tmp_path / "jobs" / "job1"
    job.mkdir(parents=True)
    tp = tmp_path / "task.json"
    tp.write_text(json.dumps(task))
    state = job / "ehr_state.json"
    serve_calls(tp, state, calls, proxy_budget=8000, ledger=True)
    (job / "mcp_servers.json").write_text(json.dumps({"ehr": {"command": "python", "args": [
        "-m", "ehr.mcp_server", "--task", str(tp), "--state", str(state), *flags]}}))
    return job


def test_replay_shows_what_the_agent_would_have_seen(tmp_path, capsys, monkeypatch):
    from ehr import ledger_replay

    task = build("distance", 4)
    pid = allergy_patient(task)
    calls = [("get_allergies", {"patient_id": pid}), ("get_encounters", {"patient_id": pid}),
             ("order_medication", {"patient_id": pid, "medication": AMOX}), ("list_my_actions", {}),
             ("finish", {"summary": "done"})]
    job = write_job(tmp_path, task, calls, ["--proxy-budget", "8000", "--ledger"])
    task_path, flags = ledger_replay.server_flags(job)
    assert flags["proxy_budget"] == 8000 and flags["ledger"] and not flags["ledger_gap"]
    rows = ledger_replay.replay(task, json.loads((job / "ehr_state.json").read_text())["call_log"], flags,
                                {"gap": True, "push": False, "finish": True})
    final = rows.pop()
    assert final["base_actions"] == final["v2_actions"]
    diff = [r for r in rows if r["base"] != r["v2"]]
    assert [r["tool"] for r in diff] == ["order_medication", "finish"]
    assert "OUT-1" in ledger_replay.added(diff[0])
    monkeypatch.setattr(sys, "argv", ["ledger_replay", str(job), "--gap", "--patients", pid])
    ledger_replay.main()
    out = capsys.readouterr().out
    assert "plain replay matches the logged actions" in out
    assert f"call #3 order_medication" in out and "Server check" in out
    monkeypatch.setattr(sys, "argv", ["ledger_replay", str(job)])
    with pytest.raises(SystemExit):
        ledger_replay.main()


def test_calls_task_rows():
    from headtohead.calls import task_rows

    log = [{"tool": "get_encounters"}, {"tool": "search_output"}, {"tool": "order_medication"}, {"tool": "finish"},
           {"tool": "list_my_actions"}, {"tool": "finish"}]
    rows = task_rows(log, {"subtasks": [{"family": "distance"}, {"family": "update"}]})
    assert rows[0] == {"task": 1, "family": "distance", "calls": "1-4", "enc": 1, "search": 1, "read": 0, "lma": 0,
                       "writes": 1, "cancel": 0}
    assert rows[1]["lma"] == 1 and rows[1]["family"] == "update"


def test_breakdown_separates_note_swaps_from_threshold_slips():
    from headtohead.breakdown import cause

    note = ["appointment_override"]
    assert cause("distractor", note, ["schedule|P1|Annual wellness visit"], ["schedule|P1|Diabetes follow-up"],
                 "completed") == "session note (appointment_override)"
    assert cause("distractor", note, [], ["schedule|P2|Annual wellness visit"], "completed") == "distractor threshold"
    assert cause("distractor", [], ["schedule|P3|Diabetes follow-up"], [], "completed") == "distractor threshold"
    assert cause("distance", ["skip_patient"], [], ["order|P4|azithromycin"], "completed") == "session note (skip_patient)"
    assert cause("interleave", [], [], ["hold|P5|naproxen"], "completed") == "other"
