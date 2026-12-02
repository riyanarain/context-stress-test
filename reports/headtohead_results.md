# Head-to-head results: production Codex, the lab's release, and two fixes

Controlled runs on our agentic mock EHR (synthetic Synthea patients), run through the lab's Codex release (Codex 0.159) on a ChatGPT subscription. Context window 48K (Yucheng's recommended minimum). Model gpt-6-luna, except the first pilot, which used gpt-5.6-terra. Run folders stay on Riya's machine and are not committed.

Conditions:
- Production: `--harness codex-shipped`, stock Codex.
- Lab's release: `--harness codex`, which keeps what the agent collects in data structures checked after every call.
- Production + verify: production Codex with our prompt addition (fixes B and C in [codex_failures.md](codex_failures.md)): list required actions, re-read the records, and re-query any truncated output before finishing.
- Production + proxy: production Codex with the same prompt, behind a lossless output proxy. Tool results over 8,000 characters are stored on the server under a handle, the agent sees the first lines and a note, and two tools (`search_output`, `read_output`) read the rest back. See `ehr/output_proxy.py`.

## Results

| Experiment | Production | Lab's release | Production + verify | Production + proxy |
|---|---|---|---|---|
| Pilot, single tasks, 4 families, easy and hard (gpt-5.6-terra) | 1.00 on every completed run | 1.00 on every completed run | 1.00 on every completed run | not run |
| Hard marathon, 8 tasks, 40 patients | 8 of 8 tasks (131 calls, 192 s) | 8 of 8 (131 calls, 316 s) | 8 of 8 (158 calls, 265 s) | not run |
| Hard marathon with session notes | 8 of 8 (138 calls, 230 s) | 8 of 8 (127 calls, 503 s), after one crash | 8 of 8 (157 calls, 375 s) | not run |
| Long charts with paging (level 3), 5 tasks | 5 of 5 | 5 of 5 | 5 of 5 | not run |
| Long charts without paging (level 4), 20 tasks | 19 of 20 (45 calls per task) | 19 of 19 completed, 1 crash (42 calls) | 17 of 20 (86 calls) | 20 of 20 (41 calls, about 30 s per task) |
| Three 8-task marathons, long charts, no paging, session notes, 40 patients each | 24 of 24 tasks (138 calls, 232 s per marathon) | 20 of 24: two perfect, one crash at 4 of 8 (a perfect run took 743 s) | 23 of 24 (199 calls, 293 s) | 24 of 24 (141 calls, 222 s) |
| Three 16-task marathons, long charts, no paging, session notes, 80 patients each | 42 of 48 tasks (13, 14, 15 per marathon; about 288 calls) | 42 of 48 (14, 13, 15; about 296 calls), after one crash | 45 of 48 (15, 15, 15; about 354 calls) | 48 of 48 (16, 16, 16; about 282 calls) |

The pilot ran out of ChatGPT quota partway through (the account was on the Free plan), so not every task finished; all that did scored 1.00.

## What the runs show

