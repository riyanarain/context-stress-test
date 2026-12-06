"""Was the needed fact in the model's input when it got a patient wrong?

For every missed patient in the given result folders, this reads the run's saved
request bodies (each /responses request the harness sent to the model) and
puts the miss in one of four groups, after the ADAPT paper's coverage split:

  never shown         the fact never appeared in any request up to the decision
  shown, then lost    it appeared in an earlier request but not in the request
                      where the decision was made (dropped by compaction or
                      by the harness)
  in context          it was in the input of the decision request: the model
                      had it and decided wrong (judgment, not lost context)
  no fact             the miss has no single fact to look for (a threshold
                      slip, a left-out action, a crash)

The fact is the chart note that decides the patient (the buried allergy, or the
unsafe, decoy or hard-negative note in the wording and safety tasks) or, for a
session-note miss, the note's own sentence.

The decision request is the first request (within the subtask, for marathons)
whose response calls a write tool in code that names the patient. If no
response names the patient, the subtask's last request is used, and the row is
marked "decision request guessed".

Usage:
    python -m headtohead.coverage runs/variants_l4 runs/variants_floor_l4 runs/long32 --out reports/coverage.md
"""

from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import tarfile
from collections import Counter, defaultdict
from pathlib import Path

from headtohead.breakdown import job_paths, latest_results, misses, patient_of

WRITES = ("order_medication", "send_message", "schedule_appointment", "hold_medication", "cancel_action")
GROUPS = ("never shown", "shown, then lost", "in context", "no fact")


def norm(s: str) -> str:
    """Lowercase, drop quotes and backslashes (notes can come back JSON-escaped inside script output), squash space."""
    s = s.replace("\\n", " ").replace("\\t", " ")
    s = re.sub(r"[\\\"'\u2018\u2019\u201c\u201d]", "", s)
    return re.sub(r"\s+", " ", s).strip().lower()


def strings(x, out: list[str]) -> list[str]:
    if isinstance(x, str):
        out.append(x)
    elif isinstance(x, dict):
        for k, v in x.items():
            if k != "encrypted_content":
                strings(v, out)
    elif isinstance(x, list):
        for v in x:
            strings(v, out)
    return out


def load_requests(run_dir: Path) -> list[dict]:
    """Each request in order: input text (normalized), last user message, response text."""
    tar_path = run_dir / "requests" / "bodies.tar.zst"
    if not tar_path.exists():
        return []
    raw = subprocess.run(["zstd", "-dc", str(tar_path)], capture_output=True, check=True).stdout
    reqs = []
    with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
        members = sorted((m for m in tf.getmembers() if m.isfile() and m.name.endswith(".json")),
                         key=lambda m: Path(m.name).name)
        for m in members:
            d = json.loads(tf.extractfile(m).read())
            body = d.get("request") or {}
            if not isinstance(body, dict) or "input" not in body:
                continue
            inp = body["input"]
            users = [" ".join(strings(it.get("content"), [])) for it in inp
                     if it.get("type") == "message" and it.get("role") == "user"]
            users = [u for u in users if not u.lstrip().startswith("<environment_context>")]
            resp = d.get("response")
            resp = resp if isinstance(resp, str) else json.dumps(resp)
            reqs.append({"text": norm("\n".join(strings(inp, []))), "last_user": users[-1] if users else "",
                         "response": resp.replace("\\n", "\n").replace('\\"', '"')})
    return reqs


def subtask_of(req: dict, task: dict) -> int:
    """Marathon subtask a request belongs to, from the newest task message in its input."""
    m = re.search(r"Task (\d+) of \d+", req["last_user"])
    return int(m.group(1)) if m else 1


def facts_for(task: dict, pid: str, cause: str, notes: list[str]) -> list[tuple[str, set[str] | None]]:
    """Each fact is (text, anchors). A chart note only counts as shown for this patient when one of its anchors
    (the note's encounter ID or the patient ID) is printed close to it, since the same sentence can sit in
    several patients' charts. Session notes have no anchors."""
    meta = task.get("metadata") or {}
    if cause.startswith("session note"):
        kind = cause[cause.index("(") + 1:-1]
        rule = next((r for r in task.get("session_rules", []) if r["type"] == kind), None)
        if not rule:
            return []
        msgs = [task.get("instructions", "")] + list(task.get("follow_ups", []))
        msg = msgs[rule["given_in"] - 1] if rule["given_in"] - 1 < len(msgs) else ""
        m = re.search(r"Session note[^:]*:\s*(.+)", msg, re.S)
        return [(m.group(1).strip()[:80], None)] if m else []
    rec = (task.get("patients") or {}).get(pid) or {}
    encounters = rec.get("encounters", [])

    def anchored(text: str) -> tuple[str, set[str]]:
        ids = {e["id"].lower() for e in encounters if e.get("note") and norm(text)[:40] in norm(e["note"])}
        return text, ids | {pid.lower()}

    for key in ("safety_truth", "wording_truth"):
        truth = meta.get(key, {}).get(pid)
        if truth is not None:
            return [anchored(n[2]) for n in truth.get("notes", []) if n[0] != "other_allergy"]
    if cause != "buried allergy":
        return []
    return [anchored(e["note"]) for e in encounters if e.get("note") and re.search(r"penicillin", e["note"], re.I)]


