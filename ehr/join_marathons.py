"""Join existing marathons into one longer marathon (32, 48, ... subtasks).

There is no Synthea data on every machine, so this builds longer horizons from
marathons that already exist. Later marathons are renamed where they collide
with earlier ones: patient IDs they share, encounter and medication IDs, message
IDs and event IDs. Provider IDs must agree (same ID, same specialty).

Session notes: only the first marathon's notes are kept (given in tasks 1 to 3).
They keep applying for the whole session, so a note given in task 3 can change
what task 45 must do. Each note's "affects" list is recomputed over all subtasks.
The later marathons' own notes are dropped.

Usage:
    python -m ehr.join_marathons --inputs data/ehr_l4_long16/marathon/marathon-L4-000.json \
        data/ehr_l4_long16/marathon/marathon-L4-001.json --task-id marathon32-L4-000 \
        --out data/ehr_l4_long32
writes data/ehr_l4_long32/marathon/<task-id>.json
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from ehr.env import EHREnv
from ehr.grade import RULES, apply_session_rules, subtask_view
from ehr.marathon import intro, subtask_prompt
from ehr.records import record_chars


def rename(m: dict, i: int, taken_patients: set[str], next_pid: list[int]) -> dict:
    """Return marathon m with IDs that could collide rewritten, as part number i (1-based)."""
    text = json.dumps(m)
    pmap = {}
    for pid in sorted(m["patients"]):
        if pid in taken_patients:
            while f"P{next_pid[0]:04d}" in taken_patients or f"P{next_pid[0]:04d}" in m["patients"]:
                next_pid[0] += 1
            pmap[pid] = f"P{next_pid[0]:04d}"
            next_pid[0] += 1
    if i > 1:
        text = re.sub(r"\b(P\d{4})\b", lambda x: pmap.get(x.group(1), x.group(1)), text)
        text = re.sub(r"\bE(\d{5})\b", lambda x: f"E{i}{x.group(1)}", text)
        text = re.sub(r"\bM(\d{5})\b", lambda x: f"M{i}{x.group(1)}", text)
        text = re.sub(r"\bMSG(\d+)-(\d+)\b", lambda x: f"MSG{x.group(1)}p{i}-{x.group(2)}", text)
        text = re.sub(r'"id": "(EV-[^"]+)"', lambda x: f'"id": "{x.group(1)}-p{i}"', text)
        text = re.sub(r'"subtask_id": "([^"]+)"', lambda x: f'"subtask_id": "p{i}-{x.group(1)}"', text)
    out = json.loads(text)
    out["_renamed_patients"] = pmap
    return out


def recompute_affects(marathon: dict, rules: list[dict]) -> list[dict]:
    # Grading scores the final state, after timed events have fired, so work out which tasks a note
    # changes in that state too (new potassium results can add or remove messages to a prescriber).
    env = EHREnv(marathon)
    for ev in env.events:
        env._apply(ev["effect"])
    subs = marathon["subtasks"]
    base = [RULES[s["family"]](subtask_view(env, s)) for s in subs]
    kept = []
    for r in rules:
        r = {k: v for k, v in r.items() if k != "affects"}
        r["affects"] = [k for k in range(r["given_in"] + 1, len(subs) + 1)
                        if apply_session_rules(base[k - 1], k, [r]) != base[k - 1]]
        if r["affects"]:
            kept.append(r)
    return kept


def join(parts: list[dict], task_id: str) -> dict:
    taken: set[str] = set()
    next_pid = [5000]
    subtasks, patients, providers, inbox, events, renamed = [], {}, {}, [], [], {}
    for i, m in enumerate(parts, start=1):
        r = rename(m, i, taken, next_pid)
        for dr, spec in r["providers"].items():
            if providers.get(dr, spec) != spec:
                raise SystemExit(f"provider {dr} has two specialties: {providers[dr]} vs {spec}")
            providers[dr] = spec
        if set(r["patients"]) & set(patients):
            raise SystemExit("patient IDs still collide after renaming")
        patients.update(r["patients"])
        taken |= set(r["patients"])
        inbox += r["inbox"]
        events += r["events"]
        subtasks += r["subtasks"]
        if r["_renamed_patients"]:
            renamed[r["task_id"] + f" (part {i})"] = r["_renamed_patients"]
    ids = [m["id"] for m in inbox] + [e["id"] for e in events] + [s["subtask_id"] for s in subtasks]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate message, event or subtask IDs after joining")
    n = len(subtasks)
    marathon = {
        "task_id": task_id,
        "family": "marathon",
        "level": parts[0]["level"],
        "today": parts[0]["today"],
        "subtasks": subtasks,
        "patients": patients,
        "providers": providers,
        "inbox": inbox,
        "events": events,
        "metadata": {"n_subtasks": n, "n_patients": len(patients),
                     "env_chars": sum(record_chars(p) for p in patients.values()),
                     "env_tokens_approx": sum(record_chars(p) for p in patients.values()) // 4,
                     "joined_from": [p["task_id"] for p in parts], "renamed_patients": renamed},
    }
    rules = recompute_affects(marathon, parts[0].get("session_rules", []))
    marathon["session_rules"] = rules
    if parts[0].get("tool_options"):
        marathon["tool_options"] = parts[0]["tool_options"]
    marathon["instructions"] = intro(n) + "\n\n" + subtask_prompt(1, n, subtasks[0], rules)
    marathon["follow_ups"] = [subtask_prompt(k, n, s, rules) for k, s in enumerate(subtasks[1:], start=2)]
    return marathon


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inputs", nargs="+", required=True, help="marathon files, in session order")
    ap.add_argument("--task-id", required=True)
    ap.add_argument("--out", required=True, help="folder; the marathon goes in <out>/marathon/")
    args = ap.parse_args()
    parts = [json.loads(Path(p).read_text()) for p in args.inputs]
    m = join(parts, args.task_id)
    dest = Path(args.out) / "marathon" / f"{args.task_id}.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(m))
    md = m["metadata"]
    print(f"{dest}: {md['n_subtasks']} subtasks, {md['n_patients']} patients, ~{md['env_tokens_approx']:,} tokens, "
          f"{len(m['inbox'])} messages, {len(m['events'])} events")
    for r in m["session_rules"]:
        print(f"  note given in task {r['given_in']} ({r['type']}) affects tasks {r['affects']}")
    for part, pm in md["renamed_patients"].items():
        print(f"  renamed in {part}: {pm}")


if __name__ == "__main__":
    main()
