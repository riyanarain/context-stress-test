# Overall results (as of Dec 7, 2026)

CS 224V, Riya Narain and Brooke Ballhaus. This page collects every result in one place and points to the detailed report for each. It replaces the Dec 3 version. Several claims on that page did not hold up and are corrected here (see "What changed since Dec 3").

## Summary

1. **Lost context explains a real but minority share of production Codex's CHI-Bench failures.** Codex passed 17% of 225 public stock-Codex trials. 61% of failed trials had evidence or policy text cut off and never retrieved. A fix that only restores lost output could address at most about 57% of failures, realistically about 5%.
2. **On our mock EHR, the buried-fact misses are lost context, and we can show it request by request.** In 308 of 335 missed allergy decisions, the note never reached the model's input.
3. **A lossless output proxy at the tool server fixes those misses, and it replicates.** Over three rounds, the proxy with patient labels (`proxy3p`) missed 2 of 144 marathon subtasks and 0 of 60 single tasks. Production missed 14 and 3. The proxy used about 31 tool calls per single task against production's 45.
4. **Patient labels matter.** Proxy v1 looked perfect in round 1 (48 of 48, 20 of 20) but scored 18 of 20 on single tasks in both reruns. In all four misses the search found the allergy note and Codex did not connect the hit to the right patient. `proxy3p` labels every hit with the patient and made no such error.
5. **Search has to match meaning.** On reworded allergies, concept search got 18 of 20 tasks fully right, against 5 for production and 2 for literal search. BM25 with a synonym table got 12, so most of the gain does not depend on our hand-written concept table.
6. **Session notes fade with distance, not with context size, and a reminder fixes it.** The appointment note was in the model's input in every one of 690 cases. Codex applied it 97% of the time in tasks 4 to 10 and 75% in tasks 31 to 48. Restating the notes in each task prompt (about 90 tokens) brought late-session application to 36 of 36, from 23 of 36.
7. **The proxy has limits, and we measured them.** Search hides facts the agent does not think to ask for (pregnancy, anticoagulants). On LOCA-bench 128K, the proxy's previews broke the JSON that agent scripts parse and cut production's 37 of 60 to 11. A paged-read fix, tested on held-out states with a plan written in advance, recovered 30.

## Setup

- **CHI-Bench analysis:** 225 public leaderboard trials of stock Codex (third-party agents built on Codex are left out), plus a cross-harness snapshot. We could not run CHI-Bench ourselves.
- **Mock EHR:** synthetic Synthea patients served to Codex as an MCP tool server, graded on the final state of the record. Level 4: each chart read is about 28K tokens in a 48K window, so production Codex truncates the middle. Distance tasks bury a penicillin allergy mid-chart. Marathons put 16, 32 or 48 tasks in one session with session notes that change later tasks.
- **Agent:** Codex 0.159, launched by a runner that sets the model, context window and MCP server. Main model gpt-6-luna; second model gpt-5.6-terra.
- **Standard sets:** three 16-task marathons (48 subtasks) and 20 level-4 single tasks.

## Conditions

| Condition | What it is |
|---|---|
| `codex-shipped` | Production Codex, stock |
| `+verify` | Prompt addition: list required actions, re-read records, re-query truncated output |
| `+proxy` | Proxy v1: long results stored under a handle; literal `search_output` and `read_output` |
| `+proxy3p` | Proxy v3 with patient labels: concept search, every hit names the patient |
| `+proxy2-bm25-syn-p` | Same as `proxy3p` with BM25 and a synonym table in place of the concept table |
| `+proxy3p+findable+ledger2` | "All changes": `proxy3p`, findable tool descriptions, and the action ledger |
| `+proxy3p+pagedread-loca` | `proxy3p` with paged reads that keep JSON whole (LOCA-bench only) |

## Standard tasks, three rounds (gpt-6-luna, 48K window)

| | Round 1 | Rerun A (Dec 7) | Rerun B (Dec 7) | Total |
|---|---|---|---|---|
| **Marathon subtasks** | | | | |
| Production | 42/48 | 41/48 | 47/48 | 130/144 |
| Proxy v1 | 48/48 | 48/48 | 47/48 | 143/144 |
| Proxy v3 with labels | 48/48 | 47/48 | 47/48 | 142/144 |
| **Single tasks** | | | | |
| Production | 19/20 | 18/20 | 20/20 | 57/60 |
| Proxy v1 | 20/20 | 18/20 | 18/20 | 56/60 |
| Proxy v3 with labels | 20/20 | 20/20 | 20/20 | 60/60 |

- Marathons, Fisher's exact test against production: proxy v1 p < 0.001, proxy v3 p = 0.003. Rough, because tasks within a marathon are not independent.
- Production's eight marathon misses in the reruns: four buried-allergy tasks and four appointment tasks.
- Round 1 for production and proxy v1 ran Nov 29 to 30 on one laptop. Round 1 for proxy v3 ran in early December on the other, where a separate production run that week scored 45/48.
- Verify prompt (one run): 45/48 and 17/20 at about twice the tool calls.

## Why each miss happened (request-level coverage)

For every missed decision we checked whether the deciding note was in any request sent to the model.

- **Buried allergy:** never shown in 308 of 335 misses.
- **Session note:** in context in 106 of 106 misses.


## Reworded and safety tasks (40 tasks, one run each)

A task counts only if all eight patients are handled correctly.

| Condition | Wording (of 20) | Safety (of 20) | Decisions never shown |
|---|---|---|---|
| Production | 5 | 1 | 43 |
| Proxy v1 (literal search) | 2 | 1 | 58 |
| BM25 + synonyms | 12 | 3 | 28 |
| Proxy v3 with labels | 18 | 6 | 10 |
| All changes | 18 | 8 | 9 |

