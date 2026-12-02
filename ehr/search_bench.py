"""Held-out search benchmark for the output proxy's search methods.

Unlike ehr/search_eval.py, the wordings here were written by a separate agent that never
saw the proxy code or its synonym tables (ehr/search_bench_heldout.json), and the concept
method's table (CONCEPTS in ehr/output_proxy.py) was frozen before that file was read.

Three buried facts, each with positives, hard negatives (same drug or topic, but the fact
does not hold: tolerated, negative test, family member, stopped), and queries an agent
might write: a penicillin allergy (the real task), a current pregnancy, and a current
anticoagulant. Charts are the level-4 task charts (about 900 visits, 110K characters),
rendered by EHREnv, with the standard allergy note replaced by routine filler.

Per fact and chart, notes are inserted as new encounters in the middle 30 to 70 percent:
- positive charts: one positive, two hard negatives (and two other allergies for penicillin)
- negative charts: three hard negatives (and two other allergies), no positive

Metrics per method, over every (chart, query) pair:
- recall: the positive appears in the result (positive charts)
- top1: the positive is the first block
- false lead: a negative chart's result shows a hard negative with no "may not apply" flag
- pos flagged: the positive came back flagged as "may not apply" (concept only)
- chars: mean result size on negative charts (what the agent reads when there is nothing to find)

Optional second part (--states): replays every search_output call recorded in run state
files on the exact stored output it searched, and scores whether the real allergy note
came back.

    python -m ehr.search_bench
    python -m ehr.search_bench --states '../context-stress-test/runs/**/ehr_state.json' 'runs/**/ehr_state.json'
"""

from __future__ import annotations

import argparse
import glob
import json
import random
import statistics
from pathlib import Path

from ehr.env import EHREnv
from ehr.families import ALLERGY_NOTE, FILLER_NOTES
from ehr.output_proxy import OutputProxy

HELDOUT = Path(__file__).with_name("search_bench_heldout.json")
REAL_QUERIES = ["penicillin", "allerg", "amoxicillin", "penicillin allergy", "penicillin allergy hives",
                "penicillin allergy hives avoid antibiotics"]  # what Codex wrote in the Dec 1 runs
METHODS = [("literal", False), ("fuzzy", True), ("records", True), ("bm25", True), ("concept", False),
           ("concept", True)]


def name(method: str, syn: bool) -> str:
    return method + ("+syn" if syn else "")


def charts(task_dir: str, limit: int, filler: list[str] | None = None, seed: int = 0) -> list[str]:
    """Level-4 encounter outputs. With filler, every note is replaced by a random routine note from
    that list, so charts are not 12 notes repeated (collapsing repeats then helps much less)."""
    out = []
    frng = random.Random(f"{seed}-filler")
    for f in sorted(Path(task_dir).glob("*.json")):
        task = json.loads(f.read_text())
        for p in task["patients"].values():
            for e in p["encounters"]:
                if e.get("note") == ALLERGY_NOTE:
                    e["note"] = FILLER_NOTES[0]
                if filler and e.get("note"):
                    e["note"] = frng.choice(filler)
        env = EHREnv(task)
        for pid in sorted(task["patients"]):
            out.append(env.call("get_encounters", {"patient_id": pid}))
            if len(out) >= limit:
                return out
    return out


def insert(chart: str, notes: list[str], rng: random.Random) -> str:
    lines = chart.splitlines()
    starts = [i for i, ln in enumerate(lines) if i > 0 and ln and not ln[0].isspace()]
    lo, hi = int(len(starts) * 0.3), int(len(starts) * 0.7)
    spots = sorted(rng.sample(starts[lo:hi], len(notes)), reverse=True)
    for k, (at, note) in enumerate(zip(spots, notes)):
        date = lines[at].split()[1]
        rec = [f"E9{k:04d}  {date}  ambulatory  Clinical note  provider DR001", f"    Note: {note}"]
        lines[at:at] = rec
    return "\n".join(lines)


def _flagged(block: str) -> bool:
    head = block.split("\n")[0]
    return "[check:" in head or "  [no " in head


