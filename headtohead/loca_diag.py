"""Why proxy conditions fail on LOCA-bench: JSON parse errors and cut outputs, per run.

For each LOCA run (latest row per job in each results folder), reads the last request the harness sent to the
model and counts JSON parse errors in tool outputs (SyntaxError, "Unexpected token", "Unexpected end of JSON",
"is not valid JSON"), proxy notes on cut outputs ("Output stored as OUT-n"), and how many responses called
read_output or search_output. Then summarizes pass rates with and without a parse error, by condition.

Only the last request is read, so an error dropped by compaction is not counted: the error counts are a floor.

Usage:
    python -m headtohead.loca_diag runs/loca ~/context-stress-test-json/runs/loca_paged --scale 128k
"""

from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import tarfile
from collections import defaultdict
from pathlib import Path

PARSE_ERROR = re.compile(r"syntaxerror|unexpected token|unexpected end of json|is not valid json")
STORED = re.compile(r"output stored as out-\d+")


def scan(run_dir: Path) -> dict | None:
    path = run_dir / "requests" / "bodies.tar.zst"
    if not path.exists():
        return None
    raw = subprocess.run(["zstd", "-dc", str(path)], capture_output=True, check=True).stdout
    last, calls = None, {"read_output": 0, "search_output": 0}
    with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
        for m in sorted((m for m in tf.getmembers() if m.isfile()), key=lambda m: m.name):
            d = json.loads(tf.extractfile(m).read())
            body = d.get("request")
            if not isinstance(body, dict) or "input" not in body:
                continue
            last = body["input"]
            resp = d.get("response")
            resp = resp if isinstance(resp, str) else json.dumps(resp)
            for k in calls:
                calls[k] += bool(re.search(k + r"\s*\(", resp))
    outs = " ".join(json.dumps(it) for it in (last or []) if "output" in it.get("type", "")).lower()
    return {"parse_errors": len(PARSE_ERROR.findall(outs)), "cut_outputs": len(STORED.findall(outs)), **calls}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="+", type=Path)
    ap.add_argument("--scale", default="128k")
    ap.add_argument("--json", type=Path, help="write one row per run")
    a = ap.parse_args()
    latest = {}
    for f in a.folders:
        for line in (f / "results.jsonl").read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("scale") == a.scale:
                    latest[(f.name, r["job"])] = r
    rows = []
    for (folder, _), r in sorted(latest.items()):
        c = scan(Path(r["run_dir"]))
        if c is not None:
            rows.append({"folder": folder, "task": r["task"], "state": r["state"], "harness": r["harness"],
                         "passed": float(r.get("accuracy") or 0) == 1, **c})
    if a.json:
        a.json.write_text("".join(json.dumps(r) + "\n" for r in rows))
    groups = defaultdict(list)
    for r in rows:
        groups[r["harness"]].append(r)

    def rate(rs):
        return f"{sum(r['passed'] for r in rs)}/{len(rs)}" if rs else "-"

    print(f"| condition ({a.scale}) | passed | runs with a parse error | passed, with error | passed, no error | "
          "used read_output |")
    print("|---|---|---|---|---|---|")
    for h, rs in sorted(groups.items()):
        err = [r for r in rs if r["parse_errors"]]
        ok = [r for r in rs if not r["parse_errors"]]
        print(f"| {h} | {rate(rs)} | {len(err)} | {rate(err)} | {rate(ok)} | "
              f"{sum(r['read_output'] > 0 for r in rs)} |")


if __name__ == "__main__":
    main()
