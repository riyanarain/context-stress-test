# Overnight benchmarks (Dec 1-2, 2026)

Branch `overnight-bench`, off `all-v3` at c2344da (patient labels fix). Checkout: `~/context-stress-test-overnight`.
Model gpt-6-luna, 48K window, subscription lane, one worker per lane. The queue that ran is
`runs/logs/overnight2.sh` (`horizon`, `variants` and `loca` lanes); `overnight.sh` was the first version, stopped
at 22:05 after its production Horizon-32 run and 10 variant tasks (reused by the v2 steps). Each step retries
once, 10 minutes later, if any job didn't complete.

Conditions, most important first:

| Short name | Condition | What it is |
|---|---|---|
| production | `codex-shipped` | Codex as shipped |
| proxy | `codex-shipped+proxy` | proxy v1: long outputs stored, literal search |
| proxy + search | `codex-shipped+proxy3p` | proxy v2 with concept search and patient labels (47/48 on the 16-task marathons today) |
| all changes | `codex-shipped+proxy3p+findable+ledger2` | proxy + search, findable tool text, action log (46/48) |
| lab | `codex` | the lab release (ADAPT), no hint; may crash on list-valued schema types |
| lab + hint | `codex+schemahint` | lab release with the schema hint; last, only if there's time |

## What each benchmark is for

| Lane | Step | Gap it addresses | Tasks | Conditions |
|---|---|---|---|---|
| horizon | long32, long48 | Our longest run was 16 tasks. Does accuracy fall off past that, and does the task-3 note still hold at task 30 and 46? | 1 marathon each, 32 and 48 subtasks | production, proxy + search, all changes, proxy, lab |
| horizon | prod_l4_long, prod_l4_long16 | Same-day production control on the existing 16-task marathons (the proxy conditions already ran on them today) | 3 marathons | production |
| horizon | long32_rep2, long32_rep3 | Repeats, as the lab paper does (3 seeds) | Horizon-32 | production, proxy + search, all changes |
| horizon | long32_labhint, long48_labhint | Lab release with the hint, if time | 2 marathons | lab + hint |
| variants | variants_floor_l4 | Production alone was never run on the new tasks | 20 wording + 20 safety, level 4 | production |
| variants | variants_l4 | Full sample (the quick run had 3 per family); proxy v1 tests whether the tasks lean on our concept table | same | proxy, proxy + search, all changes, lab |
| variants | variants_l2 | Level-2 control | 20 wording + 20 safety, level 2 | production, proxy + search |
| variants | variants_labhint_l4 | If time | level 4 | lab + hint |
| loca | 128k, then 8k | Our fix on the lab's own benchmark (ADAPT paper Table 2); starts when the variants lane is done | 15 LOCA task types, seed 0 | production, proxy, proxy + search (proxy2), lab; then lab + hint |

On LOCA, "proxy + search" is `proxy2` (every output stored, plain-text search across outputs): concept search
only recognizes medical concepts and returned nothing for ordinary text, and findable and the action log are
EHR-server features, so "all changes" has no LOCA version. See `locabench/run_loca.py`.

**Outside baselines are blocked.** A one-task smoke test failed for both before the agent started.
`codex-scroll` stops with `FileNotFoundError` on `lib/agent_context_manager/baselines/scroll/VENDORED.md`,
and the release has no `baselines/` folder at all. `codex-clm` times out after 60 s handshaking with its own
`clm` MCP server. Both look like packaging problems in ours 2026.11.20 (31b5c1e6). Report both to Yucheng
with the schema crash, and list them as a limitation if they aren't fixed.

## How this lines up with the lab's ADAPT paper

The lab's paper (Jiang et al., "Dynamic Context Management via On-the-Fly Data Structure Design in Agent
Harnesses") is what the `codex` harness in `ours` runs: ADAPT on top of Codex. Its setup and ours:

| | ADAPT paper | Us |
|---|---|---|
| Model, effort, budget | gpt-6-luna, medium, 48K working context, 10K-token tool output cap | gpt-6-luna, medium (checked in run.json), 48K |
| Codex | CLI 0.159.0 | 0.159.0 |
| Axes | data volume (LOCA-Bench, 8K-512K env tokens) and horizon (WideSearch, WANDR, SLIDERS) | data volume (levels 2 and 4) and horizon (16, 32, 48 subtasks) |
| Repeats | 3 seeds per LOCA-Bench setting | 1 run per marathon; Horizon-32 now gets 3 |
| Baselines | Codex, Codex w/o code-only mode, + CLM, + Scroll | production, lab (ADAPT); CLM and Scroll don't start in this release |
| Metrics | accuracy/F1, input tokens, gold-answer coverage (in final answer / available but omitted / never available), repetitive work, early stop | exact match and F1 per subtask; tokens are recorded but not yet reported |

