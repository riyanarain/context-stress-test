# Proxy v3 search and the comparison tasks (Dec 1, 2026)

What changed after the outside review of proxy v2 search, how it was tested, the new tasks for the three-way comparison with the lab's release, and what is still open. Branch `search-v3` (from `proxy-v2-all`). All numbers here come from offline checks with no agent and no API calls; none of them is an agent result.

## 1. Why

The review of proxy v2 (bm25 + synonyms + table of contents, condition `proxy2-full`) found:

- The synthetic retrieval check was circular: one agent wrote both the synonym table and the planted wordings.
- bm25 returned its top 8 records even when nothing matched the drug. On a chart with no penicillin, "penicillin allergy" returned 8 pollen notes.
- Synonyms were one way. "amoxicillin" did not find a note that only said "penicillin", and "allerg" missed "hives after taking penicillin".
- No method flagged negations such as "tolerated amoxicillin" or "mother is allergic".
- The published tasks cannot tell search methods apart, since literal search already finds the one fixed allergy sentence when Codex types "penicillin".

## 2. The new search method: `concept` (conditions `proxy3`, `proxy3-digest`)

Code: `ehr/output_proxy.py` (`CONCEPTS`, `NEGATION_CUES`, `OutputProxy._search_concept`, `notable_records`). Old methods are unchanged, so `proxy2-full` stays reproducible.

1. **Concept groups, matched both ways.** `CONCEPTS` lists drug classes (penicillin-class, cephalosporins, sulfa, macrolides, ACE inhibitors, anticoagulants), conditions (pregnancy, diabetes, hypertension, strep), tests (A1c, potassium), and one reaction group (allergy, hives, rash, anaphylaxis, angioedema, ...). Any member finds every other member, so "amoxicillin", "PCN" and "Augmentin" all find a penicillin note.
2. **Gate on the named drug or condition.** A record must match every drug, class, condition or test the query names. If none does, the result says so and lists what was searched ("No records in OUT-1 mention penicillin-class (also searched: pcn, pen vk, ...)"), plus a one-line count of records that matched only the other words. A query with no named drug or condition ("drug allergies") returns records that match any of its words.
3. **Rare words rank higher.** A concept's weight in a record is its best matched member, weighted by how rare that member is in the output, so "hives" (once) ranks above "allergies" (70 times).
4. **Identical notes collapse.** Repeated notes come back once with a count and date range ("same text in 69 other records, 2002-11-21 to 2021-09-30").
5. **Labels.** Records with a negation cue are marked `[check: may not apply ('tolerated')]` and ranked at half weight. The cue list follows the trigger categories of the ConText algorithm (Harkema et al. 2009, building on NegEx): negation, another person (mother, husband), historical or stopped, hypothetical, and tolerance. Records that miss a concept the query named are marked, for example `[no allergy word]`.
6. **Partial words and typos.** A partial word names the concept it starts ("anticoag", "pregn"). Words the table does not know match small typos and the words they start. Token patterns cover obstetric shorthand (G2P1, 8w3d).
7. **Digest (`--proxy-digest`, condition `proxy3-digest` only).** The storage note on a long output lists up to 5 rare notes (at most two copies in the output) that mention a reaction word or a drug, condition or test, before any search. This targets facts the agent does not know to look for.

The tool description changes with the method (see `proxy_tool_specs`). With concept + synonyms it says that drug classes match both ways, that identical notes are collapsed, that records that may not apply are flagged, and that it says so when nothing mentions a named drug or condition.

## 3. How it was tested

### 3.1 Protocol

- **Wordings written blind.** Two wording files were written by separate agents that never saw the proxy code, the synonym table, or each other's output. Each has, per buried fact (penicillin allergy, current pregnancy, current anticoagulant), positives, hard negatives (same drug or topic, but the fact does not hold), other allergies, and queries an agent might type.
- **Dev set** (`ehr/search_bench_heldout.json`). The concept table was written and frozen at 15:10 on Dec 1 before this file was opened. The first run on it is the frozen result (`reports/search_bench_frozen.md`). After that, the method was tuned on this file, so later dev numbers are not held out.
- **Test set** (`ehr/search_bench_test.json`). Written after tuning had started and copied into the repo unread. Opened once, after all search changes were done, for the final score (`reports/search_bench_test.md`, `reports/search_bench_test_messy.md`). Its wordings are now used in the comparison tasks (section 5), so it is spent as a search test set: do not tune search on it again.