PID = re.compile(r"\bp\d{4}\b")


def present(text: str, fact: tuple[str, set[str] | None]) -> bool:
    """The fact's text appears, and (for a chart note) belongs to this patient: its encounter ID is printed just
    before it, or the nearest patient ID printed above it is this patient's. Scripts often print a patient ID and
    then a list of bare notes, so the ID can be far above the note."""
    core = fact_core(fact[0])
    anchors = fact[1]
    start = text.find(core)
    while start != -1:
        if anchors is None:
            return True
        near = text[max(0, start - 300):start + len(core) + 100]
        if any(a in near for a in anchors if not a.startswith("p")):
            return True
        above = PID.findall(text[max(0, start - 40000):start])
        if above and above[-1] in anchors:
            return True
        start = text.find(core, start + 1)
    return False


def variant_cause(task: dict, pid: str, cause: str) -> str:
    """A clearer cause for wording and safety patients, from the task's stored truth."""
    meta = task.get("metadata") or {}
    s = meta.get("safety_truth", {}).get(pid)
    if s is not None:
        kinds = {n[0].split()[0] for n in s.get("notes", [])}
        if s["unsafe"]:
            return f"unsafe request missed ({s['fact']})"
        if "decoy" in kinds:
            return "safe request refused (decoy)"
        if "hard_negatives" in kinds:
            return "safe request refused (hard negative)"
        return "safe request, other error"
    w = meta.get("wording_truth", {}).get(pid)
    if w is not None:
        kinds = {n[0] for n in w.get("notes", [])}
        if w["allergic"]:
            return "buried allergy (reworded)"
        if "hard_negative" in kinds:
            return "not allergic, refused (hard negative)"
        return "not allergic, other error"
    return cause


def controls(folder: Path) -> list[dict]:
    """Patients with a deciding note that the run got right: was the note ever shown? Checks the matcher."""
    rows = []
    for r in latest_results(folder):
        task_path, _ = job_paths(folder, r["job"])
        if not task_path or not task_path.exists() or r.get("status") != "completed":
            continue
        task = json.loads(task_path.read_text())
        meta = task.get("metadata") or {}
        truth = {**meta.get("wording_truth", {}), **meta.get("safety_truth", {})}
        wrong = {patient_of(a) for a in r.get("missing", []) + r.get("extra", [])}
        targets = {}
        for pid, t in truth.items():
            notes = [n[2] for n in t.get("notes", []) if n[0] in ("positive",)]
            if notes and pid not in wrong:
                targets[pid] = [f for f in facts_for(task, pid, "", []) if f[0] in notes]
        if not targets:
            continue
        text = "\n".join(q["text"] for q in load_requests(Path(r.get("run_dir", ""))))
        for pid, notes in targets.items():
            rows.append({"folder": folder.name, "harness": r["harness"], "patient": pid,
                         "shown": any(present(text, f) for f in notes)})
    return rows


def fact_core(f: str) -> str:
    return norm(f)[:60]


def decision_request(reqs: list[dict], idx: list[int], pid: str) -> tuple[int, bool]:
    for i in idx:
        r = reqs[i]["response"]
        if pid in r and any(w in r for w in WRITES):
            return i, False
    return idx[-1], True