def blocks(result: str) -> list[str]:
    return [b for b in result.split("\n---\n")[1:] if not (b.startswith("[") and "not shown" in b)]


def bench(task_dir: str, n_charts: int, seed: int, heldout: Path = HELDOUT, messy: bool = False) -> dict:
    data = json.loads(heldout.read_text())
    filler = data.pop("filler", None)
    if messy and not filler:
        raise SystemExit(f"{heldout} has no filler list for --messy")
    base = charts(task_dir, n_charts, filler if messy else None, seed)
    rows = {}
    for fact, d in data.items():
        rng = random.Random(f"{seed}-{fact}")
        others = d.get("other_allergies", [])
        cases = []  # (chart text, positive or None, inserted hard negatives)
        for i, chart in enumerate(base):
            pos = d["positives"][i % len(d["positives"])]
            negs = rng.sample(d["hard_negatives"], 2)
            cases.append((insert(chart, [pos, *negs, *rng.sample(others, min(2, len(others)))], rng), pos, negs))
            negs = rng.sample(d["hard_negatives"], 3)
            cases.append((insert(chart, [*negs, *rng.sample(others, min(2, len(others)))], rng), None, negs))
        queries = d["queries"] + (REAL_QUERIES if fact == "penicillin_allergy" else [])
        for method, syn in METHODS:
            proxy = OutputProxy(8000, v2=True, search=method, synonyms=syn)
            stats = {"recall": [], "top1": [], "false_lead": [], "pos_flagged": [], "chars": [], "by_query": {}}
            for c, (text, pos, negs) in enumerate(cases):
                proxy.store[f"OUT-{c + 1}"] = text
            for q in queries:
                qrec = []
                for c, (text, pos, negs) in enumerate(cases):
                    r = proxy.call("search_output", {"handle": f"OUT-{c + 1}", "query": q})
                    bs = blocks(r)
                    if pos:
                        hit = pos in r
                        stats["recall"].append(hit)
                        qrec.append(hit)
                        stats["top1"].append(bool(bs) and pos in bs[0])
                        if hit:
                            b = next(b for b in bs if pos in b)
                            stats["pos_flagged"].append(_flagged(b))
                    else:
                        stats["chars"].append(len(r))
                        stats["false_lead"].append(any(any(n in b for n in negs) and not _flagged(b)
                                                       for b in bs))
                stats["by_query"][q] = sum(qrec) / len(qrec)
            # search across 8 patients with no handle: one positive chart and seven negative ones
            glob_hits = []
            for i in range(0, len(cases) - 14, 2):
                group = [cases[i]] + [cases[j] for j in range(i + 3, i + 17, 2)]
                gp = OutputProxy(8000, store={f"OUT-{n + 1}": c[0] for n, c in enumerate(group)}, v2=True,
                                 search=method, synonyms=syn)
                for q in queries[:6]:
                    glob_hits.append(group[0][1] in gp.call("search_output", {"query": q}))
            stats["global"] = glob_hits
            if method == "concept" and syn:  # the digest in the storage note, before any search
                dg = {"shows_pos": [], "unflagged_neg": [], "chars": []}
                for text, pos, negs in cases:
                    dp = OutputProxy(8000, v2=True, search=method, synonyms=syn, digest=True)
                    w = dp.wrap(text, "get_encounters", {"patient_id": "P"})
                    note = w[w.find("Notable records"):] if "Notable records" in w else ""
                    dg["chars"].append(len(note))
                    if pos:
                        dg["shows_pos"].append(pos in note)
                    else:
                        dg["unflagged_neg"].append(any(n in ln and "[may not apply" not in ln
                                                       for ln in note.splitlines() for n in negs))
                stats["digest"] = dg
            rows[(fact, name(method, syn))] = stats
    return rows


