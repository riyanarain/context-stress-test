"""Where production Codex breaks on CHI-Bench: failure groups and context signals.

Reads the public leaderboard trials of production Codex runs and reports:
  - pass rate per model
  - failed-check groups per domain, mapped to failure categories
  - which tool outputs Codex truncated, and whether it went back for them
  - within-task comparisons of passing for those context signals

Usage:
    python -m chibench.codex_failures data/raw/chibench-leaderboard/benchmarks/chi-bench/submissions \
        --out reports/codex_failures_data.md
"""

from __future__ import annotations

import argparse
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from chibench.trajectory import load_trial

# Stock Codex only. The gpt-5.5 prior-authorization entry (2026-06-09-pa-codex-agent-gpt-5-5) is a
# third-party agent built on Codex with added operating guidance, so it is not production Codex.
PRODUCTION_CODEX = [
    "2026-07-24-gpt-5-6-sol-codex",
    "2026-07-24-gpt-5-6-terra-codex",
    "2026-07-24-gpt-5-6-luna-codex",
]
APP = re.compile(r"tools\.(?:mcp__[\w-]+__)?(\w+)\(")
HB = re.compile(r"managed-care-operations-handbook/([\w./-]+?\.md)")
TRUNC = re.compile(r"truncated output \(original token count: (\d+)\)")
EVIDENCE_TOOLS = {"chart_get_patient_chart_by_patient", "cm_chart_get_chart_data", "review_get_md_review_data",
                  "review_get_nurse_review_data", "payer_intake_hub_get_intake_case", "docs_list_case_documents",
                  "triage_get"}

# Failed-check name -> failure category (first match wins).
CATEGORIES = [
    ("Wrong decision", re.compile(r"final_decision|final_action|decision_matches|review_decision|target_status|"
                                  r"disposition_matches|route_matches|outcome_selection|recommendation|case_status")),
    ("Workflow left incomplete", re.compile(r"signed_off|packet_absent|_exists|record_exists|request_exists|"
                                            r"result_recorded|determination_present|letter_types|completed|audit")),
    ("Wrong field in the record", re.compile(r"site_of_service|procedure_code|diagnosis_codes|service_type|"
                                             r"required_documents|structure|required_sections")),
    ("Weak rationale or evidence", re.compile(r"rationale|judge\.(md_review|nurse_review|provider_pre_submission)|"
                                              r"payer_policy_alignment|provider_policy_alignment|summary_fidelity")),
    ("Inconsistent across stages", re.compile(r"stage_coherence|cross\.|forward_transitions")),
    ("Weak patient or peer communication", re.compile(r"outreach|assessment\.quality|care_plan\.quality|p2p|"
                                                      r"chart_review")),
]


def category(check: str) -> str:
    for name, pat in CATEGORIES:
        if pat.search(check):
            return name
    return "Other"


def trial_row(sub: str, path: Path) -> dict:
    t = load_trial(path)
    calls = t.calls
    trunc_kinds = Counter()
    hidden = 0
    events = []  # one per truncated output: was the same source accessed again later?
    for i, c in enumerate(calls):
        m = TRUNC.findall(c.output)
        if not m:
            continue
        hidden += sum(int(x) for x in m)
        docs = set(HB.findall(c.args_text))
        tools = {n for n in APP.findall(c.args_text) if n not in ("exec_command", "text")}
        trunc_kinds["handbook" if docs else (sorted(tools)[0] if tools else c.name)] += 1
        key = docs or tools
        if key:
            later = " ".join(x.args_text for x in calls[i + 1:])
            events.append(any(k in later for k in key))
    failed = t.scorecard.get("failed_checks") or []
    return {
        "sub": sub, "domain": path.parent.name, "task": path.name.split("__")[0], "reward": t.reward,
        "frac": t.scorecard.get("fractional_reward") or 0.0, "failed": failed,
        "categories": sorted({category(c) for c in failed}),
        "trunc": trunc_kinds, "hidden": hidden, "n_trunc": len(events), "n_recovered": sum(events),
    }