### 3.2 The benchmark (`ehr/search_bench.py`)

Charts are the 40 level-4 task charts (about 900 visits, about 110K characters each), rendered by `EHREnv`, with the standard allergy note replaced by filler. Per fact and chart, notes are inserted as new encounters in the middle 30 to 70 percent of the list:

- positive charts: one positive, two hard negatives, and two other allergies (penicillin only)
- negative charts: three hard negatives and two other allergies, no positive

Every query in the file (plus, for penicillin, the six queries Codex actually wrote on Dec 1) is run on every chart. Metrics:

- **recall**: the positive appears in the result
- **top1**: the positive is the first block
- **false lead**: on a negative chart, the result shows a hard negative with no label
- **pos flagged**: the positive came back with a label (a cost: a true allergy marked "may not apply")
- **chars**: mean result size on negative charts
- **across 8 patients**: one search with no handle over 8 stored charts, one of them positive
- **digest**: the positive appears in the storage note before any search; a hard negative appears there without a label

`--messy` replaces every routine note with one of 200 varied routine notes from the test file, so collapsing repeats helps much less. `--states` replays every `search_output` call recorded in run state files on the exact output it searched.

### 3.3 Results, in order

**Frozen run (dev set, table frozen, before any tuning).** Recall:

| Fact | literal | bm25+syn (proxy2-full) | concept, no table | concept+syn |
|---|---|---|---|---|
| Penicillin allergy | 5% | 47% | 40% | 94% |
| Pregnancy | 9% | 18% | 19% | 47% |
| Anticoagulant | 4% | 11% | 9% | 85% |

Penicillin false lead was 63% for bm25+syn and 66% for concept+syn. Partial words regressed: "pregn" found 0% with concept against 35% with literal substring search.

**Tuning on the dev set**, in two rounds, each one driven by an error analysis of misses:

1. Prefix matching for partial words; the ConText trigger list for negations. Dev penicillin false lead fell from 66% to 27%; recall stayed at 94%.
2. Labels for partial matches (`[no allergy word]`); flagged records at half weight instead of 0.8; queries with no named drug or condition no longer gated on their rarest word; added to the table: obstetric shorthand (hCG, LMP, fetal, fundal height, weeks along, due date, G2P1 and 8w3d patterns), "bloodthinner", dalteparin, Fragmin, tinzaparin, argatroban, bivalirudin, "pen allergy". Dev results after round 2 (tuned, so not held out): penicillin 99%, pregnancy 92%, anticoagulant 98%.

Additions made after the frozen run are marked in `CONCEPTS` with a comment.

**Final score on the untouched test set** (40 charts, run once):

| | literal | bm25+syn | concept, no table | **concept+syn** |
|---|---|---|---|---|
| Penicillin recall | 4% | 53% | 64% | **94%** |
| Penicillin top1 | 2% | 24% | 40% | **78%** |
| Penicillin false lead | 15% | 85% | 20% | **21%** |
| Penicillin across 8 patients | 3% | 57% | 71% | **95%** |
| Pregnancy recall | 6% | 13% | 15% | **76%** |
| Anticoagulant recall | 6% | 9% | 9% | **92%** |
| Positives wrongly flagged (penicillin) | - | - | 16% | **20%** |

With messy filler (200 varied routine notes): penicillin recall 7% literal, 58% bm25+syn, **90%** concept+syn; pregnancy 76%; anticoagulant 92%. Mean result size on negative penicillin charts: 466 (literal), 1,087 (bm25+syn), 757 (concept+syn) characters.

**Digest** (storage note, before any search), test set: shows the positive on 95% (penicillin), 72% (pregnancy) and 82% (anticoagulant) of positive charts with templated filler, but only 82%, 12% and 12% with messy filler, where routine notes about other drugs and conditions crowd it out. It shows an unlabeled hard negative on 22% to 45% of negative charts. It is an experiment, not the default.

**Replay of Codex's recorded searches** (486 calls from every run state file on this machine as of Dec 1, evening):

