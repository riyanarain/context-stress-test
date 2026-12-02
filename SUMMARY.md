# Project summary (as of Dec 1)

CS 224V, Riya Narain and Brooke Ballhaus. Mentor: Vidhya Kannan. Presentation Dec 4.

Results through Dec 1, including proxy v3 and the action-log work, are in [reports/results_overall.md](reports/results_overall.md).

## Question

Where does production Codex break on long healthcare workflows, how much of that is lost context, and can a context-management fix close the gap?

## Results

1. CHI-Bench failure categories. Production Codex passed 22% of 250 public leaderboard trials. Failures fall into 6 categories: wrong decision, workflow incomplete, wrong field in the record, weak rationale, inconsistent across stages, and weak communication. We proposed 5 fixes (A to E).
2. Context evidence. Codex truncated tool outputs in 224 of 250 trials and never went back to 45% of what it cut. Within the same task, trials with truncated clinical evidence passed 29 points less often.
3. Head-to-head on our mock EHR (gpt-6-luna, 48K window, long charts with no paging). The lossless output proxy was the only condition with no misses.

| Condition | 20 single tasks | Three 16-task marathons (48 tasks) |
|---|---|---|
| Production Codex | 19 | 42 |
| Lab's Codex release | 19 (1 crash) | 42 |
| Production + verify prompt | 17 | 45 |
| Production + proxy | 20 | 48 |

   Proxy against production and against the lab's release, p = 0.03 (Fisher's exact test, rough because tasks within one marathon are not independent). The proxy used the same number of tool calls as production or fewer. On 8-task marathons every condition except the lab's release was perfect or near perfect.

4. Why production missed. Two causes: amoxicillin ordered for a patient whose penicillin allergy was buried mid-chart and cut off, and a session note from task 3 not applied in later tasks. The proxy fixed both. The note survived compaction (56 of 58 times), so production had the instruction and did not follow it. Our hypothesis is distraction from long truncated outputs.
5. Link back to CHI-Bench. 59% of Codex's failed trials had evidence or policy text cut off and never retrieved. A proxy-style fix could address at most about 55% of failures, and realistically about 10% (pass rate from 22% to about 30%). Lost context is a real but minority cause.
6. Second model (gpt-5.6-terra). Production made no misses (20 of 20 single tasks, 48 of 48 marathon tasks), so the failure depends on the model. The proxy matched it (20 of 20, 48 of 48) with fewer calls and 19% less time. The lab's release missed 2 single tasks and 5 of 48 marathon tasks; verify missed 1 single task and none of 48 marathon tasks, at about 28% more calls.

## Conditions

- Production: `--harness codex-shipped`, stock Codex.
- Lab's release: `--harness codex`.
- Verify (fixes B and C): a prompt addition to list required actions, re-read records, and re-query truncated output before finishing.
- Proxy (fix A): tool results over 8,000 characters are stored on the server; Codex sees the first lines and a handle, and gets `search_output` and `read_output`. The prompt is unchanged.

## What is in the repo

| Path | What it is |
|---|---|
| `README.md` | Findings and an overview of the testbeds |
| `AGENTS.md` | Every command to set up, run, and analyze; read this before running anything |
| `reports/codex_failures.md` | Failure categories, context evidence, and the 5 proposed fixes |
| `reports/chibench_proxy_bound.md` | How much of CHI-Bench the proxy could address |
| `reports/headtohead_results.md` | All head-to-head results, with limits and next steps |
| `reports/headtohead_breakdown.md` | Every missed task by cause, and proxy tool use |
| `ehr/` | The mock EHR: environment (`env.py`), task families (`families.py`), marathons (`marathon.py`), grading (`grade.py`), MCP server (`mcp_server.py`), and the proxy (`output_proxy.py`) |
| `headtohead/run.py` | Runs the four conditions through the lab's release and grades them |
| `headtohead/breakdown.py`, `headtohead/compactions.py` | Miss breakdown and compaction counts |
| `chibench/` | Parsing and analysis of public CHI-Bench traces |
| `tests/` | 65 tests; run with `python -m pytest` |

Run folders stay on Riya's laptop and are not committed. The lab's paper and release are never committed.

## Mock EHR in brief

Synthetic Synthea patients served as an MCP tool server. Each task is a JSON file with instructions, patients, providers, an inbox, and timed events. Read tools: list_patients, get_patient, get_problem_list, get_medications, get_allergies, get_encounters, get_labs, read_inbox. Write tools: hold_medication, order_medication, schedule_appointment, send_message, cancel_action, finish. Four task families: update, distractor, distance, interleave. Level 3 pads charts to about 19K tokens per read; level 4 to about 28K with no paging. Marathons put 8 or 16 tasks in one session with session notes. Grading checks the final EHR state.

## Limits

- Two models, three marathons per condition on each.
- Synthetic patients and tasks we designed.
- The CHI-Bench analysis is correlational, and no Marathon traces are public.
- Three marathons per condition.

## To do before Dec 4

- [x] Finish the gpt-5.6-terra marathons and add them to the results
- [ ] Slides for Dec 4
- [ ] Virtual poster
- [ ] Late Thanksgiving weekend update (asked Vidhya)
