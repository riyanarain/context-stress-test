"""ehr/devin_demo.py: the Devin config and commands it builds, and the isolation check (no Devin needed)."""

import json

from ehr.codex_demo import CONDITIONS
from ehr.devin_demo import devin_command, is_ehr_tool, tool_calls, write_config


def test_config_allows_only_ehr_tools(tmp_path):
    write_config(tmp_path, tmp_path / "t.json", tmp_path / "s.json", CONDITIONS["production"])
    perms = json.loads((tmp_path / ".devin" / "config.json").read_text())["permissions"]
    assert perms["allow"] == ["mcp__ehr__*"]
    for tool in ("read", "grep", "glob", "exec", "edit"):
        assert tool in perms["deny"]
    server = json.loads((tmp_path / ".devin" / "mcp_config.json").read_text())["mcpServers"]["ehr"]
    assert server["args"][:2] == ["-m", "ehr.mcp_server"] and "--proxy-budget" not in server["args"]


def test_proxy_condition_adds_proxy_flags(tmp_path):
    write_config(tmp_path, tmp_path / "t.json", tmp_path / "s.json", CONDITIONS["proxy"])
    args = json.loads((tmp_path / ".devin" / "mcp_config.json").read_text())["mcpServers"]["ehr"]["args"]
    assert "--proxy-budget" in args and "--proxy-patient-labels" in args and "--proxy-findable" in args


def test_command_first_and_continue(tmp_path):
    first = devin_command(tmp_path / "p.txt", tmp_path / "e.json", "m1", "devin")
    assert first[:2] == ["devin", "-p"] and "--continue" not in first
    assert first[first.index("--model") + 1] == "m1" and first[first.index("--permission-mode") + 1] == "normal"
    more = devin_command(tmp_path / "p.txt", tmp_path / "e.json", None, "devin", resume=True)
    assert "--continue" in more and "--model" not in more


def test_isolation_check_flags_non_ehr_tools(tmp_path):
    export = tmp_path / "e.json"
    export.write_text(json.dumps({"steps": [
        {"tool_calls": [{"function_name": "mcp__ehr__get_encounters"}, {"function_name": "search_output"}]},
        {"tool_calls": [{"function": {"name": "exec"}}]}]}))
    names = tool_calls(export)
    assert names == ["mcp__ehr__get_encounters", "search_output", "exec"]
    assert is_ehr_tool("mcp__ehr__get_encounters") and is_ehr_tool("search_output") and is_ehr_tool("ehr.finish")
    assert not is_ehr_tool("exec") and not is_ehr_tool("read") and not is_ehr_tool("mcp__other__get_encounters")
    assert tool_calls(tmp_path / "missing.json") == []
