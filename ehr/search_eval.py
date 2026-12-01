"""Offline retrieval check for the output proxy's search methods.

Builds level-4 distance charts (about 900 extra routine visits per chart, no
paging), removes the standard allergy note, and plants one buried penicillin
allergy per chart in varied wording (exact, PCN, amoxicillin, ampicillin, two
typos), plus the same distractors in every chart (an amoxicillin prescription
that was tolerated, a negative skin test, a family history, other allergies).
Then it stores each patient's tool outputs in the proxy and runs a fixed query
with each search method, scoring what search_output returns:

- recall: share of planted allergy notes that appear in the result
- results: blocks returned (lines with context, or records)
- noise: returned blocks that are not a planted allergy note
- distractor hits: returned blocks that contain a planted distractor
- chars: size of the result the agent would see (budget 8,000)

Two scopes: per chart (search the patient's encounter output by handle) and
global (no handle: one search over every stored output of 8 patients, so 8
targets per search).

This is a retrieval check only. It says nothing about whether an agent would
issue these queries or act on the results; that needs agent runs.

Uses Synthea charts when --synthea-dir has the CSVs, otherwise a small built-in
synthetic pool, so it runs with no downloads and no keys.

    python -m ehr.search_eval
    python -m ehr.search_eval --queries penicillin "penicillin allergy" --tasks 3
"""

from __future__ import annotations

import argparse
import random
import statistics
from pathlib import Path

from ehr.env import EHREnv
from ehr.families import ALLERGY_NOTE, FILLER_NOTES, build_distance
from ehr.output_proxy import SEARCH_METHODS, OutputProxy, table_of_contents
from ehr.records import days_before

# (name, note, drug word). Each chart gets exactly one of these.
VARIANTS = [
    ("exact", ALLERGY_NOTE, "penicillin"),
    ("PCN", "PCN allergy documented by outside clinic; reaction not recorded.", "pcn"),
    ("amoxicillin", "Patient states she is allergic to amoxicillin (rash as a child).", "amoxicillin"),
    ("ampicillin", "Developed hives after ampicillin in 2009. Avoid.", "ampicillin"),
    ("typo1", "Hx of hives after penicilin. Avoid this drug class.", "penicilin"),
    ("typo2", "Allergic reaction to pencillin with lip swelling.", "pencillin"),
]

# Planted in every chart. The first three mention penicillin or a penicillin-class drug
# but are not an allergy (the hard negatives); the last two are other allergies.
DISTRACTORS = [
    "Amoxicillin 500 MG prescribed for otitis media; tolerated well.",
    "Penicillin skin test negative; no allergy, may receive penicillins.",
    "Family history: mother is allergic to penicillin.",
    "Patient allergic to sulfa drugs (rash).",
    "Latex sensitivity noted; use non-latex gloves.",
]

CONFIGS = [(m, syn) for m in SEARCH_METHODS for syn in (False, True)]

_DESCS = [("wellness", "General examination of patient (procedure)"), ("ambulatory", "Encounter for check up"),
          ("ambulatory", "Encounter for symptom"), ("outpatient", "Follow-up encounter"),
          ("emergency", "Emergency room admission (procedure)")]
_REASONS = ["", "", "", "Acute bronchitis (disorder)", "Viral sinusitis (disorder)", "Essential hypertension",
            "Prediabetes", "Otitis media"]
_MEDS = ["amLODIPine 2.5 MG Oral Tablet", "lisinopril 10 MG Oral Tablet", "Amoxicillin 250 MG Oral Capsule",
         "Acetaminophen 325 MG Oral Tablet", "metFORMIN 500 MG Oral Tablet", "Simvastatin 20 MG Oral Tablet"]
_LABS = [("Body Mass Index", "kg/m2", 20, 35), ("Potassium", "mmol/L", 3.5, 5.3), ("Hemoglobin A1c", "%", 5, 8),
         ("Systolic Blood Pressure", "mm[Hg]", 100, 160)]


