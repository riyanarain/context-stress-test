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
