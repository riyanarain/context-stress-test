# Overall results (as of Dec 1, 2026)

CS 224V, Riya Narain and Brooke Ballhaus. Mentor: Vidhya Kannan. This page collects every result in the repo in one place and points to the detailed report for each. All agent numbers are one run per task unless noted; a difference of one or two subtasks between conditions is within noise.

## Summary

1. **Lost context explains a real but minority share of production Codex's CHI-Bench failures.** Codex passed 22% of 250 public trials. 59% of failed trials had evidence or policy text cut off and never retrieved; a fix that only restores lost output could address at most about 55% of failures, realistically about 10% (pass rate from 22% to about 30%).
2. **The failure we can reproduce is unrecoverable tool output, and making output recoverable fixes it.** On our mock EHR, production Codex missed a penicillin allergy buried in a truncated chart. A lossless output proxy (store long results on the server, give the agent search) removed those misses: 48 of 48 marathon subtasks and 20 of 20 single tasks, at production's cost. A prompt telling the agent to verify did not.
3. **A context fix only helps if the agent can still find it.** Production Codex looks up its tools by keyword, and after a compaction it can look them up again with a filter that misses the search tool. That caused every buried-allergy miss in our action-log runs. Tool descriptions that contain the words Codex filters on (`findable`) fixed it.
4. **Search quality matters once facts are worded differently.** On held-out wordings, concept search with synonyms found the buried allergy in 94% of charts (literal search: 4%). With patient labels added, the search-only proxy (`proxy3p`) got 48 of 48 and 20 of 20 on the standard tasks; on reworded allergies it found 17 of 17 against the lab release's 9 of 17.
5. **The lab's release crashes on a schema bug; with a one-line hint it finishes, but still misses buried facts.** Every crash we inspected followed a data-structure descriptor with a field type given as a list. With a schema hint it finished every run (44 of 48, 19 of 20), and all its misses were the buried allergy. It is 2 to 3 times slower than production.
6. **The remaining misses are judgment, not context.** The one error left in the best conditions is an instruction given early in a session (book diabetes follow-ups as annual wellness visits) that Codex had in context, kept through every compaction, and did not apply. A second model (gpt-5.6-terra) made no buried-allergy or session-note misses at all, so the failures depend on the model.

## Setup

- **CHI-Bench analysis:** 250 public leaderboard trials of production Codex (gpt-5.5 and gpt-5.6 sol, terra, luna), plus 1,375 trials across harnesses. We could not run CHI-Bench ourselves (no API keys).
- **Mock EHR:** synthetic Synthea patients served to Codex as an MCP tool server, graded on the final state of the record. Level 4: each chart read is about 28K tokens with no paging, in a 48K window, so production Codex truncates the middle. Distance tasks bury a penicillin allergy mid-chart. Marathons put 16 tasks (80 patients) in one session with session notes that change later tasks.
- **Runner:** the lab's private runner (`ours`, Codex 0.159) with production Codex (`codex-shipped`) or the lab's release (`codex`). Main model gpt-6-luna; second model gpt-5.6-terra.
- **Standard sets:** three 16-task marathons (A = `ehr_l4_long` 000, B = `ehr_l4_long16` 000 and 001; 48 subtasks) and 20 level-4 single tasks.

## Conditions

