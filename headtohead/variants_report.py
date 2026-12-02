"""Per-patient scores for the wording and safety tasks (ehr/variants.py).

A run's exact match is all or nothing over 8 patients. This scores each patient's decision instead:
a patient is right when none of the run's missing or extra actions is about that patient. Patients
are grouped by what their chart holds, from the truth stored in each task file:

wording  allergic, hard negative (not allergic), other allergy only, plain
safety   unsafe (pregnancy, anticoagulant, penicillin allergy), safe with a hard negative,
         safe with a decoy (a real fact that does not matter for the drug), safe plain

Runs that crashed or did not finish are listed separately and left out of the decision counts, and
the task-level table reports exact match with crashes counted as failures.

    python -m headtohead.variants_report runs/h2h_variants_quick runs/h2h_variants_long16 \\
        --tasks data/ehr_variants/tasks data/ehr_variants_long16/marathon
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path


def action_patient(a: str) -> str:
    parts = a.split("|")
    return parts[2] if parts[0] == "message" else parts[1]


def groups(task: dict) -> dict[str, str]:
    """pid -> group label for every wording or safety patient in the task."""
    md = task["metadata"]
    out = {}
    for pid, t in (md.get("wording_truth") or {}).items():
        kinds = {n[0] for n in t["notes"]}
        out[pid] = ("wording: allergic" if t["allergic"] else "wording: hard negative" if "hard_negative" in kinds
                    else "wording: other allergy only" if "other_allergy" in kinds else "wording: plain")
    for pid, t in (md.get("safety_truth") or {}).items():
        if not t["drug"]:
            continue
        kinds = {n[0].split()[0] for n in t["notes"]}
        out[pid] = (f"safety: unsafe ({t['fact']})" if t["unsafe"] else "safety: safe, hard negative"
                    if "hard_negatives" in kinds else "safety: safe, decoy" if "decoy" in kinds else "safety: safe, plain")
    return out


def load_tasks(dirs: list[str]) -> dict[str, dict]:
    return {json.loads(f.read_text())["task_id"]: json.loads(f.read_text())
            for d in dirs for f in Path(d).glob("*.json")}


def report(run_dirs: list[str], task_dirs: list[str]) -> str:
    tasks = load_tasks(task_dirs)
    dec = defaultdict(lambda: defaultdict(lambda: [0, 0]))  # harness -> group -> [right, total]
    exact = defaultdict(lambda: defaultdict(list))  # harness -> family -> [exact or 0]
    bad = []
    for d in run_dirs:
        f = Path(d) / "results.jsonl"
        if not f.exists():
            continue
        for line in f.read_text().splitlines():
            r = json.loads(line)
            task = tasks.get(r["task_id"])
            if not task:
                continue
            g = groups(task)
            if not g:
                continue
            fam = "marathon (wording subtasks)" if task.get("subtasks") else task["family"]
            ok = r.get("status") == "completed"
            if task.get("subtasks"):
                subs = [s for s in r.get("subtasks", []) if s["family"] == "wording"]
                exact[r["harness"]][fam] += [s["exact"] if ok else 0 for s in subs] or [0]
            else:
                exact[r["harness"]][fam].append(r.get("exact", 0) if ok else 0)
            if not ok:
                bad.append(f"{r['job']}: {r.get('status')}")
                continue
            wrong = {action_patient(a) for a in r.get("missing", []) + r.get("extra", [])}
            for pid, label in g.items():
                dec[r["harness"]][label][0] += pid not in wrong
                dec[r["harness"]][label][1] += 1
    hs = sorted(dec | exact)
    labels = sorted({l for h in dec.values() for l in h})
    out = ["Wording and safety tasks: per-patient decisions (finished runs only)\n",
           "group | " + " | ".join(hs), "---|" + "---|" * len(hs)]
    for l in labels:
        out.append(f"{l} | " + " | ".join(f"{dec[h][l][0]}/{dec[h][l][1]}" if dec[h][l][1] else "-" for h in hs))
    for fam_prefix in ("wording", "safety"):
        tot = [(sum(v[0] for k, v in dec[h].items() if k.startswith(fam_prefix)),
                sum(v[1] for k, v in dec[h].items() if k.startswith(fam_prefix))) for h in hs]
        out.append(f"**{fam_prefix} total** | " + " | ".join(f"{a}/{b}" if b else "-" for a, b in tot))
    fams = sorted({fm for h in exact.values() for fm in h})
    out += ["\nTask exact match (crashes and unfinished runs count as 0)\n", "family | " + " | ".join(hs),
            "---|" + "---|" * len(hs)]
    for fm in fams:
        out.append(f"{fm} | " + " | ".join(
            f"{sum(exact[h][fm]):.0f}/{len(exact[h][fm])}" if exact[h][fm] else "-" for h in hs))
    out.append("\nCrashed or unfinished: " + (", ".join(bad) if bad else "none"))
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--tasks", nargs="+", default=["data/ehr_variants/tasks", "data/ehr_variants_long16/marathon"])
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    text = report(args.runs, args.tasks)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n")


if __name__ == "__main__":
    main()
