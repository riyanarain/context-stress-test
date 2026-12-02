"""Which subtasks each condition missed, and why.

Reads one or more head-to-head result folders and lists every missed subtask
(marathons) or missed task (single runs) with its family, the session notes
that apply to it, and the actions that were missing or extra for its patients.
Each miss gets a likely cause:

  buried allergy        amoxicillin ordered for a patient with a penicillin allergy
  session note          a later task where a session note changed the answer,
                        and the wrong action is the one the note changes (for the
                        appointment and reroute notes: the same patient got the
                        other appointment type or recipient)
  distractor threshold  a distractor task where patients were scheduled or left
                        out with no appointment-type swap (a near-miss A1c or date)
  crash or unfinished   the run ended early and the subtask has no actions
  other                 anything else (read the actions)

It also counts how often proxy conditions used search_output and read_output.

Usage:
    python -m headtohead.breakdown runs/h2h_l4 runs/h2h_l4_long runs/h2h_l4_long16 runs/h2h_l4_long3 \
        --out reports/headtohead_breakdown.md
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def latest_results(out: Path) -> list[dict]:
    latest = {}
    path = out / "results.jsonl"
    if not path.exists():
        return []
    for line in path.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            latest[r["job"]] = r
    return list(latest.values())


def job_paths(out: Path, job: str) -> tuple[Path | None, Path | None]:
    cfg_path = out / "jobs" / job / "mcp_servers.json"
    if not cfg_path.exists():
        return None, None
    args = json.loads(cfg_path.read_text())["ehr"]["args"]
    task = Path(args[args.index("--task") + 1])
    state = Path(args[args.index("--state") + 1])
    if not state.is_absolute():
        state = out / "jobs" / job / "ehr_state.json"
    return task, state


def patient_of(action: str) -> str | None:
    return next((p for p in action.split("|") if p.startswith("P") and p[1:].isdigit()), None)


NOTE_HINTS = {  # session note type -> text found in the actions it changes
    "reroute": "message|",
    "skip_patient": "",  # any action for the skipped patient
    "appointment_override": "schedule|",
}


SWAP_NOTES = {"reroute", "appointment_override"}  # the note swaps one detail of an action for the same patient


def _swapped(hint: str, missing: list[str], extra: list[str]) -> bool:
    """Some patient has a missing and an extra action of this kind (other type or recipient)."""
    pm = {patient_of(a) for a in missing if hint in a}
    return any(patient_of(a) in pm for a in extra if hint in a)


def cause(family: str, notes: list[str], missing: list[str], extra: list[str], status: str) -> str:
    if not missing and not extra:
        return "none"
    if status not in ("completed", "unknown") and missing and not extra:
        return "crash or unfinished"
    if any("amoxicillin" in a for a in extra) and family in ("distance", "wording"):
        return "buried allergy"
    for n in notes:
        hint = NOTE_HINTS.get(n, None)
        if hint is None:
            continue
        if n in SWAP_NOTES:
            if _swapped(hint, missing, extra):
                return f"session note ({n})"
        elif any(hint in a for a in missing + extra):
            return f"session note ({n})"
    if family == "distractor" and all(a.startswith("schedule|") for a in missing + extra):
        return "distractor threshold"
    if missing and not extra:
        return "action left out"
    return "other"


def misses(out: Path) -> list[dict]:
    rows = []
    for r in latest_results(out):
        task_path, _ = job_paths(out, r["job"])
        task = json.loads(task_path.read_text()) if task_path and task_path.exists() else None
        base = {"folder": out.name, "harness": r["harness"], "model": r.get("model"), "run": r["task_id"],
                "status": r["status"]}
        if r.get("subtasks") and task:
            owner = {pid: k for k, sub in enumerate(task["subtasks"], start=1) for pid in sub["patient_ids"]}
            for s in r["subtasks"]:
                if s["exact"] >= 1:
                    continue
                k = s["index"]
                mis = [a for a in r.get("missing", []) if owner.get(patient_of(a)) == k]
                ext = [a for a in r.get("extra", []) if owner.get(patient_of(a)) == k]
                rows.append({**base, "subtask": k, "family": s["family"], "notes": s.get("session_rules", []),
                             "missing": mis, "extra": ext,
                             "cause": cause(s["family"], s.get("session_rules", []), mis, ext, r["status"])})
        elif not r.get("subtasks") and r.get("exact", 1) < 1:
            rows.append({**base, "subtask": None, "family": r["family"], "notes": [],
                         "missing": r.get("missing", []), "extra": r.get("extra", []),
                         "cause": cause(r["family"], [], r.get("missing", []), r.get("extra", []), r["status"])})
    return rows


def proxy_use(out: Path) -> list[tuple[str, int, int, int]]:
    rows = []
    for r in latest_results(out):
        if "proxy" not in r["harness"]:
            continue
        _, state = job_paths(out, r["job"])
        if not state or not state.exists():
            continue
        log = json.loads(state.read_text()).get("call_log", [])
        rows.append((r["task_id"], len(log), sum(c["tool"] == "search_output" for c in log),
                     sum(c["tool"] == "read_output" for c in log)))
    return rows


def report(folders: list[Path]) -> str:
    all_misses = [m for f in folders for m in misses(f)]
    L = ["# Head-to-head misses by cause\n",
         f"Folders: {', '.join(f.name for f in folders)}. One row per missed subtask (marathons) or missed task.\n",
         "## Counts\n"]
    by = defaultdict(Counter)
    for m in all_misses:
        by[(m["harness"], m["model"])][m["cause"]] += 1
    causes = sorted({c for v in by.values() for c in v})
    L += ["| condition | model | " + " | ".join(causes) + " | total |",
          "|---|---|" + "---|" * (len(causes) + 1)]
    for (h, model), cnt in sorted(by.items()):
        L.append(f"| {h} | {model} | " + " | ".join(str(cnt.get(c, 0)) for c in causes) + f" | {sum(cnt.values())} |")
    if not all_misses:
        L.append("\nNo misses.")
    L += ["\n## Every miss\n", "| folder | condition | run | subtask | family | session notes | cause | missing | extra |",
          "|---|---|---|---|---|---|---|---|---|"]
    for m in sorted(all_misses, key=lambda m: (m["harness"], m["folder"], m["run"], m["subtask"] or 0)):
        L.append(f"| {m['folder']} | {m['harness']} | {m['run']} | {m['subtask'] or ''} | {m['family']} | "
                 f"{', '.join(m['notes'])} | {m['cause']} | {'; '.join(m['missing'])} | {'; '.join(m['extra'])} |")
    use = [u for f in folders for u in proxy_use(f)]
    if use:
        L += ["\n## Proxy tool use\n", "| run | tool calls | search_output | read_output |", "|---|---|---|---|"]
        L += [f"| {t} | {n} | {s} | {r} |" for t, n, s, r in use]
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    text = report([Path(f) for f in args.folders if Path(f).exists()])
    if args.out:
        Path(args.out).write_text(text)
        print(f"wrote {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