What to take from it:

- **Our proxy is close to their "w/o data structure design" ablation:** it keeps every tool result and lets the
  agent retrieve it, without designing data structures. On LOCA-Bench that ablation is within a few points of
  full ADAPT at most scales. That's the right frame for "a tool-layer proxy vs. the lab's harness."
- **Their coverage split is our main question.** "Available but omitted" vs. "never available" is lost context
  vs. bad judgment. We can compute it from each run's `call_log` (was the buried allergy or note ever returned to
  the agent before the miss?) without new runs. Repetitive work and early stops also come from the logs, and
  tokens from `usage`. Build this report from tonight's runs.
- **The schema crash likely comes from ADAPT's type widening.** Appendix A.2 widens a field's type to unions like
  `int | str | None`, which as JSON Schema is a list-valued `"type"`, the pattern behind every crash.
- `codex-shipped-direct` runs (one smoke task completed), but nothing confirms it is the paper's "w/o
  code-only mode" baseline, so it isn't queued.

## How the long marathons are built

There is no Synthea data on this machine, so `ehr/join_marathons.py` joins existing marathons instead of
generating new ones:

- Horizon-32 = `ehr_l4_long16` marathons 000 then 001.
- Horizon-48 = those two, then `ehr_l4_long` marathon 000.
- Patients that appear in more than one part get a new ID (P5000 up), and so do encounter, medication,
  message, event and subtask IDs in later parts. Provider IDs agree across parts.
- Only the first part's session notes are kept, and they apply for the whole session. Each note's
  `affects` list is recomputed over all subtasks, in the state after timed events fire (which is what grading
  scores).

| Note (given in) | Horizon-32 affects | Horizon-48 affects |
|---|---|---|
| reroute DR001 to DR006 (task 1) | 9, 13, 21 | 9, 13, 21 |
| skip patient P0947 (task 2) | 15 | 15 |
| book diabetes follow-ups as annual wellness visits (task 3) | 6-30 (11 tasks) | 6-46 (17 tasks) |

Checks: every joined subtask has the same base answer key as in its original marathon (after renaming), and
the oracle agent scores 1.0 with every timed event firing (24/24 and 36/36). An independent review walked
every renamed field and found no accidental or missed renames.

## Caveats

- **One marathon per horizon.** At about 87% per subtask, production would miss about 4 ± 2 of 32 tasks by
  chance, so only a large drop is detectable. BEST was 48/48 at 16 tasks and may be at ceiling.
- **Only one note really tests long range.** The appointment note reaches task 46. The reroute note's last
  effect is task 21, and the skip note only affects task 15.
