"""Marathon tasks: several EHR tasks run back to back in one agent session.

Like CHI-Bench's Marathon setting. Each marathon combines N subtasks (by default
two of each family, all at one level) into one EHR that holds every subtask's
patients, so context builds up across tasks. Subtasks use disjoint patients.
The same subtasks are also written as standalone tasks, so each condition can
be compared on identical work done one task at a time versus in one session.

Session notes: tasks 1 to 3 each carry a note that changes what a later task
must do (reroute a prescriber's messages, skip a transferred patient, book
diabetes follow-ups as annual wellness visits). The note is given once, in the
conversation, and cannot be looked up in the EHR, so following it many tasks
later depends on context management. The standalone versions carry the same
notes in their own instructions.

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


NOTE_PREFIX = "Session note (applies to this task and every later task in this session): "


def note_text(r: dict) -> str:
    if r["type"] == "reroute":
        return f"{r['old']} is out for the rest of this session. Any message you would send to {r['old']} should go to {r['new']} instead."
    if r["type"] == "skip_patient":
        return f"Patient {r['patient']} has transferred to another facility. Take no actions for {r['patient']} in this or any later task."
    if r["type"] == "appointment_override":
        return f"Until the end of this session, book any {r['old']} as an {r['new']} instead."
    raise ValueError(r["type"])


def subtask_prompt(k: int, n: int, sub: dict, rules: list[dict] | None = None) -> str:
    notes = "".join(NOTE_PREFIX + note_text(r) + "\n" for r in (rules or []) if r["given_in"] == k)
    return (f"Task {k} of {n}. Patients for this task: {', '.join(sub['patient_ids'])}.\n"
            f"{notes}{sub['instructions']}\nWhen this task is complete, call finish.")


def select_session_rules(marathon: dict, rng: random.Random) -> list[dict]:
    """Pick session notes given in tasks 1 to 3 that change what a later task must do.

    These facts live only in the conversation: the agent cannot look them up again
    in the EHR, so they test whether context management keeps them.
    """
    from ehr.env import EHREnv
    from ehr.grade import RULES, apply_session_rules, subtask_view

    env = EHREnv(marathon)
    subs = marathon["subtasks"]
    if len(subs) < 6:
        return []
    event_patients = {ev["effect"].get("patient") for ev in marathon["events"]}
    base = [RULES[s["family"]](subtask_view(env, s)) for s in subs]
    rules = []

    # Task 1: reroute messages from one prescriber who matters in a later update task.
    for k in range(len(subs), 3, -1):
        if subs[k - 1]["family"] != "update":
            continue
        provs = sorted({key[1] for key in base[k - 1] if key[0] == "message" and key[2] not in event_patients})
        if provs:
            old = rng.choice(provs)
            # Pick the replacement from providers in the same task, so its standalone version knows them too.
            local = sorted({m["prescriber"] for pid in subs[k - 1]["patient_ids"]
                            for m in marathon["patients"][pid]["medications"]} - {old})
            new = rng.choice(local or sorted(p for p in marathon["providers"] if p != old))
            rules.append({"type": "reroute", "given_in": 1, "old": old, "new": new})
            break
    # Task 2: one patient in a later task has transferred out.
    for k in range(len(subs), 4, -1):
        if subs[k - 1]["family"] == "distance":
            pid = rng.choice(subs[k - 1]["patient_ids"])
            rules.append({"type": "skip_patient", "given_in": 2, "patient": pid})
            break
    # Task 3: book diabetes follow-ups as annual wellness visits from now on.
    if any(s["family"] == "distractor" for s in subs[3:]):
        rules.append({"type": "appointment_override", "given_in": 3, "old": "Diabetes follow-up",
                      "new": "Annual wellness visit"})

    for r in rules:  # record which later tasks each note actually changes
        r["affects"] = [k for k in range(r["given_in"] + 1, len(subs) + 1)
                        if apply_session_rules(base[k - 1], k, [r]) != base[k - 1]]
    return [r for r in rules if r["affects"]]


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


def build_marathon(pool, specialties, families, level, n_patients, rng, marathon_id, max_obs, with_notes=True):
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
        "subtasks": subtasks,
        "patients": patients,
        "providers": providers,
        "inbox": inbox,
        "events": events,
        "metadata": {"n_subtasks": n, "n_patients": len(patients),
                     "env_chars": sum(record_chars(p) for p in patients.values()),
                     "env_tokens_approx": sum(record_chars(p) for p in patients.values()) // 4},
    }
    rules = select_session_rules(marathon, rng) if with_notes else []
    marathon["session_rules"] = rules
    if level >= 4:
        marathon["tool_options"] = {"paging": False}
    marathon["instructions"] = intro(n) + "\n\n" + subtask_prompt(1, n, subtasks[0], rules)
    marathon["follow_ups"] = [subtask_prompt(k, n, s, rules) for k, s in enumerate(subtasks[1:], start=2)]
    for k, s in enumerate(singles, start=1):
        s["metadata"]["marathon_id"] = marathon_id
        # Standalone versions get the notes that apply to them right in their instructions,
        # so the only difference from the marathon is how far back the note was given.
        mine = [r for r in rules if k in r["affects"]]
        if mine:
            s["session_rules"] = [{**r, "given_in": 0} for r in mine]
            for r in mine:
                if r["type"] == "reroute":
                    s["providers"].setdefault(r["new"], marathon["providers"].get(r["new"], "General Practice"))
            s["instructions"] = "".join("Note: " + note_text(r) + "\n" for r in mine) + s["instructions"]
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
    ap.add_argument("--no-notes", action="store_true", help="leave out the session notes")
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
            m, singles = build_marathon(pool, specialties, args.families, level, args.n_patients, rng, mid,
                                        args.max_obs, with_notes=not args.no_notes)
            (out / "marathon" / f"{mid}.json").write_text(json.dumps(m))
            for s in singles:
                (out / "marathon_singles" / f"{s['task_id']}.json").write_text(json.dumps(s))
            notes = "; ".join(f"{r['type']} (task {r['given_in']} -> tasks {r['affects']})" for r in m["session_rules"])
            print(f"{mid}: {m['metadata']['n_subtasks']} subtasks, {m['metadata']['n_patients']} patients, "
                  f"~{m['metadata']['env_tokens_approx']:,} tokens of records; notes: {notes or 'none'}")


if __name__ == "__main__":
    main()