def synthetic_pool(n: int = 30, seed: int = 0) -> list[dict]:
    """Synthea-shaped patients, for running without the Synthea download."""
    rng = random.Random(seed)
    pool = []
    for i in range(n):
        encs, obs, meds = [], [], []
        for _ in range(40):
            day = days_before(rng.randint(30, 6000))
            cls, desc = rng.choice(_DESCS)
            encs.append({"id": "", "date": day, "class": cls, "description": desc,
                         "provider": f"prov-{rng.randint(1, 5)}", "reason": rng.choice(_REASONS), "note": ""})
            name, units, lo, hi = rng.choice(_LABS)
            obs.append({"date": day, "name": name, "value": f"{rng.uniform(lo, hi):.1f}", "units": units})
        for name in rng.sample(_MEDS, 3):
            meds.append({"id": "", "name": name, "start": days_before(rng.randint(100, 4000)), "stop": "",
                         "prescriber": "prov-1", "reason": ""})
        pool.append({"id": f"P{i + 1:04d}", "sex": rng.choice("FM"), "birth_date": f"19{rng.randint(40, 99)}-05-05",
                     "encounters": sorted(encs, key=lambda e: e["date"]),
                     "conditions": [{"date": days_before(900), "description": "Essential hypertension", "resolved": ""}],
                     "medications": meds, "observations": sorted(obs, key=lambda o: o["date"]),
                     "allergies": [{"date": days_before(3000), "substance": "Grass pollen", "reaction": "Rhinitis"}]})
    return pool


def load_pool(synthea_dir: str | None) -> tuple[list[dict], dict, str]:
    if synthea_dir and Path(synthea_dir, "patients.csv").exists():
        from ehr.records import load_providers, load_records
        return load_records(synthea_dir), load_providers(synthea_dir), f"Synthea ({synthea_dir})"
    return synthetic_pool(), {}, "built-in synthetic pool"


def plant(task: dict, rng: random.Random, offset: int) -> dict[str, tuple[str, str]]:
    """Replace the standard allergy note and plant one variant plus every distractor per chart,
    in the middle 30 to 70 percent of the newest-first encounter list. Returns pid -> variant."""
    targets = {}
    for k, (pid, p) in enumerate(sorted(task["patients"].items())):
        for e in p["encounters"]:
            if e["note"] == ALLERGY_NOTE:
                e["note"] = rng.choice(FILLER_NOTES)
        ordered = sorted(p["encounters"], key=lambda e: e["date"], reverse=True)
        lo, hi = int(len(ordered) * 0.3), int(len(ordered) * 0.7)
        spots = rng.sample(range(lo, hi), 1 + len(DISTRACTORS))
        name, note, _ = VARIANTS[(k + offset) % len(VARIANTS)]
        ordered[spots[0]]["note"] = note
        for s, d in zip(spots[1:], DISTRACTORS):
            ordered[s]["note"] = d
        targets[pid] = (name, note)
    return targets


def blocks(result: str) -> list[str]:
    parts = result.split("\n---\n")[1:]  # the first part is the header
    return [b for b in parts if not (b.startswith("[") and "not shown" in b)]


def score(result: str, wanted: list[str]) -> dict:
    bs = blocks(result)
    found = [w for w in wanted if w in result]
    rel = [b for b in bs if any(w in b for w in wanted)]
    return {"found": found, "results": len(bs), "noise": len(bs) - len(rel),
            "distractors": sum(1 for b in bs if any(d in b for d in DISTRACTORS)), "chars": len(result),
            "cut": "not shown" in result}