- **Per-position comparison with the 16-task runs only holds for subtasks no note touches.** In parts 2 and
  3, the kept notes change some answer keys (part 1's appointment note now applies to part 2's distractor
  tasks, and part 2's own notes are gone).
- **Repeated charts.** The 23 renamed patients have the same chart as a patient in an earlier part under another
  ID. Each task names its own patients, so answers can't carry over, but the same chart text can appear twice.
- **Late inbox messages arrive early** (an issue that was already in the 16-task marathons). Every
  `after_writes` event counts from the session's first `read_inbox`, so all of them fire during task 4.
  Joining spreads this to 8 (32 tasks) and 12 (48 tasks) messages. Late delivery isn't really tested past
  task 4.
- **Level 2 may not fit the whole chart.** wording-L2-000 is about 55K tokens across 8 patients, more than the
  48K window. Check one level-2 trace for untruncated single reads before calling it a clean control.
- **Not addressed tonight:** outside baselines (blocked), decoy fairness (rescore safety with and without
  P0736, no runs needed), why notes fail (trace analysis of the long-horizon misses), cost (check that
  results rows carry token usage), and the second model (Riya's gpt-5.6-terra results are on GitHub `main`).

## Results (written Dec 2, 7am)

Every EHR step finished and every job completed. Four level-4 variant jobs failed on the first try (01:36) and passed on
the step's retry. The watchdog never restarted a lane or saw a rate limit. LOCA did not run overnight; see the end.

### Wording and safety tasks (20 + 20 tasks, one run each)

"Fully right" is exact match on every patient in the task. F1 is per patient, averaged over tasks.

| Condition | Level 4 fully right | Wording | Safety | L4 F1 | Level 2 fully right | L2 F1 | Input tokens / task (L4) |
|---|---|---|---|---|---|---|---|
| production | 6/40 | 5/20 | 1/20 | 0.82 | 22/40 (14 + 8) | 0.92 | 195K |
| proxy | 3/40 | 2/20 | 1/20 | 0.77 | | | 176K |
| proxy + search | **24/40** | 18/20 | 6/20 | 0.93 | 21/40 (17 + 4) | 0.91 | 170K |
| all changes | **26/40** | 18/20 | 8/20 | 0.93 | | | 181K |
| lab | 5/40 | 4/20 | 1/20 | 0.78 | | | 341K |
| lab + hint | 7/40 | 6/20 | 1/20 | 0.80 | | | 314K |

- At level 4, concept search is the difference: proxy + search and all changes get 4x production's fully-right tasks,
  with fewer tokens. Wording goes from 5/20 to 18/20.
- Proxy v1 (storage, literal search) is no better than production. The gain comes from concept search, not from
  storing outputs. This is the check we planned: the variant tasks do lean on our concept table, so a reviewer can
  say we built tasks our search is good at. The wording tasks are where this matters most.
- At level 2 production and proxy + search are even (22 vs 21), so the gain shows up only when the data is large.
  But on level-2 safety, proxy + search is worse (4/20 vs 8/20). Worth a trace look before claiming "no cost."
- The lab release does no better than production and uses about twice the tokens. The schema hint doesn't change it.

### Long marathons (subtasks exact)

| Condition | Horizon-32 run 1 | run 2 | run 3 | Horizon-32 total | Horizon-48 (1 run) |
|---|---|---|---|---|---|
| production | 28 | 31 | 32 | 91/96 | 44/48 |
| proxy + search | 32 | 30 | 30 | 92/96 | 44/48 |
| all changes | 31 | 29 | 32 | 92/96 | 46/48 |
| proxy | 32 | | | 32/32 | 41/48 |
| lab | 32 | | | 32/32 | 40/48 |
| lab + hint | 28 | | | 28/32 | 40/48 |

Same-day production on the 16-task marathons: 45/48 (14, 15, 16), against 47/48 for proxy + search yesterday.

Wall clock per Horizon-32 run: 13-16 min for production and the proxy conditions, 47 min for lab, 29 for lab + hint.
Input tokens per Horizon-32 run: 4.2-4.9M for production and proxy conditions, 7.0-7.7M for lab.

- **Session length alone doesn't break production.** At 32 tasks the three main conditions tie over three runs. At 48
  the spread (40-46) is one run each and within noise.
- **The misses are mostly the long-range note.** The task-3 note (book diabetes follow-ups as annual wellness visits)
  governs 11 of 32 and 17 of 48 subtasks; with the reroute and skip notes, 15 of 32 and 21 of 48 subtasks depend on a
  note. Yet 15 of the 17 Horizon-32 misses, across all conditions, are on note tasks, mostly late ones (28 and 30
  miss in 7 of 12 runs). On Horizon-48, every one of proxy v1's 7 misses is an appointment-note task from 28 to 46.
  This is the failure to trace next: is the note gone from context, or seen and not applied?

### LOCA-bench: not done

58 of the 66 runs attempted overnight crashed before the agent started. uvx installed LOCA's terminal server
(cli-mcp-server) with MCP SDK 2, it crashed on import, and the aggregate server never answered Codex's 30 s handshake.
Fixed in 4c5d84a (pin `mcp<2` for uvx servers, 600 s startup timeout, skip a child server that fails to start) and the
lane restarted at 06:44. As of 07:00, 3 of 15 task types are done at 128K for each of the four conditions:

| Task (128K) | production | proxy | proxy + search | lab |
|---|---|---|---|---|
| CanvasArrangeExam | 0 | 0 | 0 | 0 |
| CanvasListTest | 0 | 0 | 0 | 0 |
| CourseAssistant | 1 | 0 | 1 | 1 |

The Canvas zeros are coverage failures: each condition found only part of the rows (CanvasArrangeExam: 74 courses in
the answer; production's run failed on a date format, proxy listed 21, proxy + search 15, lab 0). Expected finish for
the rest of 128K, then 8K, then lab + hint: 3-6pm Dec 2, with the laptop awake.

**Update, 10:50am.** The 8K and 128K LOCA passes finished, but 82 runs in 10 of the 15 task types ran without a
required MCP server (google_cloud, google_sheet, woocommerce, snowflake or calendar). LOCA starts these with
`uv --directory mcp_convert run`, which built an environment with MCP SDK 2, and they crashed on startup. The
morning's "skip a broken server" change kept the task going without them, so the agent quit early and scored 0.
Those runs are marked `server_error` and are rerunning. The runner now starts these servers with LOCA's own Python
and counts any run with a missing server as an error, never "completed." Valid so far: CanvasArrangeExam,
CanvasListTest, CourseAssistant, ApplyPhDEmail and ExcelMarketResearch at both scales.