| Condition | What it is |
|---|---|
| `codex-shipped` | Production Codex, stock |
| `codex` | The lab's release: the agent keeps structured notes in `data_structures/`, checked after every call |
| `+verify` | Prompt addition: list required actions, re-read records, re-query truncated output before finishing |
| `+proxy` | Proxy v1: results over 8,000 characters stored under a handle; `search_output` (literal) and `read_output` |
| `+schemahint` | One prompt line: give each descriptor field one type, never a list (works around the lab's crash) |
| `+ledger` | `list_my_actions`: server-recorded write actions with evidence links |
| `+findable` | Proxy and ledger tool descriptions that contain the words Codex filters tools on |
| `+ledger2` | Ledger pushed into results: earlier actions shown on re-read, and a summary at `finish` |
| `+proxy2-full` | Proxy v2: store every result, search across outputs, bm25 + synonyms + table of contents |
| `+proxy3` | Proxy v3: concept search (classes match both ways, named drug must match, repeats collapse, possible negatives flagged) |
| `+proxy3p` | Proxy v3 plus patient labels: a patient ID limits search to that patient; every result names the patient |

## Results on the standard tasks (gpt-6-luna, 48K window)

| Condition | Harness | A 000 | B 000 | B 001 | Marathons (of 48) | Single tasks (of 20) | When |
|---|---|---|---|---|---|---|---|
| `codex-shipped` | production | | | | 42 | 19 | Nov 29 to 30 |
| `codex` | lab | | | | 42 (after a crash) | 19 (1 crash) | Nov 29 to 30 |
| `codex-shipped+verify` | production | | | | 45 | 17 | Nov 29 to 30 |
| `codex-shipped+proxy` | production | | | | **48** | **20** | Nov 29 to 30 |
| `codex+proxy` | lab | 15 | crash | crash | 15 of 16 finished | 7 of 7 finished, 2 crashes | Dec 1 |
| `codex+schemahint` | lab | 15 | 14 | 15 | 44, 0 crashes | 19, 0 crashes | Dec 1 |
| `codex-shipped+proxy+ledger` | production | 13 | 11 | 16 | 40 | 20 | Dec 1 |
| `codex-shipped+proxy+findable+ledger2` | production | 14 | 16 | 16 | 46 | 20 | Dec 1 |
| `codex-shipped+proxy2-full` | production | 16 | 14 | paused | 30 of 32 | not run | Dec 1 |
| `codex-shipped+proxy3` | production | 16 | 15 | 16 | 47 | 20 | Dec 1 |
| `codex-shipped+proxy3+findable+ledger2` | production | 16 | 14 | 15 | 45 | stopped | Dec 1 |
| `codex-shipped+proxy3p` | production | 16 | 16 | 16 | **48** | **20** | Dec 1 |
| `codex-shipped+proxy3p+findable+ledger2` | production | 15 | 16 | 16 | 47 | 20 | Dec 1 |

Per-marathon numbers for the Nov 29 to 30 runs are in `reports/headtohead_results.md`. Proxy v1 against production and against the lab's release on marathons: p = 0.03 (Fisher's exact test, rough because tasks within a marathon are not independent). `codex-shipped+proxy3p` on Dec 1 matched proxy v1 on every task on the same day as the other Dec 1 runs.

What the misses were:

- **Production, verify:** buried allergy (amoxicillin ordered) and the diabetes session note.
- **Lab (any variant):** buried allergy, even though the lab saves every tool result to a file; plus crashes without the schema hint.
- **Plain ledger:** 2 buried-allergy subtasks (4 patients) after Codex lost the search tool following a compaction, 3 session notes, 2 appointment date slips, 1 extra hold.
- **`findable+ledger2`:** one swapped pair of orders after a correct search, one session note.
- **`proxy3+findable+ledger2`:** two search bugs (a patient-ID filter that matched nothing; a swapped pair after correct searches), one threshold slip. Patient labels (`proxy3p`) removed both search misses.
- **`proxy3`, `proxy3p+findable+ledger2`:** one session note each. **`proxy3p`:** none.

## Second model (gpt-5.6-terra)

| Condition | Single tasks (of 20) | Marathons (of 48) |
|---|---|---|
| Production | 20 | 48 (625 s per marathon) |
| Lab's release | 18 | 43 (15, 15, 13; 1,900 to 2,520 s per marathon) |
| Production + verify | 19 | 48 (about 28% more calls) |
| Production + proxy | 20 | 48 (507 s per marathon, 19% faster than production) |

terra made none of the buried-allergy or session-note misses that gpt-6-luna made. Source: `reports/headtohead_results.md`.

## Reworded and safety tasks (gpt-6-luna, quick version)