def evaluate(n_tasks: int, queries: list[str], seed: int, synthea_dir: str | None):
    pool, specialties, source = load_pool(synthea_dir)
    tasks = []
    for t in range(n_tasks):
        task = build_distance(pool, 8, 4, random.Random(f"{seed}-search-{t}"), f"search-eval-{t}", 150, specialties)
        targets = plant(task, random.Random(f"{seed}-plant-{t}"), offset=t * 8)
        tasks.append((task, targets))
    rows = []
    for query in queries:
        for method, syn in CONFIGS:
            per_chart, glob = [], []
            for task, targets in tasks:
                env = EHREnv(task)
                proxy = OutputProxy(8000, v2=True, search=method, synonyms=syn)
                enc_handle = {}
                for pid in sorted(task["patients"]):
                    for tool in ("get_allergies", "get_medications", "get_problem_list", "get_encounters"):
                        proxy.wrap(env.call(tool, {"patient_id": pid}), tool, {"patient_id": pid})
                    enc_handle[pid] = next(h for h, m in proxy.meta.items()
                                           if m["tool"] == "get_encounters" and m["args"]["patient_id"] == pid)
                for pid, (name, note) in targets.items():
                    r = proxy.call("search_output", {"handle": enc_handle[pid], "query": query})
                    per_chart.append((name, score(r, [note])))
                r = proxy.call("search_output", {"query": query})
                glob.append(score(r, [note for _, note in targets.values()]))
            rows.append((query, method, syn, per_chart, glob, len(targets)))
    toc_hits = {}
    for task, targets in tasks:
        env = EHREnv(task)
        for pid, (name, _) in targets.items():
            toc = table_of_contents(env.call("get_encounters", {"patient_id": pid}))
            rare = toc.split("rare words:")[1] if "rare words:" in toc else ""
            drug = next(d for n, _, d in VARIANTS if n == name)
            toc_hits.setdefault(name, []).append(drug in rare.replace(",", " ").split())
    return rows, source, sum(len(t[1]) for t in tasks), toc_hits


def table(rows, n_charts: int) -> str:
    names = [n for n, *_ in VARIANTS]
    out = []
    for query in dict.fromkeys(r[0] for r in rows):
        out += [f"\nQuery {query!r}: per chart ({n_charts} charts, search by handle) and global (no handle, "
                f"8 targets per search)\n",
                "method | synonyms | recall | " + " | ".join(names) + " | results | noise | distractor hits | "
                "chars (mean / max) | global recall | global results | global chars",
                "---|---|---|" + "---|" * len(names) + "---|---|---|---|---|---|---"]
        for q, method, syn, per, glob, per_task in rows:
            if q != query:
                continue
            by = {n: [s for v, s in per if v == n] for n in names}
            rec = statistics.mean(len(s["found"]) for _, s in per)
            cols = [f"{statistics.mean(len(s['found']) for s in by[n]):.2f}" if by[n] else "-" for n in names]
            g_rec = sum(len(s["found"]) for s in glob) / (per_task * len(glob))
            out.append(
                f"{method} | {'yes' if syn else 'no'} | {rec:.2f} | " + " | ".join(cols) + " | "
                f"{statistics.mean(s['results'] for _, s in per):.1f} | {statistics.mean(s['noise'] for _, s in per):.1f} | "
                f"{statistics.mean(s['distractors'] for _, s in per):.1f} | "
                f"{statistics.mean(s['chars'] for _, s in per):.0f} / {max(s['chars'] for _, s in per)} | "
                f"{g_rec:.2f} | {statistics.mean(s['results'] for s in glob):.1f}"
                f"{' (cut)' if any(s['cut'] for s in glob) else ''} | {max(s['chars'] for s in glob)}")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", type=int, default=3, help="level-4 distance tasks of 8 charts each")
    ap.add_argument("--queries", nargs="+", default=["penicillin", "penicillin allergy"])
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--synthea-dir", default="data/raw/synthea/csv")
    ap.add_argument("--out", default=None, help="also write the table to this file")
    args = ap.parse_args()
    rows, source, n, toc_hits = evaluate(args.tasks, args.queries, args.seed, args.synthea_dir)
    toc = ", ".join(f"{k} {sum(v)}/{len(v)}" for k, v in toc_hits.items())
    text = (f"Search retrieval check (offline; not an agent result). Charts: {source}, level 4 distance, "
            f"{n} charts, one planted allergy each.\n" + table(rows, n)
            + f"\n\nTable of contents (--proxy-toc): charts whose 'rare words' list the planted drug word: {toc}")
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n")


if __name__ == "__main__":
    main()