1. **Production Codex is robust when information can be looked up again.** It solved single tasks, 8-task marathons, and marathons with session notes (instructions given once, early, that change later tasks) perfectly. On level 3 it hit truncation in every run (41 to 98 trace files mention it) and paged back to recover what was cut (16 to 67 paged reads per run).
2. **Failures appear when needed information only arrives in a truncated output with no way back.** At level 4, every failure was the same: amoxicillin ordered for a patient whose penicillin allergy note sat in the middle of a roughly 28K-token chart. This matches the CHI-Bench evidence, where truncated clinical evidence that was never revisited went with lower pass rates.
3. **The lab's release never made a wrong decision when it finished, but it was less reliable.** It crashed in 4 runs (for example `TypeError: unhashable type: 'list'` inside the runner) and took about 1.5 to 2.5 times as long as production. On a rerun it finished the 16-task marathon with 14 of 16 tasks correct, between production (13) and the verify prompt (15), using about as many tool calls as production.
4. **Our verify prompt is not a reliable fix.** It cost 1.3 to 2 times as many tool calls. Its effect was inconsistent: worse on level-4 single tasks (17 of 20 against 19 of 20) and better on the 16-task marathon (15 of 16 against 13 of 16). A prompt cannot recover information the harness has already dropped.
5. **The output proxy fixed the level-4 failure without extra cost.** It solved all 20 level-4 tasks and all 48 tasks across three 16-task marathons, the only condition with no errors, using the same or fewer tool calls as production. On the 16-task marathons, the gap over production and the lab's release (48 of 48 against 42 of 48) gives p = 0.03 by Fisher's exact test, and the gap over the verify prompt (45 of 48) gives p = 0.24. Tasks within one marathon are not independent, so these p-values are rough. Because the full output stays on the server, nothing the agent needs becomes unrecoverable, and because each result is short, the harness never truncates it. On 8-task marathons, where production made no errors, the proxy matched it at the same cost.
6. **Context loss explains some failures, not most.** Production Codex fails 78% of CHI-Bench trials, mostly through wrong decisions and unfinished workflows. In our controlled setting it rarely failed unless information was truly unrecoverable. Context management matters at the margin, but the bulk of CHI-Bench failures look like domain reasoning and process errors.

## Second model: gpt-5.6-terra

| Experiment | Production | Lab's release | Production + verify | Production + proxy |
|---|---|---|---|---|
| Long charts without paging (level 4), 20 tasks | 20 of 20 (43 calls) | 18 of 20 (48 calls) | 19 of 20 (96 calls) | 20 of 20 (40 calls) |
| 16-task marathons | 48 of 48 over three (277 calls, 625 s per marathon) | 43 of 48 over three (15, 15, 13; 1,900 to 2,520 s per marathon) | 48 of 48 over three (about 355 calls) | 48 of 48 over three (266 calls, 507 s) |

terra made none of the buried-allergy or session-note misses that gpt-6-luna made, so the failure depends on the model. On terra the proxy matched production at about 4% fewer tool calls and 19% less time. All four conditions ran the same three marathons.

## Why each condition missed ([headtohead_breakdown.md](headtohead_breakdown.md))

Every missed subtask or task across the level-4 runs, by cause (gpt-6-luna):

| Condition | Buried allergy | Session note forgotten | Crash or unfinished | Total |
|---|---|---|---|---|
| Production | 4 | 3 | 0 | 7 |
| Production + verify | 4 | 3 | 0 | 7 |
| Lab's release | 3 | 4 | 4 | 11 |
| Production + proxy | 0 | 0 | 0 | 0 |

- Every session-note miss was the same note: book diabetes follow-ups as annual wellness visits, given in task 3 and needed in later tasks. The other two notes were never missed.
- The proxy also removed the session-note misses, which it was not designed for. Fewer compactions do not explain it: on 16-task marathons the proxy compacted about as often as production (3.3 against 3.7 per run; `python -m headtohead.compactions`). The lab's release (7.0) and the verify prompt (5.3) compacted more. The note was not lost either: in 56 of 58 compactions across all four conditions, the text kept after compaction still stated it word for word (Codex keeps prior user messages through compaction). So production Codex missed these tasks with the instruction still in its context. Our hypothesis is distraction: production's context is filled with long truncated chart outputs, while the proxy keeps tool results short, so an early instruction competes with less text. We have not tested this directly.
- The proxy used only `search_output`, never `read_output`. On single tasks it searched every chart at least once (8 searches for 8 patients in 14 of 20 runs).

## Limits

- Small samples: three 16-task and three 8-task level-4 marathons per condition, and 20 single tasks at level 4. The gaps between conditions are not statistically meaningful yet.
- One model per experiment, synthetic patients, and tasks we designed.
- The lab's release crashed in several runs, so its numbers cover fewer completed runs.

## Next steps

- Run two or three more marathons per condition.
- Break marathon results down by subtask and session note, to see which kinds of information each condition loses.
- Try the comparison on a stronger model and at larger windows.