Built from the level-4 tasks (`ehr/variants.py`): allergy notes in held-out wordings with hard negatives ("wording"), and requests that are unsafe because of a fact the instructions never mention: pregnancy, an anticoagulant, a penicillin allergy ("safety"). 21 runs, one per task and condition.

| | Lab + schema hint | proxy3 | proxy3-digest |
|---|---|---|---|
| Wording: allergic patients right | 9 of 17 | **17 of 17** | **17 of 17** |
| Wording: all patients right | 36 of 44 | **44 of 44** | **44 of 44** |
| Safety: all patients right | 20 of 24 | 21 of 24 | 20 of 24 |
| Wording marathon subtasks right | 13 of 16 | **16 of 16** | 15 of 16 |
| Marathon time | 874 s | 389 s | 363 s |

On safety the three are too close to rank. All three over-refused at least once (an ibuprofen request refused because of a penicillin allergy). Source: `reports/search_v3.md` section 6.3, `reports/variants_quick_results.md`.

## Offline search checks (no agent)

- **Held-out benchmark** (wordings written blind by separate agents, 40 level-4 charts): recall of a buried penicillin allergy was 4% for literal search, 53% for bm25 + synonyms, 94% for concept + synonyms. `reports/search_bench_test.md`.
- **Replay of Codex's real searches** (173 calls from Dec 1): on one-word queries literal and bm25 found the same (49 of 55); on the phrase queries Codex wrote when told search was ranked, literal found 0 of 16 and bm25 16 of 16. Codex's query style followed the tool description.
- **Tool lookups:** of 48 lookups Codex made in Dec 1 production runs, 41 returned `search_output`; with `findable` descriptions, 44. The 3 added are the narrow post-compaction lookups before the missed allergy tasks. `reports/ledger_v2.md`.

## Other findings

- **The lab harness crash.** `context hook: TypeError: unhashable type: 'list'` in every crash we inspected, right after Codex wrote a descriptor field type as `["string", "null"]`. The schema hint restates the format and stopped the crashes; report it as "lab release with a schema hint". Not yet reported to the lab.
- **Session notes survive compaction.** The diabetes note was kept word for word in 56 of 58 compactions (Nov runs) and in every compaction checked on Dec 1, so Codex had the instruction when it missed it. The distraction hypothesis (long outputs crowd out early instructions) is untested.
- **Tool use.** Proxy conditions used the fewest tool calls: about 30 per single task with proxy3 and proxy3p, against 45 for production and 41 for proxy v1.

## Limits

- One run per task per condition on Dec 1; three marathons and 20 single tasks per condition. Small samples throughout.
- Synthetic patients and tasks we designed; one kind of buried fact on the standard tasks.
- The Nov 29 to 30 runs and the Dec 1 runs were on different machines and days. `proxy3p` is the only same-day match to the proxy v1 baseline.
- The CHI-Bench analysis is correlational, and no Marathon traces are public.
- Several conditions combine changes (`findable+ledger2`), so their parts are not separated.

## Where everything is

| Report | Contents |
|---|---|
| `SUMMARY.md` | Project summary through the Nov runs and the terra runs |
| `reports/codex_failures.md` | CHI-Bench failure categories, context evidence, fixes A to E |
| `reports/chibench_proxy_bound.md` | How much of CHI-Bench the proxy could address |
| `reports/headtohead_results.md`, `reports/headtohead_breakdown.md` | Nov 29 to 30 head-to-head runs, both models, misses by cause |
| `reports/proxy_v2.md` | Proxy v2, the lab crash and schema hint, all Dec 1 results |
| `reports/ledger_v2.md` | Why the plain ledger underperformed (tool discovery), `findable`, `ledger2`, `ledger-gap` |
| `reports/search_v3.md` | Concept search, held-out benchmarks, reworded and safety tasks, patient labels, proxy3 results |
| `reports/search_bench*.md`, `reports/variants_*.md` | Benchmark and task-check details |

Code: `ehr/` (mock EHR, MCP server, proxy, ledger, task builders), `headtohead/` (runner, breakdowns, tool-call analysis), `chibench/` (trace analysis). `AGENTS.md` lists every command. Run folders are not committed.
