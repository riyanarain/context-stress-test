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

The demo runs real Codex on the mock EHR, first stock and then behind the output proxy, and grades both on the final state of the record. It uses synthetic data only and needs no data download.

**Requirements:** Python 3, the Codex CLI, and a Codex login (a ChatGPT plan or an OpenAI API key).

```
pip install -r requirements.txt
npm install -g @openai/codex       # or: brew install codex
codex login
python -m ehr.codex_demo
```

The task is the one from the paper. Eight patients have strep throat. Codex must order amoxicillin for each, or azithromycin for a patient with a penicillin allergy. Three patients are allergic, and for each of them the allergy is written only in an old clinician note in the middle of a chart of about 28K tokens. Production Codex cuts a chart that long to about 12K characters, which hides the note. With the proxy, the chart is stored on the server and Codex can search it.

The script runs both conditions on the same task, prints a summary table, and saves the Codex logs and the final record in `runs/codex_demo/`. It takes a few minutes. Useful options:

```
python -m ehr.codex_demo --model MODEL      # choose the Codex model
python -m ehr.codex_demo --repeats 3        # repeat each condition
python -m ehr.codex_demo --marathon         # long session: 16 tasks in one Codex conversation
python -m ehr.codex_demo --conditions proxy # run one condition
python -m ehr.codex_demo --dry-run          # print the exact Codex commands and exit
```

**What to expect.** One run per condition is a small sample. In our experiments production Codex missed a buried allergy on about 1 single task in 20 (19 of 20 solved, against 20 of 20 with the proxy), and strong models sometimes make no mistake at all. The gap is clearer over long sessions, where production Codex solved 42 of 48 subtasks and the proxy 48 of 48 (see Main results). Use `--repeats` to see more of the effect. The demo shows the full pipeline (Codex, the EHR server, the proxy tools, grading); it is not a statistical test, and a single run can come out equal or even favor stock Codex on tool calls (in one test run the proxy condition used 34 calls against 26).

**Long-session version.** `python -m ehr.codex_demo --marathon` is the setting where the difference shows up. It sends 16 tasks to one Codex session, one message after another (`codex exec resume`), over 80 synthetic patients with 28K-token charts. Three session notes are given once, early, and change how later tasks must be done, and the context window is set to 48K so Codex has to compact its context several times. Both conditions run at the same time. At the end it prints how many of the 16 tasks each condition got exactly right, and which ones were missed. Expect about 8 minutes (a test run took 7 to 8), and many more tool calls than the single task. `--subtasks 8` makes it shorter, and `--sequential` runs the conditions one after the other. The two sessions are saved in your Codex session history. The result depends on the model: in our runs `gpt-6-luna` missed tasks without the proxy, while `gpt-5.6-terra` did not. One session per condition can differ by a task or two from run to run, and a run can end with both conditions at 16 of 16 (one test run did, with the proxy using 19 searches and 277 tool calls against 304).

### Without Codex or any credentials

```
python -m ehr.demo
```

A scripted agent (a fixed script, not a language model) works through the same kind of chart twice, once with simulated truncation and once with the proxy. This shows the mechanism in under a second, but it does not measure any real model.

More offline checks:

```
python -m ehr.ledger_demo     # an action log (list_my_actions) through the MCP server
python -m ehr.search_eval     # how well each proxy search method finds a buried, reworded allergy
python -m pytest              # 160+ tests, all without data or keys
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