def load_rows(root: Path, subs=PRODUCTION_CODEX) -> list[dict]:
    rows = []
    for sub in subs:
        for d in sorted((root / sub / "trials").glob("*/*")):
            if (d / "result.json").exists():
                rows.append(trial_row(sub, d))
    return rows


def within_task(rows, signal):
    by = defaultdict(lambda: ([], []))
    for r in rows:
        s = signal(r)
        if s is not None:
            by[r["task"]][0 if s else 1].append(r["reward"])
    diffs = [statistics.mean(a) - statistics.mean(b) for a, b in by.values() if a and b]
    if not diffs:
        return "n/a"
    return f"{statistics.mean(diffs):+.2f} over {len(diffs)} tasks"


def report(rows) -> str:
    L = ["# Production Codex on CHI-Bench: failure data\n",
         f"{len(rows)} public leaderboard trials from {len({r['sub'] for r in rows})} production Codex runs "
         f"(one trial per task each). Overall pass rate {statistics.mean(r['reward'] for r in rows):.0%}.\n",
         "| run | trials | pass rate |", "|---|---|---|"]
    for sub in PRODUCTION_CODEX:
        rs = [r for r in rows if r["sub"] == sub]
        if rs:
            L.append(f"| {sub} | {len(rs)} | {statistics.mean(r['reward'] for r in rs):.0%} |")

    L += ["\n## Failure categories (share of failed trials with at least one failed check in the category)\n",
          "| category | pa_provider | pa_um | cm |", "|---|---|---|---|"]
    failed = [r for r in rows if r["reward"] == 0]
    cats = [c for c, _ in CATEGORIES] + ["Other"]
    for c in cats:
        cells = []
        for dom in ("pa_provider", "pa_um", "cm"):
            fs = [r for r in failed if r["domain"] == dom]
            cells.append(f"{sum(c in r['categories'] for r in fs) / max(1, len(fs)):.0%}" if fs else "n/a")
        L.append(f"| {c} | " + " | ".join(cells) + " |")
    L.append(f"\nFailed trials per domain: " + ", ".join(
        f"{d} {sum(r['domain'] == d for r in failed)} of {sum(r['domain'] == d for r in rows)}" for d in ("pa_provider", "pa_um", "cm")))

    L += ["\n## Truncation of tool outputs\n"]
    tk = Counter(k for r in rows for k in r["trunc"])
    with_trunc = [r for r in rows if r["n_trunc"]]
    n_ev = sum(r["n_trunc"] for r in rows)
    n_rec = sum(r["n_recovered"] for r in rows)
    L.append(f"{sum(1 for r in rows if r['trunc'])} of {len(rows)} trials had at least one tool output truncated. "
             f"Median tokens hidden per truncated trial: {statistics.median([r['hidden'] for r in rows if r['hidden']] or [0]):,.0f}. "
             f"Of {n_ev} truncated outputs, {n_rec} ({n_rec / max(1, n_ev):.0%}) were followed by another access of the same source.\n")
    L += ["| truncated source | trials |", "|---|---|"] + [f"| {k} | {v} |" for k, v in tk.most_common(10)]

    L += ["\n## Context signals vs passing, within the same task (across Codex models)\n",
          "| signal | pass-rate difference |", "|---|---|",
          f"| clinical evidence output truncated (chart, review data, intake case, case documents) | "
          f"{within_task(rows, lambda r: any(k in EVIDENCE_TOOLS for k in r['trunc']))} |",
          f"| handbook policy text truncated | {within_task(rows, lambda r: 'handbook' in r['trunc'])} |",
          f"| over 50K tokens hidden by truncation | {within_task(rows, lambda r: r['hidden'] > 50000)} |",
          f"| went back for every truncated source (trials with truncation only) | "
          f"{within_task(with_trunc, lambda r: r['n_recovered'] == r['n_trunc'])} |",
          "\nThese compare different Codex models on the same task, so model strength is partly mixed in. "
          "They show where to look; the head-to-head runs test causes."]
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("submissions_dir")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    text = report(load_rows(Path(args.submissions_dir)))
    if args.out:
        Path(args.out).write_text(text)
        print(f"wrote {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
