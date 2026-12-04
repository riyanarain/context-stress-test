"""The offline demo shows the main result: truncation loses the buried allergy, the proxy does not."""

import json
import tempfile
from pathlib import Path

from ehr.demo import AMOX, AZITHRO, run_agent, truncate_middle
from ehr.ledger_demo import demo_task


def test_truncate_middle_keeps_head_and_tail():
    out = truncate_middle("a" * 100 + "b" * 100, 40)
    assert out.startswith("a" * 20) and out.endswith("b" * 20) and "truncated" in out
    assert truncate_middle("short", 40) == "short"


def test_demo_proxy_beats_truncation():
    task = demo_task()
    truth = {p: AZITHRO if any("penicillin" in e["note"].lower() for e in r["encounters"]) else AMOX
             for p, r in task["patients"].items()}
    assert AZITHRO in truth.values()
    with tempfile.TemporaryDirectory() as d:
        tp = Path(d) / "task.json"
        tp.write_text(json.dumps(task))
        trunc = run_agent("truncated", tp, Path(d) / "a.json", 8000, False)
        proxy = run_agent("proxy", tp, Path(d) / "b.json", 8000, False)
    assert proxy["decisions"] == truth and proxy["grade"]["exact"] == 1.0
    assert trunc["decisions"] != truth and trunc["grade"]["exact"] < 1.0
