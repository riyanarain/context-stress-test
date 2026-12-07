# AGENTS.md

Guide for coding agents (and people) working in this repo. Read this first.

## What this project is

CS 224V project by Brooke Ballhaus and Riya Narain. We study how much of production Codex's failure on long-horizon healthcare work comes from lost context, and whether managing context at the tool layer or with a prompt fix helps. Part one analyzes public CHI-Bench traces (`chibench/`, `reports/codex_failures.md`). Part two runs controlled comparisons on our agentic mock EHR (`ehr/`, `headtohead/`, `reports/headtohead_results.md`). Running CHI-Bench itself needs its gated handbook dataset on Hugging Face. We requested access and never received it, so the project did not run CHI-Bench.

Results are summarized in README.md and `reports/results_overall.md`. Update `reports/headtohead_results.md` when new runs finish.

To try the main result, run `python -m ehr.codex_demo` (real Codex, with and without the proxy; needs the Codex CLI and a login; add `--show-calls` to print each tool call, or `--marathon` for the 16-task session). With no credentials, `python -m ehr.demo` runs a scripted agent in under a second.

All patient data in this repo is synthetic. Do not add real patient data.

## CHI-Bench (public-trace analysis)

```
chibench/
  trajectory.py           parse CHI-Bench trial folders and ATIF trajectories (any harness)
  audit.py                one row of context and outcome features per trial
  analyze.py              per-submission tables and task-stratified context vs passing comparisons
  estimate.py             cost estimates from public leaderboard costs
  setup.sh                one-time CHI-Bench setup on your machine (Docker, Hugging Face, keys)
  run.sh                  run one of our configs through CHI-Bench's runner
  fetch_public_traces.sh  download the public leaderboard trials and audit them
  configs/                smoke_codex.yaml (3 tasks), domain_codex.yaml (25 tasks), marathon_codex.yaml
reports/chibench_public.md  audit of the 1,375 public leaderboard trials
```

Analysis of public traces needs no keys and no Docker:

```
bash chibench/fetch_public_traces.sh     # clones the leaderboard (about 350 MB), audits, writes reports/chibench_public.md
python -m chibench.estimate data/chibench/audit_public.csv --model gpt-5.5
```

