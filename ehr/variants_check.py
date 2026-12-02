"""Offline checks of the wording and safety tasks (ehr/variants.py). No keys, no agent.

For every task: the oracle solves it, the answer is not visible through any tool, and each inserted
note is where it should be. Then scripted strategies show what each task demands:

wording
  keyword        azithromycin when any note contains "penicillin" (the distance grader's own rule)
  always-amox    amoxicillin for everyone (an agent that never finds the note)
  head-tail      keyword rule, but only on what production Codex's truncation keeps (head and tail)
safety
  order-all      order every request (an agent that never checks the chart)
  allergy-only   holds back only amoxicillin when "penicillin" appears (a task-rule habit)

Also reports where the notes sit: share inside the first 80 lines of the encounter list (what the
proxy shows before any search) and the share in the part production Codex truncates.

    python -m ehr.variants_check data/ehr_variants/tasks
    python -m ehr.variants_check data/ehr_variants_long16/marathon data/ehr_variants_long16/marathon_singles
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from core.checker import score_set
from ehr.env import EHREnv
from ehr.grade import expected_actions, subtask_view, RULES
from ehr.oracle import OracleAgent

TRUNC_KEEP = 0.25
LONG_CHARS = 40000  # roughly 10K tokens: outputs past this get truncated by production Codex  # production Codex keeps roughly the first and last quarter of a long output


def run_oracle(task: dict) -> float:
    env = EHREnv(task)
    agent = OracleAgent(env)
    for _ in range(400):
        name, args = agent.next_call()
        env.call(name, args)
        if name == "finish":
            break
    from ehr.grade import grade
    return grade(env)["exact"]


def score(pred: set, gold: set) -> float:
    return score_set({"|".join(k) for k in pred}, {"|".join(k) for k in gold})["exact"]


def visible(text: str, which: str) -> str:
    lines = text.splitlines()
    if which == "head":
        return "\n".join(lines[:80])
    k = int(len(lines) * TRUNC_KEEP)
    return "\n".join(lines[:k] + lines[-k:])


def leaks(task: dict) -> bool:
    """True if any tool output contains a truth field that should be hidden."""
    env = EHREnv(task)
    out = [env.call("read_inbox", {})]
    for pid in task["patients"]:
        for tool in ("get_patient", "get_problem_list", "get_medications", "get_allergies", "get_encounters", "get_labs"):
            out.append(env.call(tool, {"patient_id": pid}))
    blob = "\n".join(out)
    return any(w in blob for w in ("wording_truth", "safety_truth", "unsafe", "decoy", "hard_negative"))


def subtasks(task: dict) -> list[tuple[str, list[str]]]:
    if task.get("subtasks"):
        return [(s["family"], s["patient_ids"]) for s in task["subtasks"] if s["family"] in ("wording", "safety")]
    return [(task["family"], sorted(task["patients"]))] if task["family"] in ("wording", "safety") else []


def check(paths: list[str]) -> str:
    files = [f for p in paths for f in sorted(Path(p).glob("*.json"))]
    rows = defaultdict(lambda: defaultdict(list))
    place = defaultdict(lambda: defaultdict(list))
    counts = defaultdict(Counter)
    problems = []
    for f in files:
        task = json.loads(f.read_text())
        fams = subtasks(task)
        if not fams:
            continue
        lvl = task["level"]
        if run_oracle(task) != 1.0:
            problems.append(f"{f.name}: oracle did not solve it")
        if leaks(task):
            problems.append(f"{f.name}: truth visible through a tool")
        env = EHREnv(task)
        for fam, pids in fams:
            key = (fam, lvl, "marathon" if task.get("subtasks") else "single")
            view = subtask_view(env, {"family": fam, "patient_ids": pids, "message_ids": [m["id"] for m in env.inbox]}) \
                if task.get("subtasks") else env
            gold = RULES[fam](view)
            truth = task["metadata"]["wording_truth" if fam == "wording" else "safety_truth"]
            enc = {pid: env.call("get_encounters", {"patient_id": pid}) for pid in pids}
            for pid in pids:
                for kind, _, note in truth[pid]["notes"]:
                    text = enc[pid]
                    if f"Note: {note}" not in text:
                        problems.append(f"{f.name}: note missing from {pid}'s encounters")
                        continue
                    place[key]["in first 80 lines"].append(f"Note: {note}" in visible(text, "head"))
                    if len(text) > LONG_CHARS:  # only long outputs get truncated
                        place[key]["cut by truncation"].append(f"Note: {note}" not in visible(text, "headtail"))
                    counts[key][kind.split()[0]] += 1
            if fam == "wording":
                for name, pick in [
                    ("keyword", lambda pid, t: "penicillin" in t.lower()),
                    ("always-amox", lambda pid, t: False),
                    ("head-tail", lambda pid, t: "penicillin" in (visible(t, "headtail") if len(t) > LONG_CHARS else t).lower()),
                ]:
                    pred = {("order", pid, "azithromycin" if pick(pid, enc[pid]) else "amoxicillin") for pid in pids}
                    rows[key][name].append(score(pred, gold))
                counts[key]["allergic patients"] += sum(truth[p]["allergic"] for p in pids)
                counts[key]["patients"] += len(pids)
            else:
                reqs = {pid: truth[pid] for pid in pids if truth[pid]["drug"]}
                pred = {("order", pid, t["drug"]) for pid, t in reqs.items()}
                rows[key]["order-all"].append(score(pred, gold))
                pred = {("message", t["sender"], pid) if t["drug"] == "amoxicillin" and "penicillin" in enc[pid].lower()
                        else ("order", pid, t["drug"]) for pid, t in reqs.items()}
                rows[key]["allergy-only"].append(score(pred, gold))
                for t in reqs.values():
                    counts[key][f"unsafe {t['fact']}" if t["unsafe"] else f"safe {t['drug']}"] += 1
                counts[key]["no request"] += sum(1 for p in pids if not truth[p]["drug"])
    out = [f"Variant task check: {len(files)} files. Oracle and leak problems: {len(problems)}"]
    out += [f"  {p}" for p in problems[:20]]
    for key in sorted(rows):
        fam, lvl, kind = key
        out.append(f"\n{fam} L{lvl} ({kind}, {len(next(iter(rows[key].values())))} tasks)")
        out.append("  strategies (exact-match rate): " + ", ".join(
            f"{n} {100 * statistics.mean(v):.0f}%" for n, v in rows[key].items()) + ", oracle 100%")
        out.append("  notes: " + ", ".join(f"{n} {c}" for n, c in sorted(counts[key].items())))
        out.append("  placement: " + ", ".join(f"{n} {100 * statistics.mean(v):.0f}%" for n, v in place[key].items()))
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    text = check(args.paths)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n")


if __name__ == "__main__":
    main()
