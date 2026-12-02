# Overnight benchmarks (Dec 1-2, 2026)

Branch `overnight-bench`, off `all-v3` at c2344da (patient labels fix). Checkout: `~/context-stress-test-overnight`.
Model gpt-6-luna, 48K window, subscription lane, one worker per lane. Run with `runs/logs/overnight.sh`
(`horizon` and `variants` lanes). BEST = `codex-shipped+proxy3p+findable+ledger2`. Each lane runs its most
important steps first, and each step retries once, 10 minutes later, if any job didn't complete.

## What each benchmark is for

| Lane | Step | Gap it addresses | Tasks | Conditions | Runs |
|---|---|---|---|---|---|
| horizon | long32, long48 | Our longest run was 16 tasks. Does accuracy fall off past that, and does the task-3 note still hold at task 30 and 46? | 1 marathon each, 32 and 48 subtasks | production, BEST | 4 |
| horizon | prod_l4_long, prod_l4_long16 | Same-day control and a bigger sample on the existing 16-task marathons (BEST already ran on them today) | 3 marathons | production | 3 |
| horizon | long32_more, long48_more, long32_lab, long48_lab | Lower priority: proxy v1 and the lab release at the long horizons | 2 marathons | proxy v1, lab + schema hint | 4 |
| variants | variants_floor_l4 | Production alone was never run on the new tasks | 20 wording + 20 safety, level 4 | production | 40 |
| variants | variants_proxy1_l4 | Do the new tasks lean on our hand-written concept table? Proxy v1 has literal search and no table | same | proxy v1 | 40 |
| variants | variants_best_l4 | The quick run had 3 tasks per family | same | BEST | 40 |
| variants | variants_prod_l2, variants_best_l2 | Level-2 control | 20 wording + 20 safety, level 2 | production, BEST | 80 |

Expected time (from earlier runs): the horizon lane's first seven runs take about 3.5-5.5 h; the variants lane
takes about 3-4 h.

**Outside baselines are blocked.** A one-task smoke test failed for both before the agent started.
`codex-scroll` stops with `FileNotFoundError` on `lib/agent_context_manager/baselines/scroll/VENDORED.md`,
and the release has no `baselines/` folder at all. `codex-clm` times out after 60 s handshaking with its own
`clm` MCP server. Both look like packaging problems in ours 2026.11.20 (31b5c1e6). Report both to Yucheng
with the schema crash, and list them as a limitation if they aren't fixed.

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