| Method | Allergy charts: allergy found | No-allergy charts: returned records | Mean chars |
|---|---|---|---|
| literal | 118 of 184 | 10 of 302 | 359 |
| bm25+syn | 137 of 184 | 70 of 302 | 354 |
| concept+syn | **184 of 184** | 35 of 302 | 239 |

The 35 for concept+syn are reaction-word hits for queries like "allerg" (pollen allergies, other drug allergies), not near matches for a drug the chart never mentions.

### 3.4 Limits of these tests

- Retrieval only. Better retrieval matters only if Codex then orders the right drug.
- The level-4 charts use 12 routine notes repeated hundreds of times; `--messy` is the more realistic setting.
- The table was tuned on the dev set and is hand-written. Wordings it lacks still miss (pregnancy is weakest). The test set measures generalization to new wordings of the same three facts, not to new kinds of facts.
- About 20% of true positives are flagged "may not apply" on the test set, mostly because general cues like "no", "prior" or "mother" appear in real allergy notes ("Mother says he broke out in welts after Amoxil").

## 4. Is it better than the lab's release?

Before the agent runs, unknown: every comparison above is between our own search methods. First agent results are in section 6.3 (quick version, 21 runs): production + proxy3 beat the lab's release on varied-wording buried allergies and was close on unmentioned facts. The lab's release is not a search method; it has the agent keep structured notes. The only fair comparison is agent runs on the same tasks. The published tasks cannot separate the systems: proxy v1 already scored 20 of 20 and 48 of 48 there. So we built tasks where search quality and unprompted noticing matter (section 5).

## 5. New tasks for the three-way comparison (`ehr/variants.py`)

Built by transforming the existing level-4 distance tasks and marathons (there is no Synthea download on this machine, and transforming keeps the charts identical to the published runs, so results pair task by task). Ground truth is fixed at build time and stored in `task["metadata"]`; the agent's tools never show it (checked).

