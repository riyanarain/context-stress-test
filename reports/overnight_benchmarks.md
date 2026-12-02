# Overnight benchmarks (Dec 1-2, 2026)

Branch `overnight-bench`, off `all-v3` at c2344da (patient labels fix). Checkout: `~/context-stress-test-overnight`.
Model gpt-6-luna, 48K window, subscription lane, one worker per lane. Run with `runs/logs/overnight.sh`.

## What each benchmark is for

| Benchmark | Gap it closes | Tasks | Conditions | Runs |
|---|---|---|---|---|
| Horizon-32 | Our longest run was 16 tasks. Does accuracy fall off past that, and does a note from task 1-3 still hold at task 32? | 1 marathon, 32 subtasks, 160 patients | production, + proxy v1, + all fixes (proxy3p, findable, ledger2), lab + schema hint | 4 |
| Horizon-48 | Same, at 48 subtasks; the reroute note now matters at task 41 and the appointment note at task 46 | 1 marathon, 48 subtasks, 240 patients | same four | 4 |
| Outside baselines | Every comparison so far is our own proxy against Codex. The lab's other context managers, `codex-clm` and `codex-scroll`, were never run | 3 existing 16-task marathons, 20 level-4 single tasks, Horizon-32 | codex-clm, codex-scroll | 52 |
| Wording/safety floor | Production alone was never run on the new tasks, so we can't show they're hard because of lost context | 20 wording + 20 safety, level 4 | production | 40 |
| Wording/safety level 2 | Level 2 (the whole chart fits) separates lost context from bad judgment | 20 wording + 20 safety, level 2 | production, all fixes | 80 |
| Wording/safety, full sample | The quick run had 3 tasks per family | 20 wording + 20 safety, level 4 | all fixes | 40 |

**Outside baselines are blocked.** A one-task smoke test failed for both before the agent started.
`codex-scroll` stops with `FileNotFoundError` on `lib/agent_context_manager/baselines/scroll/VENDORED.md`,
and the release has no `baselines/` folder at all. `codex-clm` times out after 60 s handshaking with its own
`clm` MCP server. Both look like packaging problems in ours 2026.11.20 (31b5c1e6), so the queue skips them
unless `runs/logs/baselines_ok` exists. Report both to Yucheng with the schema crash.

## How the long marathons are built

There is no Synthea data on this machine, so `ehr/join_marathons.py` joins existing marathons instead of
generating new ones:

- Horizon-32 = `ehr_l4_long16` marathons 000 then 001.
- Horizon-48 = those two, then `ehr_l4_long` marathon 000.
- Patients that appear in more than one part get a new ID (P5000 up), and so do encounter, medication,
  message, event and subtask IDs in later parts. Provider IDs agree across parts.
- Only the first part's session notes are kept, and they apply for the whole session. Each note's
  `affects` list is recomputed over all subtasks.

Checks: every joined subtask has the same answer key as in its original marathon (after renaming), and the
oracle agent scores 1.0 with every timed event firing (24/24 and 36/36).

## Caveats

- One marathon per horizon, so this is direction, not a significance test. The subtasks repeat ones we've
  already run at 16, so per-position accuracy can be compared directly against the 16-task runs.
- The parts are different marathons, but the 23 renamed patients have the same chart as a patient in an
  earlier part under another ID. An agent can't reuse answers across them, since each task names its own
  patients, but the same chart text can show up twice in one session.