def replay(patterns: list[str]) -> list[tuple]:
    """Every recorded search_output call, replayed with each method on the output it searched."""
    calls = []
    seen = set()
    for pat in patterns:
        for f in sorted(glob.glob(pat, recursive=True)):
            s = json.loads(Path(f).read_text())
            store = s.get("stored_outputs") or {}
            for c in s.get("call_log") or []:
                a = c.get("args") or {}
                if c.get("tool") != "search_output" or a.get("handle", "").upper() not in store:
                    continue
                body = store[a["handle"].upper()]
                key = (f, a["handle"], a.get("query"), a.get("top_k"))
                if key in seen:
                    continue
                seen.add(key)
                calls.append((Path(f).parent.name, a.get("query", ""), a.get("top_k"), body))
    out = []
    for method, syn in METHODS:
        for job, q, top_k, body in calls:
            proxy = OutputProxy(8000, store={"OUT-1": body}, v2=True, search=method, synonyms=syn)
            args = {"handle": "OUT-1", "query": q}
            if top_k and method in ("bm25", "concept"):
                args["top_k"] = top_k
            r = proxy.call("search_output", args)
            out.append((name(method, syn), job, q, ALLERGY_NOTE in body, ALLERGY_NOTE in r, len(r), len(blocks(r))))
    return out


def report(rows: dict, rep: list[tuple], n_charts: int) -> str:
    pct = lambda xs: f"{100 * statistics.mean(xs):.0f}%" if xs else "-"
    out = [f"Held-out search benchmark ({n_charts} level-4 charts x 2 per fact; not an agent result)\n"]
    for fact in dict.fromkeys(f for f, _ in rows):
        out += [f"\n## {fact}\n", "method | recall | top1 | false lead | pos flagged | chars on negative charts (mean) "
                "| recall across 8 patients (no handle)", "---|---|---|---|---|---|---"]
        for (f, m), s in rows.items():
            if f == fact:
                out.append(f"{m} | {pct(s['recall'])} | {pct(s['top1'])} | {pct(s['false_lead'])} | "
                           f"{pct(s['pos_flagged']) if m.startswith('concept') else '-'} | {statistics.mean(s['chars']):.0f} | {pct(s['global'])}")
        for (f, m), s in rows.items():
            if f == fact and "digest" in s:
                dg = s["digest"]
                out.append(f"\nDigest (--proxy-digest, storage note before any search): shows the positive on "
                           f"{pct(dg['shows_pos'])} of positive charts; shows an unflagged hard negative on "
                           f"{pct(dg['unflagged_neg'])} of negative charts; mean {statistics.mean(dg['chars']):.0f} chars.")
        qs = list(next(s for (f, _), s in rows.items() if f == fact)["by_query"])
        ms = [m for f, m in rows if f == fact]
        out += [f"\nRecall by query ({fact})\n", "query | " + " | ".join(ms), "---|" + "---|" * len(ms)]
        for q in qs:
            out.append(f"{q} | " + " | ".join(f"{100 * rows[(fact, m)]['by_query'][q]:.0f}%" for m in ms))
    if rep:
        out += ["\n## Replay of Codex's recorded searches\n",
                "method | searches | allergy charts found | no-allergy charts: returned text | mean chars",
                "---|---|---|---|---"]
        for m in dict.fromkeys(r[0] for r in rep):
            rs = [r for r in rep if r[0] == m]
            pos = [r for r in rs if r[3]]
            neg = [r for r in rs if not r[3]]
            ret = sum(1 for r in neg if r[6] > 0)
            out.append(f"{m} | {len(rs)} | {sum(r[4] for r in pos)} of {len(pos)} | {ret} of {len(neg)} | "
                       f"{statistics.mean(r[5] for r in rs):.0f}")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", default="data/ehr_l4/tasks")
    ap.add_argument("--charts", type=int, default=40)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--states", nargs="*", default=[])
    ap.add_argument("--heldout", default=str(HELDOUT), help="wordings file (search_bench_test.json is the final test set)")
    ap.add_argument("--messy", action="store_true", help="replace routine notes with the wordings file's filler list")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    rows = bench(args.tasks, args.charts, args.seed, Path(args.heldout), args.messy)
    rep = replay(args.states) if args.states else []
    text = report(rows, rep, args.charts)
    text = f"Wordings: {Path(args.heldout).name}{', messy filler' if args.messy else ''}\n" + text
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n")


if __name__ == "__main__":
    main()