Safety stays hard for every condition. Search conditions lose on anticoagulants (13 of 20 patients against production's 19) because the agent searches for the risk, not the drug. BM25 does worse than production on pregnancy (8 of 18 against 15) because charts say "G3P2" or "quickening".

## Longer sessions (three runs each)

| Condition | 32 tasks | 48 tasks |
|---|---|---|
| Production | 91/96 | 131/144 |
| Proxy v1 | 95/96 | 131/144 |
| Proxy v3 with labels | 92/96 | 127/144 |
| All changes | 92/96 | 137/144 |

Session length alone does not separate the conditions. The misses are mostly the long-range appointment note.

- **Position:** applied 97% in tasks 4 to 10, 94% in 11 to 20, 86% in 21 to 30, 75% in 31 to 48.
- **Context size does not predict a miss:** 90%, 89% and 91% applied below 20K, at 20 to 30K and at 30 to 40K input tokens.
- **The proxy did not help:** on long marathons the proxy conditions applied the note in 215 of 252 cases, against 79 of 84 for production (p = 0.04).
- **What predicts a hit:** the model's own text mentioning wellness visits (98% against 41%), and a compaction summary that restates the note (19 of 19 against 57 of 83 late in a session).

### Reminder ablation (Dec 7)

Same 48-task marathon, with the three session notes restated in every task prompt from task 4 on. Three runs each.

| | Subtasks, no reminder | Subtasks, reminder | Note applied in tasks 31 to 48, no reminder | With reminder |
|---|---|---|---|---|
| Production | 131/144 | 138/144 | 14/18 | 18/18 |
| Proxy v3 with labels | 127/144 | 138/144 | 9/18 | 18/18 |

- Late-session application, both conditions pooled: 36 of 36 against 23 of 36 (p < 0.001).
- Production applied the note in all 51 affected cases.
- Proxy v3 has four cases the script marks as misses. None is a forgotten note. Three are task 28, once per run: the inbox listing was 85 lines, the preview showed 46, and Codex did not read the rest, so it missed one request and one late update. Without the reminder it read the rest in all three runs. We do not know why that changed. The fourth is a miscounted 182-day cutoff.

## LOCA-bench 128K (60 held-out examples, gpt-6-luna)

| Condition | Solved (of 60) |
|---|---|
| Production | 37 |
| Proxy v3 with labels | 11 |
| Proxy v3 + paged read | 30 |

- Proxy against production: −43 points, p = 0.0005. The proxy's previews cut JSON mid-object, and agent scripts failed to parse it (parse errors in 32 of 60 proxy runs).
- Paged read against proxy: +32 points, p = 0.015.
- Paged read against production (the primary comparison): −11.7 points, 95% interval −25.0 to +1.7, p = 0.17. The fix does not beat production.
- State 0 was used to design the fix and is excluded. The analysis plan was written and hashed before the first run.

## Second model (gpt-5.6-terra)

Production, verify and proxy v1 all scored 48 of 48 on marathons; production and proxy v1 scored 20 of 20 on single tasks. The proxy was 19% faster per marathon. Proxy v3 with labels and all changes also scored 48 of 48. terra made none of the buried-allergy or session-note misses that gpt-6-luna made on 16-task marathons. Source: `reports/headtohead_results.md`.

## Offline search checks (no agent)

- **Held-out wordings** (40 level-4 charts): recall of a buried penicillin allergy was 4% for literal search, 53% for BM25 + synonyms, 94% for concept search. `reports/search_bench_test.md`.
- **Replay of Codex's real searches** (173 calls): on phrase queries literal search found 0 of 16 and BM25 16 of 16.

## What changed since Dec 3

- **Distraction hypothesis: ruled out.** The Dec 3 page called it untested. Input size at the booking request does not predict a session-note miss, and conditions with shorter tool results did no better.
- **"The proxy removes session-note misses": wrong.** That was true on 16-task marathons only. On 32 and 48 tasks the proxy conditions applied the note less often than production.
- **"Proxy v1 is perfect on the standard tasks": did not replicate on single tasks.** 18 of 20 in both reruns, from the missing patient labels.
- **"The remaining misses are judgment, not context": now measured.** Session-note misses are in context (106 of 106); allergy misses are not (308 of 335).

## Limits

- Three runs each for production and the two proxies on the standard sets; one run for the verify prompt. Reworded and safety tasks ran once per condition.
- Synthetic patients and tasks we wrote. The wording tasks, synonym list and concept table come from the same team.
- Long marathons were built by joining shorter ones, and only one session note tests long range.
- Round 1 used a different day, machine and account from later runs. Codex deferred the tool definitions in both: the deferral notice is in the saved requests of all 211 run folders from Nov 29 to Dec 1 (verify and proxy runs included) and of all 96 sampled December production runs.
- LOCA-bench ran at one data scale with one model.
- The CHI-Bench analysis is correlational and covers single tasks only.

## Where everything is

| Report | Contents |
|---|---|
| `reports/codex_failures.md`, `reports/chibench_public.md` | CHI-Bench failure categories and context evidence |
| `reports/chibench_proxy_bound.md` | How much of CHI-Bench the proxy could address |
| `reports/headtohead_results.md`, `reports/headtohead_breakdown.md` | Round-1 runs, both models, misses by cause |
| `reports/proxy_v2.md`, `reports/ledger_v2.md`, `reports/search_v3.md` | Proxy versions, tool discovery, concept search, patient labels |
| `reports/search_bench*.md`, `reports/variants_*.md` | Benchmark and task-check details |

Code: `ehr/` (mock EHR, MCP server, proxy, ledger, task builders), `headtohead/` (run driver, breakdowns, tool-call analysis), `chibench/` (trace analysis). `AGENTS.md` lists every command. Run folders are not committed.
