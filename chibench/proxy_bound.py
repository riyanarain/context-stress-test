"""How much of production Codex's CHI-Bench failure could a lossless output proxy address?

The proxy (ehr/output_proxy.py) keeps every long tool output in full and lets the
agent search it. It can only help when Codex acted on a truncated output and
never went back for the rest. This script finds those cases in the public
production Codex trials and gives an upper bound on the failures they explain:

  - each failed trial is placed in one bucket: no truncation, truncation that was
    always followed by another access of the same source, or at least one
    unrecovered truncation of clinical evidence or policy text
  - an unrecovered truncation only counts toward the bound if the trial also
    failed a check in a category that missing information can cause (wrong
    decision, wrong field, weak rationale, inconsistent across stages)
  - within-task pass-rate gaps for unrecovered truncation
  - how other harnesses handle long outputs (from the audit CSV)

Usage:
    python -m chibench.proxy_bound data/raw/chibench-leaderboard/benchmarks/chi-bench/submissions \
        --audit data/chibench/audit_public.csv --out reports/chibench_proxy_bound.md
"""

from __future__ import annotations

import argparse
import csv
import statistics
from collections import defaultdict
from pathlib import Path

from chibench.codex_failures import APP, EVIDENCE_TOOLS, HB, PRODUCTION_CODEX, TRUNC, category, within_task
from chibench.trajectory import load_trial

CONTEXT_CATEGORIES = {"Wrong decision", "Wrong field in the record", "Weak rationale or evidence",
                      "Inconsistent across stages"}


def trunc_events(calls) -> list[dict]:
    """One row per truncated output: its source, whether it is evidence or policy, and whether it was re-accessed."""
    out = []
    for i, c in enumerate(calls):
        m = TRUNC.findall(c.output)
        if not m:
            continue
        docs = set(HB.findall(c.args_text))
        tools = {n for n in APP.findall(c.args_text) if n not in ("exec_command", "text")}
        key = docs or tools
        later = " ".join(x.args_text for x in calls[i + 1:])
        out.append({
            "kind": "policy" if docs else ("evidence" if tools & EVIDENCE_TOOLS else "other"),
            "hidden": sum(int(x) for x in m),
            "recovered": bool(key) and any(k in later for k in key),
        })
    return out


def trial_row(sub: str, path: Path) -> dict:
    t = load_trial(path)
    ev = trunc_events(t.calls)
    failed = t.scorecard.get("failed_checks") or []
    unrec = [e for e in ev if not e["recovered"] and e["kind"] in ("evidence", "policy")]
    return {
        "sub": sub, "domain": path.parent.name, "task": path.name.split("__")[0], "reward": t.reward,
        "categories": {category(c) for c in failed},
        "n_trunc": len(ev), "all_recovered": bool(ev) and all(e["recovered"] for e in ev),
        "unrec_evidence": sum(e["kind"] == "evidence" for e in unrec),
        "unrec_policy": sum(e["kind"] == "policy" for e in unrec),
        "unrec_hidden": sum(e["hidden"] for e in unrec),
    }


def load_rows(root: Path) -> list[dict]:
    rows = []
    for sub in PRODUCTION_CODEX:
        for d in sorted((root / sub / "trials").glob("*/*")):
            if (d / "result.json").exists():
                rows.append(trial_row(sub, d))
    return rows


def within_task_mean(rows, signal) -> float | None:
    by = defaultdict(lambda: ([], []))
    for r in rows:
        by[r["task"]][0 if signal(r) else 1].append(r["reward"])
    diffs = [statistics.mean(a) - statistics.mean(b) for a, b in by.values() if a and b]
    return statistics.mean(diffs) if diffs else None


def pct(a: int, b: int) -> str:
    return f"{a} ({a / b:.0%})" if b else "0"


def harness_table(audit_csv: Path) -> list[str]:
    by = defaultdict(list)
    with audit_csv.open() as f:
        for r in csv.DictReader(f):
            by[r["agent"]].append(r)
    L = ["| harness | trials | pass rate | trials with truncated outputs | trials with outputs saved to a file | saved outputs never opened |",
         "|---|---|---|---|---|---|"]
    for agent, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        n = len(rs)
        off = sum(int(r["offload_events"] or 0) for r in rs)
        never = sum(int(r["offload_never_read"] or 0) for r in rs)
        L.append(f"| {agent} | {n} | {statistics.mean(float(r['reward'] or 0) for r in rs):.0%} | "
                 f"{sum(int(r['truncation_events'] or 0) > 0 for r in rs) / n:.0%} | "
                 f"{sum(int(r['offload_events'] or 0) > 0 for r in rs) / n:.0%} | "
                 f"{f'{never} of {off}' if off else 'n/a'} |")
    return L