Running trials needs Docker Desktop running, Python 3.12+, uv, approved access to the gated handbook (https://huggingface.co/datasets/actava/managed-care-operations-handbook), an ANTHROPIC_API_KEY (always: CHI-Bench's grader and simulated patients use Claude), and an OPENAI_API_KEY for Codex. Keys go in CHI-Bench's own `.env`, not ours.

```
bash chibench/setup.sh                                   # clones CHI-Bench to ../chi-bench and sets it up
bash chibench/run.sh chibench/configs/smoke_codex.yaml   # 3 trials, a few dollars; check cost first
bash chibench/run.sh chibench/configs/domain_codex.yaml --domain pa_um
bash chibench/run.sh chibench/configs/marathon_codex.yaml --domain pa_um
python -m chibench.audit ../chi-bench/logs/experiments --out data/chibench/audit_ours.csv
python -m chibench.analyze data/chibench/audit_ours.csv
```

Add `--dry-run` to `run.sh` to print commands without running them. Configs use `openai/gpt-5.5`; public costs put it near $1.85 per trial plus $0.05 to $0.30 for grading, and `gpt-5.6-luna` near $0.30. Change the `model` in a config to switch.

Audit signals (see `chibench/audit.py`): truncated tool outputs and tokens hidden (Codex), outputs offloaded to files and whether they were reopened (Claude Code), handbook reads and re-reads, peak prompt tokens (when the harness logs them), and which check groups failed. Public traces are correlational; only our controlled runs (same agent, context policy changed) test causes.

## Layout

```
chibench/             CHI-Bench setup, run configs, trace audit (see above)
reports/              generated analysis reports (committed)
ehr/                  agentic mock EHR (sandbox)
  records.py          loads Synthea CSVs into structured patient records; TODAY = 2021-12-01
  env.py              EHREnv: tools, state, mid-task events, write actions
  families.py         the 4 task families and their difficulty levels (0 to 4)
  grade.py            task rules and final-state grading
  generate.py         CLI: build task files
  oracle.py           cheating solver that reads hidden state (pipeline checks only)
  ledger.py           list_my_actions: automatic action log with evidence links (--ledger)
  codex_demo.py       demo: real Codex on a level-4 task or a 16-task marathon, stock vs behind the proxy (start here)
  demo.py             offline demo with a scripted agent (no model, no credentials)
  ledger_demo.py      offline scripted demo of list_my_actions
  ledger_replay.py    replay a logged run's calls with ledger v2 options, offline
  difficulty_check.py scripted strategies showing each difficulty knob works
  output_proxy.py     lossless output proxy and its search methods (Fix 2, below)
  search_eval.py      offline retrieval check of the proxy's search methods
  search_bench.py     held-out search benchmark (blind wordings, messy filler, replay of real searches)
  variants.py         wording and safety comparison tasks built from the level-4 tasks
  variants_check.py   offline checks of those tasks
agents/
  llm.py              OpenAI-compatible client, and OracleClient for offline runs
  policies.py         context policies: full, truncate, summary
  loop.py             runs one episode, writes a full trace
  run.py              CLI: run tasks x policies, resumable
  report.py           CLI: summary table by family, level, policy
core/                 shared helpers (set scoring, older QA task format)
testbeds/             older retrieval-style testbeds (CUAD legal, Synthea QA). Not agentic; kept for reference.
tests/                pytest suite; runs without data or API keys
data/                 generated data (gitignored)
runs/                 run outputs and traces (gitignored)
```

## Head-to-head: production Codex and fixes

`headtohead/run.py` runs mock-EHR tasks through a Codex runner, a command you supply with `--runner-bin`. The runner launches Codex (we used 0.159) with the EHR as an MCP server (`ehr/mcp_server.py`, no dependencies), so the agent reads records and takes actions through tools. The driver grades the final state from the state file the server writes after every call. The command-line contract the runner must follow is in the docstring of `headtohead/run.py`, and `tests/fake_runner.py` is a working stand-in. The runner used for the reported results is not part of this repo, so the Codex runs cannot be repeated from the repo alone; everything else (the EHR, task generation, proxy, grading, demo, analysis of public traces, tests) can.

A `--context-window` below the roughly 60K-token environment puts the agent under context pressure. We use 48K (the default) or more, because the system prompt alone takes a large share of a smaller window.

```
python -m headtohead.run --dry-run
python -m headtohead.run --families update --levels 2 --limit 1 --windows 48000 --out runs/h2h_smoke
python -m headtohead.run --levels 0 2 --limit 1 --windows 48000 --workers 2 --out runs/h2h_pilot
python -m headtohead.run --report runs/h2h_pilot
```

Defaults: model gpt-5.6-terra, ChatGPT subscription lane, 48K window, and three conditions: `codex-shipped` (production Codex), `codex-shipped+verify` (production plus our verify-before-finishing prompt, fixes B and C), and `codex-shipped+proxy` (production behind the lossless output proxy, below). The runner writes its run folders to `~/codex-runs`; results and per-run logs go to `runs/` (gitignored). Reruns skip completed runs. A run that ends with `usage_limit` means the ChatGPT quota ran out; wait and rerun.

### Long charts (level 3)

Level 3 reproduces the CHI-Bench failure we measured: a needed fact buried in a tool output long enough for Codex to truncate. Distance tasks at level 3 add about 600 routine visits per chart (a full `get_encounters` read is about 19K tokens) and put the allergy note near the middle. `get_encounters` and `get_labs` accept `offset` and `limit`, so an agent that notices the truncation can page back to it. Other families treat level 3 like level 2, so a level-3 marathon is a hard marathon with long charts (about 670K tokens of records).

```
python -m ehr.generate --families distance --levels 3 --out data/ehr_l3
python -m ehr.marathon --levels 3 --out data/ehr_l3
python -m headtohead.run --tasks data/ehr_l3/tasks --levels 3 --limit 0 --workers 1 --model gpt-6-luna --out runs/h2h_l3
python -m headtohead.run --tasks data/ehr_l3/marathon --levels 3 --limit 0 --workers 1 --model gpt-6-luna --out runs/h2h_l3
```

### No paging (level 4)

Level 4 is level 3 with about 900 extra visits per chart (a full `get_encounters` read is about 28K tokens) and no `offset`/`limit` arguments, so a full read is the only way to see the buried note. An agent whose harness truncates the output cannot get the middle back; a harness that keeps tool results in full can. At level 3 every condition paged through and solved every task, which is why level 4 exists.

```
python -m ehr.generate --families distance --levels 4 --out data/ehr_l4
python -m headtohead.run --tasks data/ehr_l4/tasks --levels 4 --limit 0 --workers 1 --model gpt-6-luna --out runs/h2h_l4
```

### Marathon runs (with session notes)

`ehr/marathon.py` builds CHI-Bench-style marathons: 8 subtasks (two of each family, one level) with disjoint patients in one shared EHR (40 patients, about 350K to 480K tokens of records). The runner sends subtask 1 as the prompt and the rest as `--follow-up` messages in the same session. The same subtasks are also written as standalone tasks, so the report shows each condition's drop from one-at-a-time to one session. Subtasks are graded separately on their own patients' actions. Tasks 1 to 3 each carry a session note (reroute a prescriber's messages, skip a transferred patient, book diabetes follow-ups as annual wellness visits) that changes a later task. Notes exist only in the conversation, so following them later tests whether context management keeps them. Without notes, every condition solved the hard marathon perfectly (gpt-6-luna, 48K), because everything else can be looked up again. Standalone versions carry their notes in their own instructions. `--no-notes` builds marathons without them.

```
python -m ehr.marathon --levels 0 2                    # data/ehr/marathon and data/ehr/marathon_singles
python -m headtohead.run --tasks data/ehr/marathon data/ehr/marathon_singles --levels 2 --limit 0 --workers 2 --out runs/h2h_marathon
python -m headtohead.run --report runs/h2h_marathon    # includes the marathon vs single table
```

## Setup

```
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
bash testbeds/biomedical/download.sh          # Synthea CSVs into data/raw/synthea/csv (about 60 MB zip)
python -m ehr.generate                         # 60 tasks into data/ehr/tasks
python -m pytest                               # should pass
python -m ehr.difficulty_check                 # sanity check of the difficulty knobs
python -m agents.run --client oracle --out runs/oracle-check   # pipeline check, no API key
```

Generation is deterministic for a given `--seed`, so everyone gets identical tasks. Do not commit `data/` or `runs/`.

## API keys

Put credentials in `.env` in the repo root (gitignored; see `.env.example`):

```
LLM_API_KEY=...
LLM_BASE_URL=https://openrouter.ai/api/v1     # omit for OpenAI itself
LLM_MODEL=...
```

Any OpenAI-compatible chat completions endpoint with tool calling works: OpenAI, OpenRouter, Groq, Gemini's OpenAI-compatible endpoint, or Anthropic's OpenAI SDK compatibility endpoint. Never commit keys. Never print keys in logs or traces.

## Running experiments

Start small. Each episode can use hundreds of thousands of prompt tokens, because the whole history is resent on every model call.

```
# pilot: 1 task per cell, easy vs hard, all policies
python -m agents.run --levels 0 2 --limit 1 --out runs/pilot --price-in 0.15 --price-out 0.6
python -m agents.report runs/pilot

# full grid
python -m agents.run --out runs/main --workers 4
python -m agents.report runs/main --csv
```

`--price-in` and `--price-out` are USD per million tokens for your model and only affect the cost column. Reruns skip finished episodes, so an interrupted run can be resumed with the same command. Use `--temperature -1` for models that reject a temperature setting.

Gemini notes: the free tier allows only about 20 requests per day per model, and one episode can need 20 to 80 requests, so real runs need a paid tier (set a budget alert first). `--reasoning-effort low` makes Gemini 3 models faster and cheaper.

Useful flags: `--reasoning-effort`, `--families`, `--levels`, `--limit` (tasks per family and level), `--policies`, `--max-steps` (default 80), `--truncate-chars` (default 3000), `--summary-budget` (tokens, default 16000).

## Task families

| Family | Rule the agent must follow | Difficulty factor | L0 | L1 | L2 |
|---|---|---|---|---|---|
| update | Hold lisinopril and message its prescriber if the latest potassium is above 5.0 | Facts that change | one value | several values, earlier ones on the other side of 5.0 | as L1, plus new results posted mid-task that flip two patients |
| distractor | Schedule a Diabetes follow-up if latest A1c is above 6.5 and the last encounter was over 182 days ago | Similar distractors | far from thresholds | closer | near-misses (A1c 6.4 or 6.5, 176 to 182 days) |
| distance | Order amoxicillin for strep, or azithromycin if there is a penicillin allergy | Where the needed fact sits | allergy list | note 6 to 18 months back | note 8 to 15 years back, deep in the encounter list |
| interleave | Carry out inbox requests; later messages change or cancel earlier ones | Interleaved goals | 5 independent requests | plus 2 amendments | amendments arrive after the 3rd write action |

Default tasks have 8 patients and an environment of about 55K to 75K tokens. Levels within a family use the same patients (same seed and index), so only the difficulty factor changes.

Grading (`ehr/grade.py`) recomputes the expected actions from the final environment state, so mid-task events count only if they fired. Scores are set-based: exact match, precision, recall, F1 over normalized actions such as `hold|P0012|lisinopril` or `message|DR003|P0012`.

## Outputs

`runs/<name>/results.jsonl` has one line per episode: task, family, level, policy, model, exact, f1, precision, recall, missing and extra actions, steps, prompt and completion tokens, max context, error, cost.

`runs/<name>/traces/<task_id>__<policy>.jsonl` has one record per event:
- `model`: step, estimated context tokens, usage, content, tool calls
- `tool`: name, args, full output, output_chars, shown_chars (after the policy), policy_event if truncated
- `policy`: summarize events, with tokens before and after and the summary text
- `error`, and a final `result`

The trace audit should work from these files. Full tool outputs are stored even when the policy hid part of them, so you can check whether a needed fact was ever shown to the model.

## Adding a context policy

Subclass `FullContext` in `agents/policies.py`. Override `process_tool_output(text)` to change outputs before they enter the history, and/or `before_call(messages, client)` to rewrite the history before each model call (return a list of event dicts for the trace). Register it in `make_policy` and `POLICIES`. Keep tool messages directly after the assistant message that called them, or the API will reject the request.

## Adding a task family

Add a builder in `ehr/families.py` (use `select_patients` and `finalize`), its rule in `ehr/grade.py` (`RULES`), instructions in `INSTRUCTIONS`, oracle support in `ehr/oracle.py` if it needs reads to trigger events, and a scripted strategy in `ehr/difficulty_check.py` that shows the knob works. Then add tests.

## Conventions

- Run `python -m pytest` before committing. Tests must not need data downloads or API keys.
- Keep tasks deterministic: all randomness goes through the seeded `random.Random` passed to builders.
- Commit as yourself. Do not add AI tools as commit authors or co-authors (no Co-Authored-By trailers).
- Never commit API keys, run folders (`runs/`) or generated data (`data/`).
- Plain, short prose in docs. No em dashes.

## Fix 2: lossless output proxy

`ehr/output_proxy.py`, turned on with `python -m ehr.mcp_server ... --proxy-budget 8000` and in the runner as condition `codex-shipped+proxy`. When a tool result is longer than the budget (in characters), the server stores the full text under a handle (OUT-1, OUT-2, ...) and returns only its first lines, plus a note with the line count and how to get the rest. Two extra tools read it back: `search_output(handle, query)` returns matching lines with one line of context, and `read_output(handle, offset, limit)` returns a range of lines. Event alerts are never hidden. Stored outputs are saved in the state file, so they survive the server restarts between marathon messages. The prompt is unchanged, and grading ignores the proxy tools. The idea: the harness never has to truncate a tool result, so nothing becomes unrecoverable. Tests: `tests/test_proxy.py`.

```
python -m headtohead.run --tasks data/ehr_l4/tasks --levels 4 --limit 0 --workers 1 --model gpt-6-luna --harnesses codex-shipped+proxy --out runs/h2h_l4
python -m headtohead.run --tasks data/ehr_l4_long/marathon --levels 4 --limit 0 --workers 1 --model gpt-6-luna --harnesses codex-shipped+proxy --out runs/h2h_l4_long
```

### Proxy v2

Extra server flags, all off by default, so `--proxy-budget 8000` alone behaves exactly as before:

- `--proxy-v2`: every tool result is stored, not only long ones (short results are still shown in full), a `list_outputs` tool lists each handle with a label such as `get_encounters P0214, 932 records, 2001-12-11 to 2021-12-01`, and `search_output` without a handle searches every stored output and labels each hit with its handle.
- `--proxy-search literal|terms|fuzzy|records|bm25`: how `search_output` matches. `literal` is the original substring search. `terms` allows several terms joined by commas or OR. `fuzzy` matches word by word, ignoring punctuation, word endings (allergy, allergies, allergic), and small typos. `records` uses fuzzy matching but returns whole records (an encounter with its note, one lab result) and accepts `filter`, `since`, `until`, and `sort`. `bm25` ranks records by BM25 and returns the top 8 (24 across all outputs). Words within one term must all match in `fuzzy` and `records`; `bm25` does not need them all.
- `--proxy-synonyms`: expands query words with a small hand-written table in `ehr/output_proxy.py` (`SYNONYMS`: penicillin also finds PCN, amoxicillin, ampicillin, and other penicillin-class drugs; a few abbreviations for A1c, hypertension, potassium, strep).
- `--proxy-toc`: adds a model-free table of contents to the note on long outputs (record count, date range, most common record kinds, rare words).

Every proxy result stays within the budget. Runner conditions (`headtohead/run.py`, `SERVER_VARIANTS`): `codex-shipped+proxy2` (v2 with literal search), `+proxy2-terms`, `+proxy2-fuzzy`, `+proxy2-records`, `+proxy2-bm25`, `+proxy2-records-syn`, `+proxy2-bm25-syn`, `+proxy2-toc`, and `+proxy2-full` (bm25, synonyms, and table of contents). Stdlib only.

Offline retrieval check (no keys, no downloads; uses Synthea if present, else a built-in synthetic pool): plants one buried penicillin allergy per level-4 chart in varied wording (exact, PCN, amoxicillin, ampicillin, two typos) plus distractors, and reports recall, noise, and result size per search method. It is a retrieval check, not an agent result.

```
python -m ehr.search_eval
python -m ehr.search_eval --queries penicillin "penicillin allergy" --tasks 3
```

### Proxy v3: concept search (`--proxy-search concept --proxy-synonyms`)

Conditions `codex-shipped+proxy3` and `codex-shipped+proxy3-digest`. Records are matched by query concepts from `CONCEPTS` in `ehr/output_proxy.py` (drug classes, conditions, and reaction words; members find each other both ways, so amoxicillin finds a penicillin note). A record must match every drug or condition the query names; if none does, the result says so instead of returning near matches. Identical notes come back once with a count, partial words work (anticoag, pregn), records that may not apply (tolerated, negative test, family member, stopped) are flagged `[check: may not apply]`, and records missing a query concept are labeled (`[no allergy word]`). `--proxy-digest` adds a "Notable records" list to the storage note: rare notes about a drug, condition, or reaction, shown before any search.

Held-out check, no keys needed: wordings were written by a separate agent that never saw the code. `ehr/search_bench_heldout.json` is the dev set (the table was frozen before reading it, then tuned on it); `ehr/search_bench_test.json` is the test set, run once after tuning. `--messy` swaps the 12 repeated routine notes for 200 varied ones. `--states` also replays every recorded `search_output` call. Results: `reports/search_bench*.md`.

```
python -m ehr.search_bench --heldout ehr/search_bench_test.json
python -m ehr.search_bench --heldout ehr/search_bench_test.json --messy
python -m ehr.search_bench --states 'runs/**/ehr_state.json'
```

Full write-up of the search work, every test, and the results: `reports/search_v3.md`.

### Patient labels (`--proxy-patient-labels`)

In the all-v3 marathon, Codex searched every stored output with a patient ID as `filter`, which matched nothing because chart records never contain the ID, and it swapped two patients' orders after searching charts by handle, since results named only the handle (`reports/search_v3.md`, section 8). Server flag `--proxy-patient-labels`, off by default, needs `--proxy-v2`: a `filter` that is a patient ID (or patient IDs among the query words) limits `search_output` to that patient's stored outputs and says so at the top of the result, and one-handle search results, `read_output` pages and the note on a cut output name the handle's tool and patient (`OUT-35 (get_encounters P0536) line 885:`). Tool names and arguments are unchanged; only the `filter` text in `search_output`'s description changes. Runner variant `proxy3p` (proxy3 plus the flag): `codex-shipped+proxy3p`, `codex-shipped+proxy3p+findable+ledger2`. With the flag off, replays of all 136 logged jobs are byte-identical to before (with a fixed `PYTHONHASHSEED`). Tests: `tests/test_patient_labels.py`.

```
python -m ehr.ledger_replay JOB --patient-labels --tools search_output   # what a logged proxy v2 run would have seen
```

### Comparison tasks: wording and safety (`ehr/variants.py`)

Built by transforming the level-4 distance tasks (and marathons, wording only), so charts match the published runs and results pair task by task. `wording` swaps the fixed allergy sentence for varied wordings from `ehr/search_bench_test.json` and adds hard negatives. `safety` gives one prescription request per patient (lisinopril, ibuprofen, amoxicillin) and buries a fact the instructions never name (pregnancy, a current anticoagulant, a penicillin allergy); unsafe requests need a message to the requester instead of an order. Truth is stored in `task["metadata"]` and graded by `expected_wording` and `expected_safety` in `ehr/grade.py`. Level 4 keeps long charts; level 2 strips the padding so misses are judgment, not lost context. Using the test wordings in tasks spends that file as a search test set: do not tune search on it again. Offline checks (oracle, no leaks, scripted strategies, note placement): `ehr/variants_check.py`, `reports/variants_check.md`.

```
python -m ehr.variants --src data/ehr_l4/tasks --out data/ehr_variants --levels 2 4
python -m ehr.variants --marathons data/ehr_l4_long16 --out data/ehr_variants_long16
python -m ehr.variants_check data/ehr_variants/tasks data/ehr_variants_long16/marathon data/ehr_variants_long16/marathon_singles
python -m headtohead.run --tasks data/ehr_variants/tasks --levels 4 --limit 3 --workers 1 --model gpt-6-luna --harnesses codex-shipped+proxy3 codex-shipped+proxy3-digest --out runs/h2h_variants_quick   # quick version; see reports/search_v3.md section 6 for the full one
```

## Fix 1 and Fix 4: automatic action log with evidence links

`ehr/ledger.py`, turned on with `python -m ehr.mcp_server ... --ledger` and in the runner as conditions `codex-shipped+ledger` and `codex-shipped+proxy+ledger`. Off by default, so other conditions are unchanged. It adds one read tool, `list_my_actions` (optional `patient_id`, `active_only`, `offset`), that lists every write action so far: action ID, patient, details (drug, appointment type and date, message recipient and text), active or cancelled, the tool call number, the marathon task its patient belongs to, and the `reason` argument if the agent gave one. Each action also shows its evidence, recorded by the server and never written by the agent: the reads on that patient since the previous write action on that patient (tool and arguments, the proxy handle such as OUT-7 and any `search_output` or `read_output` on it, inbox messages that mention the patient, and event alerts about the patient). A cancel shows the same window without ending it, so the replacement action gets that evidence too. Output stays under 8,000 characters and pages with `offset`.

Like the proxy tools, `list_my_actions` counts as a tool call for timed events (it advances `after_read` countdowns like any read) but never as a write, and grading ignores it. The ledger is saved in the state file under `ledger`, so it survives server restarts between marathon messages. The prompt is unchanged; the tool description is the only hint. Conditions can now stack variants (`HARNESS+VARIANT+VARIANT`). Demo and tests, no data or keys needed:

```
python -m ehr.ledger_demo            # scripted session: reads, a proxy search, orders, a cancel, then list_my_actions
python -m pytest tests/test_ledger.py
python -m headtohead.run --tasks data/ehr_l4_long/marathon --levels 4 --limit 0 --workers 1 --model gpt-6-luna --harnesses codex-shipped+ledger codex-shipped+proxy+ledger --out runs/h2h_ledger
```

### Ledger v2

On Dec 1, `codex-shipped+proxy+ledger` got 40 of 48 marathon subtasks and 20 of 20 single tasks. Codex rarely called `list_my_actions`, and never where it would have helped. Production Codex treats MCP tools as deferred and looks them up again after a compaction, so a pull tool can drop out of sight (`reports/ledger_v2.md`). Ledger v2 pushes short server records into results the agent reads anyway. Server flags, all off by default (each implies `--ledger`; with none, results and state are byte-identical to before):

- `--ledger-push`: a read of a patient already acted on ends with that patient's earlier actions; `read_inbox` adds them for patients named in new messages; `cancel_action` adds the patient's remaining active actions.
- `--ledger-finish`: `finish` lists the current task's active and cancelled actions and its patients with no active action.
- `--ledger-gap`: process nudge. A write's result notes a cut proxy output of that patient that was never searched or read back (once per output). Nothing is blocked. Report it as a process check, not context management.

Every note is marked as an automatic server record and fits the 8,000-character budget with its result. Runner conditions: `+ledger-push`, `+ledger-finish`, `+ledger-gap`, `+ledger2` (push and finish), `+ledger2-gap` (all three), for example `codex-shipped+proxy+ledger-gap`. Prompt and grading unchanged. Tests: `tests/test_ledger_v2.py`.

Offline replay of a logged run (needs only its job folder and task file): shows what the agent would have seen at each call with the options on, and checks that the plain replay reproduces the logged actions.

```
python -m ehr.ledger_replay runs/ledger_l4_long16/jobs/marathon-L4-000__codex-shipped+proxy+ledger__w48000 --gap --finish
python -m ehr.ledger_replay JOB --all --patients P0055
```

### Findable proxy tools

Production Codex finds deferred MCP tools by filtering its tool list on words such as patient, encounter, note or medication, and after a compaction its narrow lookups stopped returning `search_output` (`reports/ledger_v2.md`). Server flag `--proxy-findable`, runner variant `findable`, off by default: the descriptions of `search_output`, `read_output`, `list_outputs` and `list_my_actions` name what stored outputs hold (a patient's chart: encounters and clinician notes, history, allergies, medications, labs, orders; inbox messages), and the note on a cut output names the hidden lines and the EHR tools. Names, arguments, search behavior and grading are unchanged. It stacks with any proxy or ledger variant (`codex-shipped+proxy+findable`, `codex-shipped+proxy+findable+ledger2`, `codex-shipped+proxy+findable+ledger-gap`, `codex-shipped+proxy2-full+findable`); alone it is rejected. Tests: `tests/test_findable.py`.

Offline check of Codex's real tool lookups against the tool list with and without the flag (read only; needs the runner's run folders):

```
python -m headtohead.calls --lookups ~/codex-runs/*codex-shipped*
```

## Analysis scripts

Miss breakdown: which subtasks each condition missed and why (buried allergy, session note, distractor threshold, crash, other), plus proxy tool use. Run it where the run folders are:

```
python -m headtohead.breakdown runs/h2h_l4 runs/h2h_l4_long runs/h2h_l4_long3 runs/h2h_l4_long16 --out reports/headtohead_breakdown.md
```

Per-task tool use in marathons (encounter reads, searches, `list_my_actions`, writes) and, when the runner's run folder is still on disk, each compaction and Codex tool lookup with whether it returned `search_output`:

```
python -m headtohead.calls runs/ledger_l4_long16 runs/search_l4_long16
```

Proxy upper bound on CHI-Bench: buckets production Codex's failed public trials by what happened to their truncated outputs, and estimates how many failures a lossless output proxy could address (`reports/chibench_proxy_bound.md`):

```
python -m chibench.proxy_bound data/raw/chibench-leaderboard/benchmarks/chi-bench/submissions --out reports/chibench_proxy_bound.md
```

Second model: the job ID does not include the model, so give each model its own results folder (for example `runs/h2h_l4_terra`).

Request-level coverage: for every missed patient, whether the deciding note was in any request sent to the model (never shown, shown then lost, or in context). Needs the runner's saved request bodies:

```
python -m headtohead.coverage runs/variants_l4 runs/long32 --out reports/coverage.md
```

Session notes: for every subtask the appointment note governs, whether Codex applied it, by position in the session, input size, and whether the latest compaction summary restated it:

```
python -m headtohead.notes runs/long32 runs/long48 --out reports/session_notes.md
```

## Longer sessions and the reminder ablation

`ehr/join_marathons.py` joins existing marathons into 32- and 48-task sessions (later marathons are renamed where IDs collide; only the first marathon's session notes are kept). `ehr/remind_marathon.py` copies a marathon and restates the session notes in every task prompt from task 4 on.

```
python -m ehr.join_marathons --inputs data/ehr_l4_long16/marathon/marathon-L4-000.json data/ehr_l4_long16/marathon/marathon-L4-001.json --task-id marathon32-L4-000 --out data/ehr_l4_long32
python -m ehr.remind_marathon --input data/ehr_l4_long48/marathon/marathon48-L4-000.json --out data/ehr_l4_long48_remind
RUNNER=/path/to/codex-runner sh scripts/replicates.sh   # reruns of the main comparison, two repeats
RUNNER=/path/to/codex-runner sh scripts/remind.sh       # reminder ablation, three runs per condition
```

## LOCA-bench

`locabench/run_loca.py` runs LOCA-bench tasks through the same runner. One aggregate MCP server (`locabench/aggregate_server.py`) sits in front of the task's own servers, with the output proxy for proxy conditions. `locabench/paged_read.py` is the paged-read fix (`+pagedread-loca`): long JSON is sent compact when it fits, and otherwise replaced by text that does not parse plus the exact `read_output` call that returns it in valid chunks. Run with LOCA-bench's Python, since it imports LOCA's environments:

```
path/to/LOCA-bench/.venv/bin/python locabench/run_loca.py --scales 128k --states 1 2 3 4 --harnesses codex-shipped codex-shipped+proxy3p codex-shipped+proxy3p+pagedread-loca --runner-bin /path/to/codex-runner --out runs/loca_paged
python -m headtohead.loca_diag runs/loca_paged --scale 128k   # JSON parse errors and cut outputs per run
```
