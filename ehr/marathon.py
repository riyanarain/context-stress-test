"""Marathon tasks: several EHR tasks run back to back in one agent session.

Like CHI-Bench's Marathon setting. Each marathon combines N subtasks (by default
two of each family, all at one level) into one EHR that holds every subtask's
patients, so context builds up across tasks. Subtasks use disjoint patients.
The same subtasks are also written as standalone tasks, so each condition can
be compared on identical work done one task at a time versus in one session.

The runner sends the first subtask as the prompt and each later one as a
follow-up message in the same session. Grading scores each subtask on the
actions for its own patients (ehr.grade.grade_subtasks).

Usage:
    python -m ehr.marathon --levels 0 2 --n-marathons 1 --out data/ehr
writes data/ehr/marathon/<id>.json and data/ehr/marathon_singles/<id>-s<k>-<family>.json
"""

from __future__ import annotations

import argparse
import copy
import json
import random
import re
from pathlib import Path

from ehr.families import BUILDERS, FAMILIES
from ehr.records import TODAY, load_providers, load_records, record_chars

SCOPE = {
    "update": [("Every patient in the system is being discharged today",
                "Every patient listed for this task is being discharged today")],
    "distractor": [("for every patient whose", "for every patient listed for this task whose")],
    "distance": [("Every patient in the system was diagnosed",
                  "Every patient listed for this task was diagnosed")],
    "interleave": [("Work through the clinician inbox and carry out every request.",
                    "Work through the clinician inbox and carry out every request about the patients listed for this task.")],
}


def scoped_instructions(family: str, text: str) -> str:
    for old, new in SCOPE[family]:
        if old not in text:
            raise ValueError(f"cannot scope {family} instructions")
        text = text.replace(old, new)
    return text


def subtask_prompt(k: int, n: int, sub: dict) -> str:
    return (f"Task {k} of {n}. Patients for this task: {', '.join(sub['patient_ids'])}.\n"
            f"{sub['instructions']}\nWhen this task is complete, call finish.")


def intro(n: int) -> str:
    return (f"You will receive {n} tasks, one at a time, in this session. All tasks use the same EHR system, which "
            f"holds the patients of every task. Each task names the patients it concerns. Act only on those patients "
            f"for that task, and do not undo work from earlier tasks unless a task tells you to.")


def renumber_ids(patients: dict) -> None:
    e_n = m_n = 0
    for pid in sorted(patients):
        for e in patients[pid]["encounters"]:
            e_n += 1
            e["id"] = f"E{e_n:05d}"
        for m in patients[pid]["medications"]:
            m_n += 1
            m["id"] = f"M{m_n:05d}"


def build_marathon(pool, specialties, families, level, n_patients, rng, marathon_id, max_obs):
    used: set[str] = set()
    singles, subtasks = [], []
    patients, providers, inbox, events = {}, {}, [], []
    for k, fam in enumerate(families, start=1):
        sub_pool = [p for p in pool if p["id"] not in used]
        sid = f"{marathon_id}-s{k}-{fam}"
        t = BUILDERS[fam](sub_pool, n_patients, level, rng, sid, max_obs, specialties)
        used |= set(t["patients"])
        singles.append(copy.deepcopy(t))

        # Make message IDs unique across subtasks, including references in message text.
        ren = {m["id"]: f"MSG{k}-{m['id'][3:]}" for m in t["inbox"]}
        pat = re.compile(r"\bMSG\d+\b")
        for m in t["inbox"]:
            m["id"] = ren[m["id"]]
            m["text"] = pat.sub(lambda x: ren.get(x.group(0), x.group(0)), m["text"])
            if "target" in m["_action"]:
                m["_action"]["target"] = ren[m["_action"]["target"]]
        for ev in t["events"]:
            ev["id"] = f"{ev['id']}-{k}"
            if ev["effect"]["type"] == "deliver_messages":
                ev["effect"]["ids"] = [ren[i] for i in ev["effect"]["ids"]]
                # Count writes from when the agent first reads the inbox, not from the start of the session.
                ev["trigger"]["start_tool"] = "read_inbox"

        patients.update(t["patients"])
        for dr, spec in t["providers"].items():
            providers.setdefault(dr, spec)
        inbox += t["inbox"]
        events += t["events"]
        subtasks.append({"subtask_id": sid, "family": fam, "level": level, "patient_ids": sorted(t["patients"]),
                         "message_ids": [m["id"] for m in t["inbox"]],
                         "instructions": scoped_instructions(fam, t["instructions"])})
    renumber_ids(patients)
    n = len(subtasks)
    marathon = {
        "task_id": marathon_id,
        "family": "marathon",
        "level": level,
        "today": TODAY,
        "instructions": intro(n) + "\n\n" + subtask_prompt(1, n, subtasks[0]),
        "follow_ups": [subtask_prompt(k, n, s) for k, s in enumerate(subtasks[1:], start=2)],
        "subtasks": subtasks,
        "patients": patients,
        "providers": providers,
        "inbox": inbox,
        "events": events,
        "metadata": {"n_subtasks": n, "n_patients": len(patients),
                     "env_chars": sum(record_chars(p) for p in patients.values()),
                     "env_tokens_approx": sum(record_chars(p) for p in patients.values()) // 4},
    }
    for s in singles:
        s["metadata"]["marathon_id"] = marathon_id
    return marathon, singles


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--synthea-dir", default="data/raw/synthea/csv")
    ap.add_argument("--out", default="data/ehr")
    ap.add_argument("--levels", nargs="+", type=int, default=[0, 2])
    ap.add_argument("--n-marathons", type=int, default=1, help="marathons per level")
    ap.add_argument("--families", nargs="+", default=FAMILIES * 2, help="subtask families, in order")
    ap.add_argument("--n-patients", type=int, default=5, help="patients per subtask (at least 5)")
    ap.add_argument("--max-obs", type=int, default=150)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    pool = load_records(args.synthea_dir)
    specialties = load_providers(args.synthea_dir)
    out = Path(args.out)
    (out / "marathon").mkdir(parents=True, exist_ok=True)
    (out / "marathon_singles").mkdir(parents=True, exist_ok=True)
    for level in args.levels:
        for i in range(args.n_marathons):
            mid = f"marathon-L{level}-{i:03d}"
            # Same seed at every level, so levels differ only in difficulty.
            rng = random.Random(f"{args.seed}-marathon-{i}")
            m, singles = build_marathon(pool, specialties, args.families, level, args.n_patients, rng, mid, args.max_obs)
            (out / "marathon" / f"{mid}.json").write_text(json.dumps(m))
            for s in singles:
                (out / "marathon_singles" / f"{s['task_id']}.json").write_text(json.dumps(s))
            print(f"{mid}: {m['metadata']['n_subtasks']} subtasks, {m['metadata']['n_patients']} patients, "
                  f"~{m['metadata']['env_tokens_approx']:,} tokens of records")


if __name__ == "__main__":
    main()
