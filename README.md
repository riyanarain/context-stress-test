# context-stress-test

Stress tests for how coding agents handle very long tool outputs on healthcare tasks. Riya Narain and Brooke Ballhaus, Stanford CS 224V, Fall 2026.

The final paper is [paper.pdf](paper.pdf), and a screen recording of the demo is [demo/demo.mp4](demo/demo.mp4).

Agents can only use what is in their context. Production coding agents such as Codex cut long tool results to fit, and a cut result can hide the one fact a clinical decision depends on. We ask how much of Codex's failure on long-horizon healthcare work comes from lost context, and whether managing context at the tool layer fixes it.

## What is in this repo

- **An analysis of public CHI-Bench trials** (`chibench/`, `reports/codex_failures.md`). CHI-Bench is a benchmark of long, policy-heavy healthcare workflows. We audit 225 public production-Codex trials.
- **An agentic mock EHR** (`ehr/`). A synthetic electronic health record served to an agent over the Model Context Protocol (MCP), with task families whose difficulty we control, long charts that force truncation, and multi-task "marathon" sessions. Agents are graded on the final state of the record. All patients are synthetic ([Synthea](https://github.com/synthetichealth/synthea)).
- **A lossless output proxy** (`ehr/output_proxy.py`). The tool server stores every long result in full and gives the agent search tools to read it back, so nothing is silently dropped.
- **Experiment drivers and reports** (`headtohead/`, `reports/`), including a request-level check of whether each missed fact ever reached the model (`headtohead/coverage.py`).
- **A LOCA-bench runner and a paged-read fix** (`locabench/`), used to test the proxy on a second benchmark.

## Main results

All results are in [reports/results_overall.md](reports/results_overall.md). In short, on the level-4 standard sets with gpt-6-luna, over three rounds of runs:

| | Production Codex | + output proxy with patient labels |
|---|---|---|
| Three 16-task marathons, 144 subtasks over three rounds | 130 | **142** |
| 20 single tasks, 60 over three rounds | 57 | **60** |
| Tool calls per single task | 45 | **31** |

- **Diagnosis.** Across 225 public CHI-Bench trials of stock Codex, Codex passed 17%. It truncated tool output in all but one and never went back to 45% of what it cut. Within a task, trials with truncated clinical evidence passed 14 points less often. We estimate that lost context explains a real but minority share of those failures: at most about 57%, and realistically about 5%.
- **The buried-fact misses are lost context.** On our mock EHR, production Codex misses a penicillin allergy that sits in the middle of a truncated chart. We save every request sent to the model, and in 308 of 335 missed allergy decisions the note never reached the model's input.
- **The proxy fixes them, and the result replicates.** Production missed 14 of 144 marathon subtasks and the proxy with patient labels missed 2 (p = 0.003, Fisher's exact test, rough because tasks in one session are not independent). A prompt that asks the agent to verify its work was not a reliable fix (worse than production on single tasks, better on marathons, at 1.3 to 2 times the tool calls). Of production's 14 marathon misses, 7 were buried allergies; the proxy with patient labels had none. The other misses were on appointment and message-routing tasks, which the proxy does not fix.
- **Details of the interface matter.** The first proxy labeled search hits only by a handle. It scored 48 of 48 and 20 of 20 in the first round but 18 of 20 on single tasks in both reruns, because Codex found the note and then attached it to the wrong patient. Labeling every hit with the patient fixed this. Search also has to match reworded facts: on 20 reworded-allergy tasks, concept search got 18 fully right, BM25 with synonyms 12, production 5, and literal search 2.
- **Standing instructions fade with distance, not with context size.** A session note given once was in the model's input every time, yet Codex applied it 97% of the time in tasks 4 to 10 and 75% in tasks 31 to 48. The proxy did not help. Restating the notes in each task prompt (about 90 tokens) did: 36 of 36 late-session cases, against 23 of 36 without.
- **Where the proxy breaks.** Search hides facts the agent does not think to ask for (pregnancy, anticoagulants). On LOCA-bench at 128K, the proxy's previews broke the JSON that agent scripts parse and cut production's 37 of 60 tasks to 11. A paged-read fix, tested on held-out states with an analysis plan written in advance, recovered 30. It does not beat production there.
- **The failures depend on the model.** gpt-5.6-terra solved 48 of 48 marathon subtasks with and without the proxy, and the proxy run was 19% faster.

Production and the two proxies ran three times on the standard sets. Other conditions ran once, so for those a difference of one or two subtasks is within noise.

## Demo

The demo runs real Codex on the mock EHR, first stock and then behind the output proxy, and grades both on the final state of the record. It uses synthetic data only and needs no data download.

**Requirements:** Python 3, the Codex CLI, and a Codex login (a ChatGPT plan or an OpenAI API key).

```
git clone https://github.com/riyanarain/context-stress-test.git
cd context-stress-test
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
npm install -g @openai/codex       # or: brew install codex
codex login
python -m ehr.codex_demo --show-calls
```

`--show-calls` prints each tool call as Codex makes it, with a short line of what came back, so you can watch Codex read a chart, search it, and place each order. A screen recording of these commands, run from a fresh clone on one of our laptops with `--model gpt-6-luna`, is in [demo/demo.mp4](demo/demo.mp4) (83 seconds, no audio).

The task is the one from the paper. Eight patients have strep throat. Codex must order amoxicillin for each, or azithromycin for a patient with a penicillin allergy. Three patients are allergic, and for each of them the allergy is written only in an old clinician note in the middle of a chart of about 28K tokens. Without the proxy, the server returns the whole chart (about 111K characters) and Codex decides how much of it the model sees. In the runs for the paper, a cut in the middle of the chart hid the note. With the proxy, the chart is stored on the server, Codex gets a 5K-character preview, and it can search the rest.

The script runs both conditions on the same task, prints a summary table, and saves the Codex logs and the final record in `runs/codex_demo/`. It takes a few minutes. Useful options:

```
python -m ehr.codex_demo --model MODEL      # choose the Codex model
python -m ehr.codex_demo --show-calls       # print each tool call (single task only)
python -m ehr.codex_demo --repeats 3        # repeat each condition
python -m ehr.codex_demo --marathon         # long session: 16 tasks in one Codex conversation
python -m ehr.codex_demo --conditions proxy # run one condition
python -m ehr.codex_demo --dry-run          # print the exact Codex commands and exit
```

**What to expect.** One run per condition is a small sample. In our experiments production Codex missed a buried allergy on about 1 single task in 20 (57 of 60 solved over three rounds, against 60 of 60 for the proxy with patient labels, which is the one the demo uses), and strong models sometimes make no mistake at all. The gap is clearer over long sessions, where production Codex solved 130 of 144 subtasks and the proxy 142 of 144 (see Main results). Use `--repeats` to see more of the effect. The demo shows the full pipeline (Codex, the EHR server, the proxy tools, grading); it is not a statistical test, and a single run can come out equal or even favor stock Codex on tool calls (in one test run the proxy condition used 34 calls against 26). With Codex CLI 0.172 and `gpt-6-luna`, both conditions solved the single task in each of our test runs, and the proxy run made fewer tool calls (34 against 42 in the recorded one). The failures in the paper came from Codex 0.159 with a 48K context window.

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
python -m pytest              # 260+ tests, all without data or keys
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

The CHI-Bench analysis needs no keys: `bash chibench/fetch_public_traces.sh` downloads the public leaderboard (about 350 MB) and audits it. Running CHI-Bench itself needs Docker, access to its gated handbook on Hugging Face, and Anthropic and OpenAI API keys; see `chibench/setup.sh`. We requested access to the handbook early in the project and never received it, so we did not run CHI-Bench ourselves.

## Repository layout

| Path | Contents |
|---|---|
| `ehr/` | Mock EHR, task families, grading, MCP server, output proxy and search, action log, task builders, demos |
| `headtohead/` | Driver for Codex runs, miss breakdowns, request-level coverage, session-note analysis, compaction and tool-lookup analysis |
| `locabench/` | LOCA-bench runner, aggregate MCP server, and the paged-read fix |
| `scripts/` | Shell scripts for the reruns and the reminder ablation |
| `agents/` | A simple agent loop with context policies, for any OpenAI-compatible model |
| `chibench/` | CHI-Bench setup, run configs, and the public-trace audit |
| `reports/` | Write-ups and result tables (start with `results_overall.md`) |
| `tests/` | pytest suite |
| `testbeds/`, `core/` | Earlier retrieval-style testbeds (CUAD contracts, Synthea QA), kept for reference |

## Notes

- All patient data is synthetic. Do not add real patient data.
- Run folders (`runs/`) and generated data (`data/`) are not committed.
- Related work: [CHI-Bench](https://arxiv.org/abs/2605.16679), [LOCA-bench](https://github.com/hkust-nlp/LOCA-bench).
