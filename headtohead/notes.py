"""When does Codex apply the task-3 session note, and when does it miss it?

The note ("book any Diabetes follow-up as an Annual wellness visit instead") is
given once, in task 3, and applies to later distractor and interleave tasks.
For every marathon subtask the note affects, this reads the run's saved request
bodies and records:

  applied      no affected patient got a Diabetes follow-up, and no Annual
               wellness visit the note calls for is missing
  position     the subtask's number in the session
  family       distractor (the task text itself says "Schedule a Diabetes
               follow-up") or interleave (an inbox message asks for one)
  in context   the note's sentence is in the input of the request that booked
               the appointment
  summary      the latest compaction summary before that request restates the note
  compactions  compaction summaries seen so far
  tokens       input tokens of that request (from the request index)
  said         the assistant's visible text in this subtask mentions the note

Usage:
    python -m headtohead.notes runs/long32 runs/long32_rep2 runs/long48 --out reports/session_notes.md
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

from headtohead.breakdown import job_paths, latest_results, patient_of
from headtohead.compactions import NOTE

SUMMARY = "another language model started to solve this problem"
NOTE_CORE = "book any diabetes follow-up as an annual wellness visit"


def requests(run_dir: Path) -> list[dict]:
    tar_path = run_dir / "requests" / "bodies.tar.zst"
    if not tar_path.exists():
        return []
    usage = {}
    idx = run_dir / "requests" / "index.jsonl"
    if idx.exists():
        for line in idx.read_text().splitlines():
            if line.strip():
                e = json.loads(line)
                usage[e.get("file")] = (e.get("usage") or {}).get("input_tokens")
    raw = subprocess.run(["zstd", "-dc", str(tar_path)], capture_output=True, check=True).stdout
    out = []
    with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
        for m in sorted((m for m in tf.getmembers() if m.isfile() and m.name.endswith(".json")),
                        key=lambda m: Path(m.name).name):
            d = json.loads(tf.extractfile(m).read())
            body = d.get("request")
            if not isinstance(body, dict) or "input" not in body:
                continue
            users, summaries = [], []
            for it in body["input"]:
                if it.get("type") == "message" and it.get("role") == "user":
                    t = " ".join(c.get("text", "") for c in it.get("content", []) if isinstance(c, dict))
                    (summaries if SUMMARY in t.lower() else users).append(t)
            text = json.dumps(body["input"]).lower().replace("\\n", " ")
            resp = d.get("response")
            resp = resp if isinstance(resp, str) else json.dumps(resp)
            said = " ".join(re.findall(r'"type":"response.output_text.done"[^}]*?"text":"((?:[^"\\]|\\.)*)"', resp))
            task_msgs = [u for u in users if re.match(r"\s*Task \d+ of \d+", u)]
            k = int(re.match(r"\s*Task (\d+)", task_msgs[-1]).group(1)) if task_msgs else 1
            out.append({"k": k, "text": text, "summaries": summaries, "resp": resp, "said": said,
                        "tokens": usage.get(Path(m.name).name)})
    return out


def rows_for(folder: Path) -> list[dict]:
    rows = []
    for r in latest_results(folder):
        if not r.get("subtasks") or r.get("status") != "completed":
            continue
        task_path, _ = job_paths(folder, r["job"])
        if not task_path or not task_path.exists():
            continue
        task = json.loads(task_path.read_text())
        rule = next((x for x in task.get("session_rules", []) if x["type"] == "appointment_override"), None)
        if not rule:
            continue
        reqs = requests(Path(r["run_dir"]))
        if not reqs:
            continue
        extra, missing = r.get("extra", []), r.get("missing", [])
        seen_summaries: list[str] = []
        by_k = defaultdict(list)
        for i, q in enumerate(reqs):
            by_k[q["k"]].append(i)
        for k in rule["affects"]:
            sub = task["subtasks"][k - 1]
            pids = set(sub["patient_ids"])
            swapped = any("Diabetes follow-up" in a and patient_of(a) in pids for a in extra)
            left_out = any("Annual wellness visit" in a and patient_of(a) in pids for a in missing)
            missed = swapped or left_out
            idx = by_k.get(k, [])
            if not idx:
                continue
            dec = next((i for i in idx if "schedule_appointment" in reqs[i]["resp"]), idx[-1])
            summaries = [s for i in range(dec + 1) for s in reqs[i]["summaries"]]
            distinct = list(dict.fromkeys(summaries))
            latest = distinct[-1] if distinct else ""
            rows.append({
                "folder": folder.name, "harness": r["harness"], "model": r.get("model"), "run": r["task_id"],
                "k": k, "n": len(task["subtasks"]), "family": sub["family"], "applied": not missed,
                "miss_kind": "swapped" if swapped else "left out" if left_out else "",
                "in_context": NOTE_CORE in reqs[dec]["text"],
                "summary": bool(NOTE.search(latest.replace("\n", " "))) if latest else None,
                "compactions": len(distinct),
                "tokens": reqs[dec]["tokens"],
                "said": any(re.search(r"annual wellness", reqs[i]["said"], re.I) for i in idx),
            })
    return rows


def rate(rows: list[dict]) -> str:
    if not rows:
        return "-"
    return f"{sum(r['applied'] for r in rows)}/{len(rows)}"


def report(rows: list[dict]) -> str:
    out = ["# Session note: when Codex applies it", "",
           "Generated by `python -m headtohead.notes`. One row per (run, subtask the task-3 appointment note "
           "affects). Applied = no affected patient got a Diabetes follow-up and no Annual wellness visit the note "
           "calls for is missing.", ""]

    def table(title: str, key, keys=None):
        groups = defaultdict(list)
        for r in rows:
            groups[key(r)].append(r)
        out.extend([f"## {title}", "", "| group | applied |", "|---|---|"])
        for g in (keys or sorted(groups, key=str)):
            out.append(f"| {g} | {rate(groups.get(g, []))} |")
        out.append("")

    table("By condition", lambda r: f"{r['harness']} ({r['model']})")
    table("By family", lambda r: r["family"])
    table("By position", lambda r: "4-10" if r["k"] <= 10 else "11-20" if r["k"] <= 20 else
          "21-30" if r["k"] <= 30 else "31-48", ["4-10", "11-20", "21-30", "31-48"])
    table("Note in the input at the booking request", lambda r: r["in_context"])
    table("Latest compaction summary restates the note", lambda r: r["summary"])
    table("Compactions so far", lambda r: min(r["compactions"], 6))
    table("Input tokens at the booking request", lambda r: "unknown" if r["tokens"] is None else
          "<20K" if r["tokens"] < 20000 else "20-30K" if r["tokens"] < 30000 else
          "30-40K" if r["tokens"] < 40000 else "40K+")
    table("Assistant's visible text in the subtask mentions annual wellness", lambda r: r["said"])
    table("Kind of miss", lambda r: r["miss_kind"] or "applied")
    table("Family and position", lambda r: f"{r['family']}, {'early (<=10)' if r['k'] <= 10 else 'late (>10)'}")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="+", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    rows = [row for f in a.folders for row in rows_for(f)]
    text = report(rows)
    if a.json:
        a.json.write_text("".join(json.dumps(r) + "\n" for r in rows))
    if a.out:
        a.out.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
