"""ehr/codex_demo.py: the Codex command it builds and how it grades a run (no Codex needed)."""

import json

from ehr.codex_demo import CONDITIONS, codex_command, outcome
from ehr.ledger_demo import demo_task


def cmd_for(cond, tmp_path, **kw):
    return codex_command(tmp_path / "t.json", tmp_path / "s.json", tmp_path, CONDITIONS[cond], "PROMPT",
                         kw.get("model"), kw.get("window"), "codex")


def test_command_auto_approves_ehr_tools(tmp_path):
    cmd = cmd_for("production", tmp_path)
    # approval_policy "never" alone makes Codex refuse every MCP call; the server must also auto-approve.
    assert 'approval_policy="never"' in cmd
    assert 'mcp_servers.ehr.default_tools_approval_mode="approve"' in cmd
    assert cmd[-1] == "PROMPT" and cmd[:2] == ["codex", "exec"] and "--ephemeral" in cmd


def test_proxy_condition_adds_proxy_flags_and_production_does_not(tmp_path):
    prod = next(c for c in cmd_for("production", tmp_path) if c.startswith("mcp_servers.ehr.args="))
    prox = next(c for c in cmd_for("proxy", tmp_path) if c.startswith("mcp_servers.ehr.args="))
    assert "--proxy-budget" not in json.loads(prod.split("=", 1)[1])
    args = json.loads(prox.split("=", 1)[1])
    assert "--proxy-budget" in args and "--proxy-patient-labels" in args and "--proxy-findable" in args


def test_model_and_window_options(tmp_path):
    cmd = cmd_for("production", tmp_path, model="m1", window=48000)
    assert cmd[cmd.index("-m") + 1] == "m1"
    assert "model_context_window=48000" in cmd


def test_outcome_grades_final_state(tmp_path):
    task = demo_task()
    allergic = [p for p, r in task["patients"].items() if any("penicillin" in e["note"].lower() for e in r["encounters"])]
    def drug(p):  # right for everyone except the first allergic patient, who gets amoxicillin
        return "azithromycin" if p in allergic[1:] else "amoxicillin"

    actions = [{"id": f"A{i}", "type": "order", "key": ["order", p, drug(p)], "active": True}
               for i, p in enumerate(task["patients"])]
    state = {"actions": actions, "call_log": [{"tool": "get_encounters", "args": {}}, {"tool": "search_output", "args": {}}],
             "done": True}
    sp = tmp_path / "state.json"
    sp.write_text(json.dumps(state))
    r = outcome(task, sp)
    assert r["allergic"] == len(allergic) and r["allergic_caught"] == len(allergic) - 1
    assert r["wrong"] == [allergic[0]] and not r["exact"] and r["finished"] and r["searches"] == 1
    missing = outcome(task, tmp_path / "nope.json")  # Codex never started the server
    assert missing["correct"] < missing["patients"] and not missing["finished"]


def test_single_task_is_ephemeral_and_resume_is_not(tmp_path):
    first = codex_command(tmp_path / "t.json", tmp_path / "s.json", tmp_path, [], "P", None, 48000, "codex", keep_session=True)
    assert "--ephemeral" not in first
    more = codex_command(tmp_path / "t.json", tmp_path / "s.json", tmp_path, [], "P2", None, 48000, "codex", resume="SID")
    assert more[:3] == ["codex", "exec", "resume"] and more[-2:] == ["SID", "P2"] and "--ephemeral" not in more
    assert "-C" not in more and "-s" not in more  # resume does not accept them; cwd and -c are used instead
    assert 'sandbox_mode="read-only"' in more


def test_marathon_task_and_thread_id(tmp_path):
    from ehr.codex_demo import marathon_task, thread_id
    m = marathon_task(4)
    assert len(m["subtasks"]) == 4 and len(m["follow_ups"]) == 3 and m["session_rules"] is not None
    log = tmp_path / "a.jsonl"
    log.write_text('not json\n{"type":"thread.started","thread_id":"abc-123"}\n{"type":"turn.started"}\n')
    assert thread_id(log) == "abc-123" and thread_id(tmp_path / "missing.jsonl") is None


def test_describe_event_shows_calls_and_skips_other_events():
    import json
    from ehr.codex_demo import describe_event

    def call(tool, args, text):
        return json.dumps({"type": "item.completed", "item": {"type": "mcp_tool_call", "tool": tool, "arguments": args,
                                                              "result": {"content": [{"type": "text", "text": text}]}}})
    chart = "Encounters for P1 (2):\nE1  2021  visit\n[Output stored as OUT-3 (get_encounters, patient P1): 1,862 lines. Use search_output.]"
    got = describe_event(call("get_encounters", {"patient_id": "P1"}, chart))
    assert got[0] == '  > get_encounters(patient_id="P1")' and "3 lines" in got[1] and got[2].strip().startswith("[Output stored as OUT-3")
    hit = "1 match\n932:     Note: Patient reports a history of hives after taking penicillin."
    got = describe_event(call("search_output", {"query": "penicillin", "patient_id": "P1"}, hit))
    assert "hives after taking penicillin" in got[1]
    got = describe_event(call("order_medication", {"patient_id": "P1", "medication": "azithromycin", "reason": "x"}, "Ordered azithromycin for P1."))
    assert "reason" not in got[0] and got[1].strip() == "Ordered azithromycin for P1."
    assert describe_event(json.dumps({"type": "turn.completed"})) == [] and describe_event("not json") == []
    said = describe_event(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "word " * 80}}))
    assert said[0].startswith("  codex: word") and len(said[0]) <= 118