def report(rows: list[dict], audit_csv: Path | None) -> str:
    failed = [r for r in rows if r["reward"] == 0]
    nf = len(failed)
    unrec = lambda r: r["unrec_evidence"] + r["unrec_policy"] > 0
    b_none = [r for r in failed if r["n_trunc"] == 0]
    b_rec = [r for r in failed if r["n_trunc"] and not unrec(r)]
    b_unrec = [r for r in failed if unrec(r)]
    bound = [r for r in b_unrec if r["categories"] & CONTEXT_CATEGORIES]
    bound_ev = [r for r in bound if r["unrec_evidence"]]

    L = ["# How much of Codex's CHI-Bench failure could the output proxy address?\n",
         f"{len(rows)} public production Codex trials, {nf} failed. The proxy can only help where Codex acted on a "
         "truncated output and never accessed that source again, so we bucket each failed trial by what happened "
         "to its truncated outputs.\n",
         "| failed trials | count |", "|---|---|",
         f"| no tool output truncated | {pct(len(b_none), nf)} |",
         f"| truncated outputs, each followed by another access of the same source | {pct(len(b_rec), nf)} |",
         f"| at least one evidence or policy output truncated and never accessed again | {pct(len(b_unrec), nf)} |",
         f"| of those, also failed a check that missing information can cause | {pct(len(bound), nf)} |",
         f"| of those, the unrecovered output was clinical evidence (not only policy text) | {pct(len(bound_ev), nf)} |",
         "",
         f"Upper bound: the proxy could plausibly address at most {len(bound) / max(1, nf):.0%} of failed trials "
         f"({len(bound)} of {nf}); counting only unrecovered clinical evidence, {len(bound_ev) / max(1, nf):.0%}. "
         "It is an upper bound because an unrecovered truncation does not prove the missing text mattered, and "
         "trials often fail several checks for different reasons. Failures in the first two rows are out of "
         "reach for any fix that only restores lost tool output.\n",
         "## By domain\n",
         "| domain | failed trials | with unrecovered evidence or policy truncation | upper bound (also a context-related failed check) |",
         "|---|---|---|---|"]
    for dom in ("pa_provider", "pa_um", "cm"):
        fs = [r for r in failed if r["domain"] == dom]
        L.append(f"| {dom} | {len(fs)} | {pct(sum(unrec(r) for r in fs), len(fs))} | "
                 f"{pct(sum(r in bound for r in fs), len(fs))} |")

    hid = [r["unrec_hidden"] for r in rows if unrec(r)]
    gap = within_task_mean(rows, unrec)
    n_unrec = sum(unrec(r) for r in rows)
    gain = -gap * n_unrec if gap is not None and gap < 0 else 0.0
    base = statistics.mean(r["reward"] for r in rows)
    L += ["\n## Expected effect\n",
          f"Within the same task, trials with unrecovered truncation passed {-gap * 100:.0f} points less often. "
          f"If the proxy removed that whole gap for the {n_unrec} trials with unrecovered truncation, about "
          f"{gain:.0f} more trials would pass: from {base:.0%} to about {(base * len(rows) + gain) / len(rows):.0%}, "
          f"or about {gain / max(1, nf):.0%} of failures fixed. This is a rough estimate from correlational data, "
          "but it suggests a realistic effect well below the upper bound: lost context explains a real share of "
          "failures, not most of them."] if gap is not None else []
    L += ["\n## Unrecovered truncation and passing, within the same task\n",
          "| signal | pass-rate difference |", "|---|---|",
          f"| any unrecovered evidence or policy truncation | {within_task(rows, unrec)} |",
          f"| unrecovered clinical evidence truncation | {within_task(rows, lambda r: r['unrec_evidence'] > 0)} |",
          f"| unrecovered policy text truncation | {within_task(rows, lambda r: r['unrec_policy'] > 0)} |",
          "",
          f"Trials with unrecovered truncation: {sum(unrec(r) for r in rows)} of {len(rows)}, pass rate "
          f"{statistics.mean([r['reward'] for r in rows if unrec(r)] or [0]):.0%} against "
          f"{statistics.mean([r['reward'] for r in rows if not unrec(r)] or [0]):.0%} for the rest. Median tokens "
          f"never seen per such trial: {statistics.median(hid or [0]):,.0f}. Within-task differences compare "
          "Codex models on the same task, so model strength is partly mixed in."]
    if audit_csv and audit_csv.exists():
        L += ["\n## How other harnesses handle long outputs (all public trials)\n",
              "Codex truncates long tool outputs in place. Claude Code instead saves them to a file and tells "
              "the agent where it is, which is close to our proxy. Models differ across harnesses, so pass rates "
              "here do not isolate the harness.\n"] + harness_table(audit_csv)
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("submissions_dir")
    ap.add_argument("--audit", default="data/chibench/audit_public.csv")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    text = report(load_rows(Path(args.submissions_dir)), Path(args.audit))
    if args.out:
        Path(args.out).write_text(text)
        print(f"wrote {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