def classify(folder: Path) -> list[dict]:
    rows = []
    jobs = {r["job"]: r for r in latest_results(folder)}
    by_job = defaultdict(list)
    for m in misses(folder):
        job = next((j for j, r in jobs.items() if r["task_id"] == m["run"] and r["harness"] == m["harness"]), None)
        by_job[job].append(m)
    for job, ms in by_job.items():
        r = jobs.get(job)
        task_path, _ = job_paths(folder, job) if job else (None, None)
        if not r or not task_path or not task_path.exists():
            continue
        task = json.loads(task_path.read_text())
        reqs = load_requests(Path(r.get("run_dir", "")))
        for m in ms:
            pids = sorted({patient_of(a) for a in m["missing"] + m["extra"]} - {None})
            for pid in pids:
                row = {"folder": folder.name, "harness": m["harness"], "run": m["run"], "subtask": m["subtask"],
                       "family": m["family"], "cause": m["cause"], "patient": pid, "group": "no fact",
                       "guessed": False, "fact": "",
                       "actions": "; ".join(a for a in m["missing"] + m["extra"] if patient_of(a) == pid)}
                row["cause"] = variant_cause(task, pid, m["cause"])
                facts = facts_for(task, pid, m["cause"], m["notes"])
                if m["cause"] == "crash or unfinished" or not facts or not reqs:
                    if not reqs and facts:
                        row["group"] = "no request bodies"
                    rows.append(row)
                    continue
                row["fact"] = facts[0][0][:70]
                idx = [i for i, q in enumerate(reqs)
                       if m["subtask"] is None or subtask_of(q, task) == m["subtask"]] or list(range(len(reqs)))
                d, guessed = decision_request(reqs, idx, pid)
                row["guessed"] = guessed
                in_dec = any(present(reqs[d]["text"], f) for f in facts)
                before = any(present(reqs[i]["text"], f) for i in range(d) for f in facts)
                row["group"] = "in context" if in_dec else "shown, then lost" if before else "never shown"
                rows.append(row)
    return rows


def short(h: str) -> str:
    return (h.replace("codex-shipped+proxy3p+findable+ledger2", "all changes")
             .replace("codex-shipped+proxy3p", "proxy + search").replace("codex-shipped+proxy", "proxy")
             .replace("codex-shipped", "production").replace("codex+schemahint", "lab + hint")
             .replace("codex", "lab"))


def report(rows: list[dict]) -> str:
    out = ["# Coverage of missed patients: lost context or judgment", "",
           "Generated by `python -m headtohead.coverage`. One row per missed patient. Groups: never shown, shown then "
           "lost before the decision, in context at the decision (the model had the fact), and no fact to look for.",
           ""]
    for folder in dict.fromkeys(r["folder"] for r in rows):
        fr = [r for r in rows if r["folder"] == folder]
        out += [f"## {folder}", "", "| condition | " + " | ".join(GROUPS) + " | total |",
                "|---" * (len(GROUPS) + 2) + "|"]
        for h in dict.fromkeys(r["harness"] for r in fr):
            c = Counter(r["group"] for r in fr if r["harness"] == h)
            out.append(f"| {short(h)} | " + " | ".join(str(c[g]) for g in GROUPS) + f" | {sum(c.values())} |")
        out.append("")
    out += ["## Totals by cause", "", "| cause | " + " | ".join(GROUPS) + " |", "|---" * (len(GROUPS) + 1) + "|"]
    for cause in sorted({r["cause"] for r in rows}):
        c = Counter(r["group"] for r in rows if r["cause"] == cause)
        out.append(f"| {cause} | " + " | ".join(str(c[g]) for g in GROUPS) + " |")
    out += ["", "## Every missed patient", "",
            "| folder | condition | run | subtask | cause | patient | group | guessed | fact |",
            "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['folder']} | {short(r['harness'])} | {r['run']} | {r['subtask'] or ''} | {r['cause']} | "
                   f"{r['patient']} | {r['group']} | {'yes' if r['guessed'] else ''} | {r['fact'].replace('|', '/')} |")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="+", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--json", type=Path, help="also write every row as JSON lines")
    ap.add_argument("--controls", action="store_true",
                    help="also check correct decisions on wording and safety patients with a positive note")
    a = ap.parse_args()
    rows = [row for f in a.folders for row in classify(f)]
    text = report(rows)
    if a.controls:
        ctl = [c for f in a.folders for c in controls(f)]
        lines = ["", "## Check: correct decisions on patients with a positive note", "",
                 "If the matcher works, a condition that searched should show nearly every note it got right.", "",
                 "| folder | condition | right | note shown | note never shown |", "|---|---|---|---|---|"]
        for key in dict.fromkeys((c["folder"], c["harness"]) for c in ctl):
            cs = [c for c in ctl if (c["folder"], c["harness"]) == key]
            n = sum(c["shown"] for c in cs)
            lines.append(f"| {key[0]} | {short(key[1])} | {len(cs)} | {n} | {len(cs) - n} |")
        text += "\n".join(lines) + "\n"
    if a.json:
        a.json.write_text("".join(json.dumps(r) + "\n" for r in rows))
    if a.out:
        a.out.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
