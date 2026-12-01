import json

from headtohead.breakdown import cause, report
from headtohead.run import run_one
from tests.test_headtohead import args_for
from tests.test_marathon import make


def test_cause_labels():
    assert cause("distance", [], [], ["order|P1|amoxicillin"], "completed") == "buried allergy"
    assert cause("distractor", ["appointment_override"], ["schedule|P2|Annual wellness visit"],
                 ["schedule|P2|Diabetes follow-up"], "completed") == "session note (appointment_override)"
    assert cause("update", [], ["hold|P3|lisinopril"], [], "error") == "crash or unfinished"
    assert cause("update", [], ["hold|P3|lisinopril"], [], "completed") == "action left out"


def test_breakdown_on_runs(tmp_path):
    m, _ = make()
    mp = tmp_path / "m.json"
    mp.write_text(json.dumps(m))
    out = tmp_path / "out"
    for h in ("codex-shipped+proxy", "broken"):
        r = run_one(args_for(tmp_path), mp, m, h, 48000, out)
        with (out / "results.jsonl").open("a") as f:
            f.write(json.dumps(r) + "\n")
    text = report([out])
    assert m["task_id"] in text.split("## Proxy tool use")[1]
    assert "## Every miss" in text
