# context-stress-test

CS 224V project by Brooke Ballhaus and Riya Narain. Mentor: Vidhyakshaya Kannan.

Agents can only use what is in their context, and context management policies such as truncation, summarization, and compaction each lose information in different ways. We ask how much of production Codex's failure on long-horizon healthcare work comes from lost context, and whether the lab's context management release or a simple prompt fix helps.

See [AGENTS.md](AGENTS.md) for setup, commands, and repo details.

## Findings so far

All results in one place: [reports/results_overall.md](reports/results_overall.md).

1. **Where production Codex breaks on CHI-Bench** ([reports/codex_failures.md](reports/codex_failures.md)). Across 250 public leaderboard trials, production Codex passed 22%. Failures fall into six categories, led by wrong decisions and unfinished workflows. Codex truncated tool outputs in 224 of 250 trials and never went back to 45% of what it cut, and within the same task, trials with truncated clinical evidence passed 29 points less often.
2. **Controlled head-to-head runs** ([reports/headtohead_results.md](reports/headtohead_results.md)). On our agentic EHR, production Codex solved single tasks, 8-task marathons, and marathons with session notes perfectly, and it paged back after truncation whenever the tools allowed. It failed only when a needed fact sat in a truncated output with no way back (ordering amoxicillin for patients with a buried penicillin allergy). The lab's release never made a wrong decision when it finished but crashed in several runs. Our verify-before-finishing prompt cost up to 2x the tool calls with an inconsistent effect. A lossless output proxy (long tool results stored on the server, with tools to search and read them back) was the only condition with no errors: 20 of 20 level-4 tasks and 48 of 48 tasks across three 16-task marathons (production Codex: 42 of 48), at the same cost as production.
3. **How much the proxy could fix on CHI-Bench** ([reports/chibench_proxy_bound.md](reports/chibench_proxy_bound.md)). 59% of production Codex's failed trials had evidence or policy output truncated and never accessed again, so the proxy could address at most about 55% of failures. Using the within-task pass-rate gap, the realistic estimate is about 10% of failures (pass rate from 22% to about 30%).
4. **Conclusion so far.** Lost context explains some failures, mostly when information cannot be re-accessed, and fixing it at the tool layer works better than prompting, but not the bulk of CHI-Bench failures, which look like domain reasoning and process errors.
5. **In progress: proxy v2 and Dec 1 runs** ([reports/proxy_v2.md](reports/proxy_v2.md), branch `proxy-v2-all`). Five additions behind server flags: store every result, search across all outputs, smarter search (ranked, synonyms), an automatic action log, and evidence links. On production Codex, the action log alone got 40 of 48 marathon subtasks and 20 of 20 single tasks; search alone got 30 of 32 so far. The lab harness crashes trace to one bug in its data-structure check; with a one-line schema hint, the lab release finished every marathon (44 of 48, all misses the buried allergy). The production allergy misses trace to tool discovery: after compaction, Codex re-finds tools by keyword and can lose the search tool. With tool descriptions that match those keywords plus a pushed action log (`findable+ledger2`), production Codex got 46 of 48 marathon subtasks and 20 of 20 single tasks, against 40 of 48 for the plain log. The best condition was proxy v3 concept search with patient labels (`proxy3p`, branch `all-v3`): 48 of 48 and 20 of 20, matching proxy v1 on the same day.

6. **In progress: proxy v3 search and comparison tasks** ([reports/search_v3.md](reports/search_v3.md), branch `search-v3`). A new search method matches drug classes both ways, says so when nothing mentions the named drug, collapses repeated notes, and flags possible negations. On held-out wordings written by an agent that never saw the code, it found a buried penicillin allergy in 94% of chart searches (bm25 with synonyms: 53%, literal: 4%) and every allergy in a replay of 486 real Codex searches. New `wording` and `safety` tasks (varied allergy wordings; an unsafe prescription whose reason the instructions never name) are built for the three-way comparison with the lab's release. First quick runs (21, gpt-6-luna): production + proxy3 caught 17 of 17 buried allergies in varied wording against 9 of 17 for the lab's release (with a schema hint), solved all 16 marathon subtasks against 13, and was close on unmentioned facts (21 of 24 decisions against 20). Small samples; the full run is still to do.

## Testbeds and tools

- `chibench/`: CHI-Bench setup and run configs, a trace audit for any CHI-Bench trial folder, and the production Codex failure analysis. Running CHI-Bench itself needs Anthropic and OpenAI API keys, which this project did not have; the analysis uses the public leaderboard traces.
- `ehr/` and `headtohead/`: an agentic mock EHR served over MCP, task families with controlled difficulty (up to long charts without paging), CHI-Bench-style marathons with session notes, and a runner that drives the lab's Codex release on it.

## The agentic mock EHR

An electronic health record system built on Synthea synthetic patients (no real patient data). The agent works through tools: reading labs, medications, encounters, allergies, and a clinician inbox, and holding or ordering medications, scheduling appointments, messaging clinicians, and cancelling earlier actions. It is graded on the final state of the system.

Four task families each vary one difficulty factor at three levels, with the environment size held about constant (8 patients, about 55K to 75K tokens):

| Family | Difficulty factor | Hard level |
|---|---|---|
| update | Facts that change over time | Earlier potassium values contradict the latest, and new results arrive mid-task |
| distractor | Similar distractors | Near-miss A1c values and visit dates right at the thresholds |
| distance | Where a needed fact sits | Penicillin allergy only in a clinician note 8 to 15 years back |
| interleave | Interleaved goals | Amendments to earlier inbox requests arrive mid-task |

Scripted strategies with one known weakness each confirm the knobs work. Each strategy is fully correct at level 0 and fails at the level that targets its weakness (`python -m ehr.difficulty_check`):

| Family | Strategy | L0 | L1 | L2 |
|---|---|---|---|---|
| update | uses the earliest value | 1.00 | 0.00 | 0.00 |
| update | never rechecks after acting | 1.00 | 1.00 | 0.00 |
| distractor | off-by-one thresholds | 1.00 | 1.00 | 0.00 |
| distance | reads only the first 3000 characters | 1.00 | 1.00 | 0.40 |
| interleave | ignores amendments | 1.00 | 0.00 | 0.00 |
| interleave | reads the inbox once | 1.00 | 1.00 | 0.00 |

## Context policies compared

- full: keep the whole history
- truncate: cap each tool output, keeping head and tail
- summary: replace older turns with a model-written summary when the history passes a token budget
- planned: production Codex compaction and the lab's context-management release, if feasible

## Quick start

```
pip install -r requirements.txt
bash testbeds/biomedical/download.sh
python -m ehr.generate
python -m agents.run --client oracle --out runs/oracle-check     # no API key needed
cp .env.example .env                                            # add LLM_API_KEY, LLM_MODEL
python -m agents.run --levels 0 2 --limit 1 --out runs/pilot
python -m agents.report runs/pilot
```

## Earlier testbeds

`testbeds/legal` (CUAD contracts) and `testbeds/biomedical` (Synthea charts) are retrieval-style question answering over document collections, built in week 6. They are not agentic, so they are no longer the main testbed, but the Synthea download script is reused. Related benchmark: LOCA-bench (https://github.com/hkust-nlp/LOCA-bench).

## Tests

```
python -m pytest
```
