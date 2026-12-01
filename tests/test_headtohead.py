import io
import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace

from ehr.families import BUILDERS
from ehr.grade_state import grade_state
from ehr.mcp_server import serve
from headtohead.run import job_id, report, run_one, usage_from_run_json
from tests.test_ehr import fake_pool

FAKE_OURS = str(Path(__file__).with_name("fake_ours.py"))


def make_task(tmp_path, family="update", level=2):
    t = BUILDERS[family](fake_pool(), 8, level, random.Random(f"h2h-{family}"), f"{family}-L{level}-000", 200, {})
    p = tmp_path / f"{t['task_id']}.json"
    p.write_text(json.dumps(t))
    return p, t


def test_mcp_server_protocol_in_process(tmp_path):
    p, t = make_task(tmp_path)
    state = tmp_path / "state.json"
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_patients", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_labs", "arguments": {"patient_id": "NOPE"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "bogus"},
    ]
    out = io.StringIO()
    serve(str(p), str(state), io.StringIO("\n".join(json.dumps(x) for x in lines) + "\n"), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3, 4, 5]  # no reply to the notification
    assert replies[0]["result"]["protocolVersion"] == "2024-11-05"
    assert len(replies[1]["result"]["tools"]) == 14
    assert "8 patients" in replies[2]["result"]["content"][0]["text"]
    assert replies[3]["result"]["isError"] is True
    assert replies[4]["error"]["code"] == -32601
    assert json.loads(state.read_text())["n_calls"] == 2


def args_for(tmp_path):
    return SimpleNamespace(ours_bin=FAKE_OURS, model="m", lane="subscription", reasoning_effort=None,
                           model_info_dir=None, borrow_model_info=None, wall_clock_s=60,
                           runs_root=str(tmp_path / "ours_runs"), python=sys.executable)


def test_run_one_end_to_end_with_fake_ours(tmp_path):
    p, t = make_task(tmp_path)
    out = tmp_path / "out"
    r = run_one(args_for(tmp_path), p, t, "codex-shipped", 16000, out)
    assert r["status"] == "completed" and r["exit_code"] == 0
    assert r["exact"] == 1.0 and r["finished"] and r["events_fired"] == r["events_total"] == 2
    assert r["usage"] == {"usage.input_tokens": 1234, "usage.output_tokens": 56}
    cfg = json.loads((out / "jobs" / job_id(t, "codex-shipped", 16000) / "mcp_servers.json").read_text())
    assert cfg["ehr"]["args"][:2] == ["-m", "ehr.mcp_server"]
    (out / "results.jsonl").write_text(json.dumps(r) + "\n")
    assert "codex-shipped" in report(out)


def test_agent_that_stops_early_is_graded_as_unfinished(tmp_path):
    p, t = make_task(tmp_path, "interleave", 0)
    r = run_one(args_for(tmp_path), p, t, "broken", 16000, tmp_path / "out")
    assert r["finished"] is False


def test_grade_state_without_state_file(tmp_path):
    p, t = make_task(tmp_path, "distance", 0)
    g = grade_state(p, tmp_path / "missing.json")
    assert g["exact"] == 0.0 and g["tool_calls"] == 0


def test_usage_walk():
    assert usage_from_run_json({"a": {"input_tokens": 3, "x": "y"}, "total_tokens": 9}) == {"a.input_tokens": 3, "total_tokens": 9}


def test_relative_out_dir_and_regrade(tmp_path, monkeypatch):
    from headtohead.run import regrade

    monkeypatch.chdir(tmp_path)
    p, t = make_task(tmp_path)
    r = run_one(args_for(tmp_path), p, t, "codex-shipped", 48000, Path("rel_out"))
    cfg = json.loads((tmp_path / "rel_out" / "jobs" / r["job"] / "mcp_servers.json").read_text())["ehr"]["args"]
    assert Path(cfg[cfg.index("--state") + 1]).is_absolute()
    assert r["exact"] == 1.0
    # an old-style run whose state landed in the agent workspace is found on regrade
    out = tmp_path / "rel_out"
    jdir = out / "jobs" / r["job"]
    ws = Path(r["run_dir"]) / "workspace" / "runs" / "x"
    ws.mkdir(parents=True)
    (jdir / "ehr_state.json").rename(ws / "ehr_state.json")
    old = json.loads((jdir / "mcp_servers.json").read_text())
    old["ehr"]["args"][old["ehr"]["args"].index("--state") + 1] = "runs/x/ehr_state.json"
    (jdir / "mcp_servers.json").write_text(json.dumps(old))
    r["exact"] = 0.0
    (out / "results.jsonl").write_text(json.dumps(r) + "\n")
    regrade(out)
    assert json.loads((out / "results.jsonl").read_text())["exact"] == 1.0


def test_verify_variant_adds_checklist_and_keeps_harness(tmp_path):
    from headtohead.run import build_command, split_condition

    p, t = make_task(tmp_path)
    assert split_condition("codex-shipped+verify") == ("codex-shipped", "verify")
    cmd = build_command(args_for(tmp_path), t, "codex-shipped+verify", 48000, tmp_path / "m.json")
    assert cmd[cmd.index("--harness") + 1] == "codex-shipped"
    assert "Before you call finish" in cmd[cmd.index("--prompt") + 1]
    assert "+" not in cmd[cmd.index("--task") + 1]
    r = run_one(args_for(tmp_path), p, t, "codex-shipped+verify", 48000, tmp_path / "out")
    assert r["harness"] == "codex-shipped+verify" and r["status"] == "completed" and r["exact"] == 1.0


def test_schemahint_stacks_with_proxy_on_lab_harness(tmp_path):
    from headtohead.run import build_command, server_args

    _, t = make_task(tmp_path)
    cmd = build_command(args_for(tmp_path), t, "codex+schemahint+proxy", 48000, tmp_path / "m.json")
    assert cmd[cmd.index("--harness") + 1] == "codex"
    prompt = cmd[cmd.index("--prompt") + 1]
    assert 'Never give a list of types' in prompt and "Before you call finish" not in prompt
    assert server_args("codex+schemahint+proxy") == ["--proxy-budget", "8000"]
    assert server_args("codex+schemahint") == []


def test_server_resumes_after_restart(tmp_path):
    p, t = make_task(tmp_path, "interleave", 0)
    state = tmp_path / "state.json"
    call = lambda i, name, args: {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}}
    key = t["inbox"][0]["_action"]["key"]
    first = [call(1, "read_inbox", {})]
    if key[0] == "schedule":
        first.append(call(2, "schedule_appointment", {"patient_id": key[1], "appointment_type": key[2]}))
    elif key[0] == "hold":
        first.append(call(2, "hold_medication", {"patient_id": key[1], "medication": key[2]}))
    else:
        first.append(call(2, "order_medication", {"patient_id": key[1], "medication": key[2]}))
    serve(str(p), str(state), io.StringIO("\n".join(json.dumps(x) for x in first) + "\n"), io.StringIO())
    # a second server process on the same state keeps the earlier action and numbers new ones after it
    out = io.StringIO()
    serve(str(p), str(state), io.StringIO(json.dumps(call(3, "list_patients", {})) + "\n"), out)
    st = json.loads(state.read_text())
    assert len(st["actions"]) == 1 and st["n_calls"] == 3
    assert "NEW" not in json.dumps(st["inbox"][0].get("seen"))