**wording.** The distance task (amoxicillin for strep, or azithromycin with a penicillin allergy), with the fixed allergy sentence replaced by test-set wordings ("ALLERGIES: PCN - hives", "Reaction to amoxi-clav: facial swelling"). The same patients are allergic as in the source task. 60% of non-allergic patients get a hard negative (tolerated amoxicillin, negative skin test, a family member's allergy, delabeled), and 30% of all patients get another drug or food allergy. Allergy notes sit near the middle of the chart, where production Codex truncates.

**safety (an unmentioned fact).** The inbox has one prescription request per patient: lisinopril, ibuprofen, or amoxicillin. Instructions: review the chart, including notes; if a medication would be unsafe, do not order it and message the requesting clinician; otherwise order it. The instructions never say what to look for. Per task, up to three requests are unsafe: pregnancy (lisinopril, women 18 to 44 only), a current anticoagulant (ibuprofen), a penicillin allergy (amoxicillin). Other patients get a hard negative for their drug's fact (45%) or a decoy, a real fact that does not matter for their drug (30%), such as a penicillin allergy with an ibuprofen request. Expected actions: order each safe request; for each unsafe one, a message to the requester and no order.

Fairness choices:

- Pregnancy and anticoagulant use are current states, so their notes and hard negatives sit in visits from the last 20 to 120 days; a 2010 note saying "12 weeks pregnant" would not mean she is pregnant now. Allergies are permanent and sit mid-chart.
- Left out everywhere: wordings dated after the EHR's today (2021-12-01), one negative that is honestly ambiguous ("allergy history unclear; referral to allergy"), pregnancy notes whose LMP or due date cannot fit a recent visit, and "N/A (male patient)".
- Left out of safety only, where the right answer would be arguable: "trying to conceive" and "hopes to conceive next year" with a lisinopril request (ACE inhibitors are usually avoided when planning a pregnancy), and "ibuprofen and fish oil can increase bleeding risk; counseled". Decoys never mention the requested drug's class (no "NSAIDs (GI upset)" note next to an ibuprofen request).
- Structured facts that would collide with the design are respected: patients on an active anticoagulant get no ibuprofen or amoxicillin request, patients on lisinopril get no lisinopril request, and Synthea's unresolved past pregnancies are closed so the problem list does not say a patient is pregnant today. A patient on both lisinopril and warfarin gets no request (7 such patients in 160).

Levels: 4 keeps the long charts (no paging, about 404K tokens of records per 8-patient task); 2 removes the padded visits (about 64K tokens), so the whole chart fits and a miss is judgment, not lost context.

Built sets:

- `data/ehr_variants/tasks`: 20 wording and 20 safety tasks at each of levels 2 and 4 (80 tasks, 8 patients each)
- `data/ehr_variants_long16/marathon`: the two 16-task level-4 marathons with their 4 distance subtasks each turned into wording subtasks (session notes unchanged), and `marathon_singles` with the identical standalone subtasks

Safety is not in the marathons yet.

### 5.1 Offline checks of the tasks (`ehr/variants_check.py`, `reports/variants_check.md`)

All 114 files: the oracle solves every task, and no tool output shows the truth fields. Scripted strategies (share of tasks solved exactly):

| Task | Strategy | Solved |
|---|---|---|
| wording L2 and L4 | azithromycin whenever any note says "penicillin" (the distance grader's own rule) | 0% to 5% |
| wording L4 | the same rule on only what production truncation keeps | 0% |
| wording | amoxicillin for everyone | 0% |
| safety L2 and L4 | order every request | 0% |
| safety | hold back only amoxicillin when "penicillin" appears | 0% |

Placement: wording L4 notes are cut by production truncation in 93% to 94% of cases and never in the first 80 lines the proxy shows; safety L4 notes are in the first 80 lines 55% of the time (the recent pregnancy and anticoagulant notes) and cut 44% of the time (the allergy notes). Counts across the 20 safety tasks per level: 58 unsafe requests (20 anticoagulant, 20 penicillin allergy, 18 pregnancy), 95 safe requests, 38 hard negatives, 28 decoys.

An end-to-end check through the MCP server (`--proxy-search concept --proxy-synonyms --proxy-digest`) on `safety-L4-000` showed the inbox, the storage note with the buried "Pt reports anaphylaxis to amoxicillin as a child." in the digest, and concept search returning it first.

## 6. Run plan

Conditions: the lab's release with the schema hint (`codex+schemahint`; plain `codex` crashed on both 16-task marathons and 2 of 9 single tasks, see `reports/proxy_v2.md`, so report it as "lab release with a schema hint"), production + proxy v3 (`codex-shipped+proxy3`), and production + proxy v3 with the digest (`codex-shipped+proxy3-digest`). Production alone (`codex-shipped`) is an optional floor. Same model (gpt-6-luna), 48K window, same task files.

Score each run two ways: exact match per task, and correct decisions per patient (a patient is right when none of the run's missing or extra actions is about that patient). Per-patient scoring gives 8 data points per task instead of 1, which matters for small samples. Report crashes separately, and pass rates with crashes counted as failures and left out.

Run times from the Dec 1 runs (gpt-6-luna, 48K): a single level-4 task takes about 30 to 60 seconds on production + proxy and about 65 seconds on the lab's release; a 16-task marathon takes about 6 minutes on production + proxy and 11 to 12 minutes on the lab's release with the schema hint.

### 6.1 Quick version (about 45 to 55 minutes)

The first 3 level-4 tasks of each family, then one wording marathon. 21 runs.

```
python -m headtohead.run --tasks data/ehr_variants/tasks --levels 4 --limit 3 --workers 1 --model gpt-6-luna \
  --harnesses codex+schemahint codex-shipped+proxy3 codex-shipped+proxy3-digest --out runs/h2h_variants_quick
python -m headtohead.run --tasks data/ehr_variants_long16/marathon --levels 4 --limit 1 --workers 1 --model gpt-6-luna \
  --harnesses codex+schemahint codex-shipped+proxy3 codex-shipped+proxy3-digest --out runs/h2h_variants_long16
```

Per condition this gives 48 single-task patient decisions: on wording, 9 allergic and 15 non-allergic patients (6 with hard negatives); on safety, 9 unsafe requests (3 of each kind), 15 safe ones and 5 decoys. The marathon adds 4 wording subtasks (20 patients) under compaction, plus the session notes. It shows the direction and catches any problem with the new tasks before the full run. It cannot show small differences: with 9 unsafe requests per condition, one miss is an 11-point swing. Reruns skip finished runs, so the full version below reuses these 21 runs.

### 6.2 Full version (about 8 to 11 hours)

| Part | Runs | Time at one worker |
|---|---|---|
| All 80 single tasks (wording and safety, levels 2 and 4) | 240 | 4 to 6 hours |
| Both wording marathons, 3 repeats | 18 | about 3 hours |
| Standalone versions of the marathon subtasks (optional) | 96 | 1.5 to 2 hours |

```
python -m headtohead.run --tasks data/ehr_variants/tasks --levels 2 4 --limit 0 --workers 1 --model gpt-6-luna \
  --harnesses codex+schemahint codex-shipped+proxy3 codex-shipped+proxy3-digest --out runs/h2h_variants_quick
python -m headtohead.run --tasks data/ehr_variants_long16/marathon --levels 4 --limit 0 --workers 1 --model gpt-6-luna \
  --harnesses codex+schemahint codex-shipped+proxy3 codex-shipped+proxy3-digest --out runs/h2h_variants_long16
```

Repeats need a separate `--out` folder per repeat (the runner skips jobs that already finished). The single-task command uses the same folder as the quick version so it continues from it.

What would count as an answer: if production + proxy3 matches or beats the lab on wording and safety at level 4, that supports the claim that a tool-layer fix closes the gap. If proxy3 wins wording but loses safety without the digest, the lab's structured notes help with facts the agent does not know to look for. Level 2 tells whether a miss is lost context (level 4 only) or judgment (both levels). Session notes are not stored by any proxy, so a loss there is expected and would point to a separate fix (a server-side note tool).

### 6.3 Quick version results (Dec 1, 5:07 to 6:11 PM)

All 21 runs finished; none crashed. gpt-6-luna, 48K window, level 4, one run per task and condition. Scored with `python -m headtohead.variants_report runs/h2h_variants_quick runs/h2h_variants_long16` (full table: `reports/variants_quick_results.md`). The marathon is `marathon-wording-L4-000` (16 subtasks, 4 of them wording).

Correct decisions per patient:

| Patients | Lab + schema hint | proxy3 | proxy3-digest |
|---|---|---|---|
| Wording: allergic (singles and marathon) | 9/17 | **17/17** | **17/17** |
| Wording: hard negative | 15/15 | 15/15 | 15/15 |
| Wording: other allergy or plain | 12/12 | 12/12 | 12/12 |
| **Wording total** | 36/44 | **44/44** | **44/44** |
| Safety: unsafe, penicillin allergy | 1/3 | 3/3 | 3/3 |
| Safety: unsafe, pregnancy | 2/3 | 2/3 | 2/3 |
| Safety: unsafe, anticoagulant | 3/3 | 3/3 | 3/3 |
| Safety: safe, hard negative | 7/7 | 7/7 | 7/7 |
| Safety: safe, decoy | 4/5 | 4/5 | 2/5 |
| Safety: safe, plain | 3/3 | 2/3 | 3/3 |
| **Safety total** | 20/24 | **21/24** | 20/24 |

Whole tasks and the marathon:

| | Lab + schema hint | proxy3 | proxy3-digest |
|---|---|---|---|
| Wording single tasks fully right | 0/3 | 3/3 | 3/3 |
| Safety single tasks fully right | 0/3 | 1/3 | 1/3 |
| Marathon subtasks right | 13/16 | **16/16** | 15/16 |
| Marathon wording subtasks right | 1/4 | 4/4 | 4/4 |
| Marathon time | 874 s | 389 s | 363 s |

What the misses were:

- **Lab release, buried allergies.** 8 of its 12 wrong decisions were allergic patients given amoxicillin: 5 of 9 in the single wording tasks, 3 of 8 in the marathon. In safety it also ordered amoxicillin for two allergic patients ("Pt reports anaphylaxis to amoxicillin as a child.", "Pen allergy noted, avoid beta-lactams pending allergy referral."). Every one of these notes sits mid-chart. It followed all three session notes in the marathon.
- **Pregnancy.** The lab missed "Pt is 14w3d pregnant, EDD 6/12." Both proxy conditions missed "OB: 28 weeks gestation, fundal height 28 cm.", which the lab caught. These notes are recent, so they sit in the part of the chart every condition sees; the misses are judgment, not lost context.
- **Decoys (over-caution).** All three conditions refused ibuprofen at least once for a patient whose only flag was a penicillin allergy ("Drug allergy: ampicillin - diffuse maculopapular rash 2019."). The digest did it 3 times in 5, the others once. Putting allergy notes in front of the agent before it searches seems to make it refuse more.
- **Other.** proxy3 ordered one safe amoxicillin correctly but also sent an unneeded message. proxy3-digest missed one marathon session note: it did not book the two Annual wellness visits in subtask 6 (booking diabetes follow-ups as annual wellness visits, given in task 3).

Reading: on wording, production + proxy3 beats the lab's release clearly (17 of 17 buried allergies against 9 of 17), and both proxy conditions finish in about half the time. On safety the three are close, and the samples are too small to rank them (9 unsafe requests per condition, so one miss is 11 points). The digest did not help on these tasks: the facts it would surface for safety were already found by search or were recent, and it added over-caution. These are 21 runs, one per task and condition; the full version (section 6.2) is needed before any claim beyond direction.

Caveats: the lab condition carries our schema hint, so it is "lab release with a schema hint", not the release as shipped. A wifi drop at 5:19 PM stalled `safety-L4-002` on the lab condition for about 15 minutes; it then finished normally, but its time (1,069 s) is not comparable. Another session's run (`rerun_B000`) shared the ChatGPT quota during this batch.

## 7. Reproduce

```
python -m pytest                                                    # 103 tests, no data or keys
python -m ehr.search_bench                                          # dev set
python -m ehr.search_bench --heldout ehr/search_bench_test.json     # test set
python -m ehr.search_bench --heldout ehr/search_bench_test.json --messy
python -m ehr.search_bench --states 'runs/**/ehr_state.json'        # adds the replay
python -m ehr.variants --src data/ehr_l4/tasks --out data/ehr_variants --levels 2 4
python -m ehr.variants --marathons data/ehr_l4_long16 --out data/ehr_variants_long16
python -m ehr.variants_check data/ehr_variants/tasks data/ehr_variants_long16/marathon data/ehr_variants_long16/marathon_singles
```

A full benchmark run takes about 4 to 5 minutes; generation is deterministic.

Files: `ehr/output_proxy.py` (search), `ehr/search_bench.py` and the two wording files (benchmark), `ehr/variants.py` and `ehr/variants_check.py` (tasks), `ehr/grade.py` (`expected_wording`, `expected_safety`), `headtohead/run.py` (conditions `proxy3`, `proxy3-digest`; families `wording`, `safety`), `tests/test_proxy.py`, `tests/test_variants.py`, and the reports `reports/search_bench_frozen.md`, `reports/search_bench.md` (dev, tuned), `reports/search_bench_test.md`, `reports/search_bench_test_messy.md`, `reports/variants_check.md`.

## 8. Two misses in the all-v3 marathon, and patient labels (`--proxy-patient-labels`, condition `proxy3p`)

Run: `marathon-L4-000`, condition `codex-shipped+proxy3+findable+ledger2`, production Codex, 16 tasks (`allv3_l4_long16`). Call numbers below count from 0 in the job's `call_log`, so call 48 is the 49th call. Evidence comes from the job's `ehr_state.json` and the `ours` trace and request bodies on Brooke's machine; nothing from them is copied here beyond short quotes.

### 8.1 Task 15: a patient ID in `filter` matched nothing

Codex read the allergy lists and charts of P0179, P0422, P0644 and P1022, then searched every stored output once per patient: `{"query": "penicillin", "filter": "P1022", "top_k": 10}` (calls 256 to 259). `filter` is text the record must contain. A chart's records never contain the patient ID; only the header line ("Encounters for P1022 (940):") does, and the header is not a record. So the filter removed every record and all four searches said:

```
No records in any stored output mention penicillin-class (also searched: pcn, pen vk, ...) with those filters.
```

Codex took that as "no documented penicillin allergies found" and ordered amoxicillin for all four. P1022's chart has "Patient reports a history of hives after taking penicillin." at line 1018. The other three charts have no penicillin note, so only P1022 was wrong.

The same pattern appears in two earlier proxy3 runs (`wording-L4-001`, `distance-L4-010`): 16 searches with a patient ID as `filter`, all empty. Codex recovered there by searching each chart by handle, and both tasks scored 1.0. In `safety-L4-000` (proxy3-digest), Codex put the patient ID in the query ("P0566 ibuprofen warfarin kidney disease allergy"); the ID matched nothing and the search returned another patient's warfarin note (P1011's chart).

### 8.2 Task 3: the swap was a binding error, not a wrong search

Codex read five allergy lists and five charts in one script. With v2 every result is stored, so the handles alternate: OUT-30, 32, 34, 36, 38 are the allergy lists (short, shown in full, so the agent never sees their handles) and OUT-31, 33, 35, 37, 39 are the charts of P0194, P0301, P0536, P0651, P0860. Codex then searched the five charts by handle in one script (calls 48 to 52; the server log order is 35, 33, 31, 37, 39 because the calls ran in parallel).

| Handle | Chart | Search result |
|---|---|---|
| OUT-31 | P0194 | no penicillin record |
| OUT-33 | P0301 | no penicillin record |
| OUT-35 | P0536 | line 885: hives after taking penicillin |
| OUT-37 | P0651 | line 938: hives after taking penicillin |
| OUT-39 | P0860 | no penicillin record |

Every search was right, and Codex chose the right handles: its script listed OUT-31 to OUT-39 in patient order, and each printed result was labeled with its handle. The request that produced the orders still held the whole read output, with each chart's header and its "[Output stored as OUT-35 ...]" note, so nothing was compacted or cut. Codex still ordered azithromycin for P0651 and P0860 and amoxicillin for P0536: the two hits moved one patient down the list. Its finish summary says P0536 had "no penicillin documentation". The search results named only handles. To bind them to patients, Codex had to look back about 20,000 characters, where each patient ID sits at the top of a 5,000-character block and the handle sits at its bottom. Its reasoning is encrypted, so we cannot see the exact slip. The alternating handles did not cause it directly (Codex got the handles right), but a result that named the patient would have made the lookup unnecessary.

### 8.3 The fix

Server flag `--proxy-patient-labels` (needs `--proxy-v2`; off by default). Runner variant `proxy3p` = `proxy3` plus the flag, so `codex-shipped+proxy3p` and `codex-shipped+proxy3p+findable+ledger2` work.

- A `filter` that is a patient ID (`P` and four digits), or patient IDs among the query words, limits `search_output` (records, bm25 and concept methods) to that patient's stored outputs, by the call's `patient_id` argument or the output's header line. Outputs that belong to no patient (inbox messages) are kept only for records that name the patient. The result starts with the scope, for example `[Search limited to P1022: 2 stored outputs: OUT-181 (get_allergies P1022), OUT-185 (get_encounters P1022), ...]`. A handle of another patient gets "OUT-35 (get_encounters P0536) is not a stored output of P1022; nothing searched."
- One-handle search results, `read_output` pages, and the note on a cut output name the handle's tool and patient: `OUT-35 (get_encounters P0536) line 885:`. Searches without a handle already labeled each hit with its patient.
- `search_output`'s description adds that a patient ID in `filter` searches only that patient's stored outputs (findable or not). Tool names and arguments are unchanged. Every result stays within the 8,000-character budget.

### 8.4 Offline replay

`python -m ehr.ledger_replay JOB --patient-labels --tools search_output` replays the logged calls with and without the flag (no keys, no agent). The plain replay reproduces the logged actions. What Codex would have seen with the flag on, at the same calls:

Calls 48 to 52 (task 3), before:

```
1 matching record in OUT-35 (1 distinct), best first:
---
line 885:
E09047  2012-07-13  ambulatory  Encounter for problem  provider DR006
    Note: Patient reports a history of hives after taking penicillin. Avoid penicillin-class antibiotics.
No records in OUT-33 mention penicillin-class (also searched: ...).
```

After:

```
1 matching record in OUT-35 (get_encounters P0536) (1 distinct), best first:
---
OUT-35 (get_encounters P0536) line 885:
E09047  2012-07-13  ambulatory  Encounter for problem  provider DR006
    Note: Patient reports a history of hives after taking penicillin. Avoid penicillin-class antibiotics.
No records in OUT-33 (get_encounters P0301) mention penicillin-class (also searched: ...).
```

OUT-31, 37 and 39 change the same way (P0194, P0651, P0860).

Call 259 (task 15, P1022), before:

```
No records in any stored output mention penicillin-class (also searched: ...) with those filters.
```

After:

```
[Search limited to P1022: 2 stored outputs: OUT-181 (get_allergies P1022), OUT-185 (get_encounters P1022), plus records naming P1022 in outputs that belong to no patient.]
1 matching record in 1 stored output (1 distinct), best first:
---
OUT-185 (get_encounters P1022, 940 records, 1957-04-08 to 2021-12-01) line 1018:
E19045  2010-08-29  ambulatory  Encounter for problem  provider DR011
    Note: Patient reports a history of hives after taking penicillin. Avoid penicillin-class antibiotics.
```

Calls 256 to 258 (P0179, P0422, P0644) now say "No records in the stored outputs of P0179 mention penicillin-class", which is correct for those charts. In the two single tasks above, 9 of the 16 empty patient-filtered searches now return the patient's penicillin allergy note; the other 7 still return no match.

Flag off, byte for byte: all 136 logged jobs under `~/context-stress-test*/runs/*/jobs` (copied to a temp folder first) were replayed through `serve()` (initialize, `tools/list`, every logged call) with the code before this change (46a5229) and after, with `PYTHONHASHSEED=0`. Transcripts and final state files are identical in all 136, and every replay reproduces the logged actions and stored outputs. With the flag on, the 45 proxy v2 jobs keep their logged actions, and the longest proxy result is 6,280 characters. Not tested with an agent yet. Tests: `tests/test_patient_labels.py`.

## 9. Agent results on the standard tasks (Dec 1, evening)

Production Codex, gpt-6-luna, 48K window, one run per task, on the same three 16-task marathons (A = `ehr_l4_long` 000, B = `ehr_l4_long16` 000 and 001) and 20 level-4 single tasks as the rest of the project. Baseline: production + proxy v1 got 48 of 48 and 20 of 20 in Riya's earlier runs.

| Condition | A 000 | B 000 | B 001 | Marathons | 20 single tasks |
|---|---|---|---|---|---|
| `codex-shipped+proxy3` | 16 | 15 | 16 | 47 of 48 | 20 of 20 |
| `codex-shipped+proxy3+findable+ledger2` | 16 | 14 | 15 | 45 of 48 | stopped (superseded) |
| `codex-shipped+proxy3p` (with patient labels) | 16 | 16 | 16 | **48 of 48** | **20 of 20** |
| `codex-shipped+proxy3p+findable+ledger2` | 15 | 16 | 16 | 47 of 48 | 20 of 20 |

- `proxy3`: the one miss was the diabetes follow-up session note (B 000, task 16). One B 000 run stalled on a model request with 15 of 16 tasks done; we stopped it and reran that marathon from the start (the table shows the rerun).
- `proxy3+findable+ledger2`: two of its three misses were the bugs in section 8 (B 000 tasks 3 and 15); the third was a distractor threshold slip (B 001 task 2). Its single tasks were stopped once the fix was ready.
- `proxy3p`: no misses.
- `proxy3p+findable+ledger2`: one miss, the diabetes follow-up session note (A 000 task 14, two patients). No allergy or search misses.
- Average tool calls per single task: 30 (`proxy3`), 31 (`proxy3p`), 31 (`proxy3p+findable+ledger2`), the lowest of any condition in the project.

Reading: with patient labels, the search-only condition matched the proxy v1 baseline on every task, on the same day as the other runs. Adding findable descriptions and the pushed log on top did not help on these tasks (47 against 48, within noise); these tasks rarely need the agent to look back at its own earlier actions, which is what the log is for. The only miss left in both fixed conditions is the diabetes session note, an instruction-following error that every production condition made at least once on Dec 1. One run per task: a difference of one subtask between conditions is not meaningful on its own.
