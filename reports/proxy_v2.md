# Proxy v2: smarter search, an action log, and the lab harness crash

Work from Dec 1, on branches `proxy-v2-search`, `proxy-v2-ledger`, and `proxy-v2-all` (both merged). Nothing here changes `main` or the existing conditions: every new feature sits behind a server flag that is off by default, and `codex-shipped+proxy` gives byte-identical output.

## Why

The output proxy fixed the failures we could produce (a fact lost in a truncated output), but it only does one thing: keep tool outputs and let the agent search them. We listed where the lab's release should still beat it:

1. Codex's own decisions are not in any tool output, so compaction can lose them.
2. Long sessions compact many times.
3. Literal search misses reworded facts ("PCN allergy", "hives after ampicillin").
4. Decisions need to stay consistent across stages.
5. Only outputs over 8,000 characters were stored.

Each fix below keeps the proxy's design: the server records things automatically, and the agent only asks. Nothing asks Codex to keep notes.

## What we built

| Fix | What it does | Branch |
|---|---|---|
| 5. Store everything | Every tool result is stored, not only long ones. Short results are still shown in full. | `proxy-v2-search` |
| 2. Search everything | `list_outputs` lists each handle with a label (for example `get_encounters P0214, 932 records, 2001-12-11 to 2021-12-01`), and `search_output` without a handle searches every stored output. | `proxy-v2-search` |
| 3. Smarter search | Selectable methods: `literal` (original), `terms` (OR), `fuzzy` (word endings and small typos), `records` (whole records, date filter and sort), `bm25` (ranked). Optional medical synonym table and a model-free table of contents. | `proxy-v2-search` |
| 1. Action log | `list_my_actions` lists every order, hold, appointment, and message so far, active or cancelled, built from what the EHR server already records. | `proxy-v2-ledger` |
| 4. Evidence links | Each action shows the reads and proxy searches on that patient since the previous action on that patient, recorded by the server. | `proxy-v2-ledger` |

Server flags: `--proxy-v2`, `--proxy-search`, `--proxy-synonyms`, `--proxy-toc`, `--ledger`. Conditions can stack variants, for example `codex-shipped+proxy2-full+ledger`. AGENTS.md lists every flag and condition.

In the merged branch, the ledger reads the proxy's handle from `OutputProxy.last_handle`, because v2 reuses a handle when the same text comes back. All 93 tests pass (`python -m pytest`).

## Offline retrieval check

`python -m ehr.search_eval` plants one penicillin allergy per level-4 chart in six wordings (exact, "PCN allergy", "allergic to amoxicillin", "hives after ampicillin", two typos) plus five distractors, and checks whether each search method finds it. This is a retrieval check, not an agent result. 24 synthetic charts.

| Method | Query "penicillin" | Query "penicillin allergy" |
|---|---|---|
| literal (current) | 0.17 | 0.00 |
| fuzzy, records, or bm25 | 0.50 | 0.17 to 0.50 |
| fuzzy or records + synonyms | 1.00 | 0.50 |
| bm25 + synonyms | 1.00 | 1.00 |

Caveats: the synonym table and the test wordings were written together, so full recall is partly built in. Negations ("skin test negative") still count as hits. The table of contents listed the planted word in only 6 of 24 charts. On our existing tasks the note always says "penicillin", so these methods only matter for reworded facts.

On real level-4 tasks with all features on, the penicillin note ranked first for both queries on every chart that has one.

## The lab harness crash

Runs on the lab's harness (`--harness codex`) can stop with `context hook: TypeError: unhashable type: 'list'`. In all three crashes we inspected (two 16-task marathons and one single task, `codex+proxy`), Codex had just written a data-structure descriptor with a field type given as a list, `["string", "null"]`. The format expects one type name, and the harness's check seems to crash on the list instead of reporting it as a violation. This is our reading of the files the agent wrote, not of the harness source, which we do not have.

Riya's earlier lab-release runs (no proxy) crashed 4 times, and at least one was this error. The bug explains crashes only: the lab release's 7 other misses were finished runs with wrong decisions (3 buried allergy, 4 session note). To do: check `exit_detail` in each crashed run's `run.json`, and report the bug to Yucheng with the run folders.

## New agent runs (gpt-6-luna, 48K window, Dec 1)

`codex+proxy` (the lab's release with the original proxy on top):

| Tasks | Result |
|---|---|
| One 16-task marathon (`ehr_l4_long`) | 15 of 16 subtasks correct, 255 calls, about 10 minutes |
| Two 16-task marathons (`ehr_l4_long16`) | both crashed (the bug above), after 24 and 70 calls |
| 20 single tasks (`ehr_l4`) | 7 of 7 finished runs correct, 2 crashed, 11 not run (stopped after the crashes) |

When it finishes, `codex+proxy` is accurate. The bottleneck is the crash, so report accuracy when finished and crash rate separately.

Queued on production Codex, which does not use the lab's check, so the crash cannot affect them. Each runs all three task sets:

| Condition | Fixes |
|---|---|
| `codex-shipped+proxy2-full` | 2, 3, 5 (bm25, synonyms, table of contents) |
| `codex-shipped+proxy+ledger` | 1, 4 |
| `codex-shipped+proxy2-full+ledger` | 1 to 5 |

Results will be added here. The baseline to compare against is `codex-shipped+proxy`: 20 of 20 single tasks and 48 of 48 marathon subtasks.

Queued after those, on the lab's harness with a workaround for the crash: the `schemahint` prompt variant tells Codex to give each descriptor field's type as one name, never a list. It only restates the descriptor format, but it changes the lab's condition, so report it as "lab release with a schema hint", not the release as shipped.

| Condition | What it tests |
|---|---|
| `codex+schemahint` | the lab's release, if the crash is avoided |
| `codex+schemahint+proxy` | the lab's release with the proxy on top |

## Reproduce

```
git checkout proxy-v2-all
python -m pytest
python -m ehr.search_eval
python -m ehr.ledger_demo
python -m headtohead.run --tasks data/ehr_l4_long16/marathon --levels 4 --limit 0 --workers 1 --model gpt-6-luna --harnesses codex-shipped+proxy2-full codex-shipped+proxy+ledger codex-shipped+proxy2-full+ledger --out runs/v2_l4_long16
```

## Limits and next steps

- The existing tasks barely test fixes 1 to 4. Task variants that would: an allergy reworded ("PCN", "hives after amoxicillin"); a late inbox message that says "cancel the amoxicillin you ordered for P0214 in task 2" without the action ID; repeated requests that should not be done twice.
- A search with no handle does not show up as evidence in `list_my_actions`, since the server cannot tell which patient it was for.
- Embedding search and an "ask the output" tool were left out. Both would slot in as new `--proxy-search` methods.
- Small samples, one model, synthetic patients.
