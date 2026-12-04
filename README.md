# context-stress-test

Stress tests for how coding agents handle very long tool outputs on healthcare tasks. Riya Narain and Brooke Ballhaus, Stanford CS 224V, Fall 2026.

Agents can only use what is in their context. Production coding agents such as Codex cut long tool results to fit, and a cut result can hide the one fact a clinical decision depends on. We ask how much of Codex's failure on long-horizon healthcare work comes from lost context, and whether managing context at the tool layer fixes it.

## What is in this repo

- **An analysis of public CHI-Bench trials** (`chibench/`, `reports/codex_failures.md`). CHI-Bench is a benchmark of long, policy-heavy healthcare workflows. We audit 250 public production-Codex trials.
- **An agentic mock EHR** (`ehr/`). A synthetic electronic health record served to an agent over the Model Context Protocol (MCP), with task families whose difficulty we control, long charts that force truncation, and multi-task "marathon" sessions. Agents are graded on the final state of the record. All patients are synthetic ([Synthea](https://github.com/synthetichealth/synthea)).
- **A lossless output proxy** (`ehr/output_proxy.py`). The tool server stores every long result in full and gives the agent search tools to read it back, so nothing is silently dropped.
- **Experiment drivers and reports** (`headtohead/`, `reports/`).

## Main results

All results are in [reports/results_overall.md](reports/results_overall.md). In short:

| | Production Codex | + verify prompt | + output proxy |
|---|---|---|---|
| 20 level-4 single tasks (gpt-6-luna) | 19 | 17 | **20** |
| Three 16-task marathons, 48 subtasks | 42 | 45 | **48** |
| Same marathons, second model (gpt-5.6-terra) | 48 | 48 | 48, 19% faster |

- Across 250 public CHI-Bench trials, production Codex passed 22%. It truncated tool output in 224 of them and never went back to 45% of what it cut. Within a task, trials with truncated clinical evidence passed 29 points less often.
- We estimate that lost context explains a real but minority share of those failures: at most about 55%, and realistically about 10%.
- On our mock EHR, production Codex misses a penicillin allergy that sits in the middle of a truncated chart. The proxy removes those misses without extra cost. A prompt that asks the agent to verify its work does not.
- A fix only helps if the agent can still find it after context compaction, and search has to match reworded facts (on held-out wordings, concept search found the buried allergy in 94% of charts, literal search in 4%).
- The remaining misses are judgment errors on instructions that were still in context.

Each condition ran once per task, so differences of one or two subtasks are within noise.

## Demo

These commands need only Python 3 (we use 3.12). No API keys, data downloads or network access.

```
pip install -r requirements.txt
python -m ehr.demo
```

`ehr.demo` runs a scripted agent on a synthetic chart through the real MCP server, twice. In the first run a simulated harness truncates long tool results, as production Codex does. In the second the output proxy stores them and the agent searches. Both runs are graded on the final record:

```
== Harness truncates long results (simulated)
  allergic patients caught: 0 of 3
  patients ordered correctly: 5 of 8   (task graded exact match: no; 26 tool calls)

== Lossless output proxy + search
  allergic patients caught: 3 of 3
  patients ordered correctly: 8 of 8   (task graded exact match: yes; 34 tool calls)
```

The agent is a fixed script, not a language model, so this shows the mechanism, not the measured results. Add `--verbose` to see every tool call.

More offline checks:

```
python -m ehr.ledger_demo     # an action log (list_my_actions) through the MCP server
python -m ehr.search_eval     # how well each proxy search method finds a buried, reworded allergy
python -m pytest              # 150+ tests, all without data or keys
```

## Reproducing the experiments

1. **Generate the tasks.** This downloads about 60 MB of Synthea sample data.
   ```
   bash testbeds/biomedical/download.sh
   python -m ehr.generate --families distance --levels 4 --out data/ehr_l4
   python -m ehr.marathon --levels 4 --out data/ehr_l4_long
   python -m ehr.difficulty_check          # scripted strategies confirm each difficulty knob works
   ```
2. **Run an agent.** There are two options.
   - *Any OpenAI-compatible model* through our own loop and context policies (full, truncate, summary). Put `LLM_API_KEY` and `LLM_MODEL` in `.env` (see `.env.example`), then `python -m agents.run --levels 0 2 --limit 1 --out runs/pilot` and `python -m agents.report runs/pilot`.
   - *Codex* through a runner command you supply (`python -m headtohead.run --runner-bin ...`). The runner's command-line contract is in the docstring of `headtohead/run.py`, and `tests/fake_runner.py` is a working stand-in. The runner we used for the reported Codex results is not included, so those runs cannot be repeated from this repo alone. Everything else here can.
3. **Analyze.** `python -m headtohead.run --report runs/h2h_l4`, `python -m headtohead.breakdown ...`. See [AGENTS.md](AGENTS.md) for every command and flag.

The CHI-Bench analysis needs no keys: `bash chibench/fetch_public_traces.sh` downloads the public leaderboard (about 350 MB) and audits it. Running CHI-Bench itself needs Docker, access to its gated handbook, and Anthropic and OpenAI API keys; see `chibench/setup.sh`.

## Repository layout

| Path | Contents |
|---|---|
| `ehr/` | Mock EHR, task families, grading, MCP server, output proxy and search, action log, task builders, demos |
| `headtohead/` | Driver for Codex runs, miss breakdowns, compaction and tool-lookup analysis |
| `agents/` | A simple agent loop with context policies, for any OpenAI-compatible model |
| `chibench/` | CHI-Bench setup, run configs, and the public-trace audit |
| `reports/` | Write-ups and result tables (start with `results_overall.md`) |
| `tests/` | pytest suite |
| `testbeds/`, `core/` | Earlier retrieval-style testbeds (CUAD contracts, Synthea QA), kept for reference |

## Notes

- All patient data is synthetic. Do not add real patient data.
- Run folders (`runs/`) and generated data (`data/`) are not committed.
- Related work: [CHI-Bench](https://arxiv.org/abs/2605.16679), [LOCA-bench](https://github.com/hkust-nlp/LOCA-bench).
