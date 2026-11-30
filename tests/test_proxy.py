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
