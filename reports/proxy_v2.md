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

## The lab harness crash, and a workaround

Runs on the lab's harness (`--harness codex`) can stop with `context hook: TypeError: unhashable type: 'list'`. In all three crashes we inspected (two 16-task marathons and one single task, `codex+proxy`), Codex had just written a data-structure descriptor with a field type given as a list, `["string", "null"]`. The format expects one type name, and the harness's check seems to crash on the list instead of reporting it as a violation. This is our reading of the files the agent wrote, not of the harness source, which we do not have.

Riya's earlier lab-release runs (no proxy) crashed 4 times, and at least one was this error. The bug explains crashes only: the lab release's 7 other misses in those runs were finished runs with wrong decisions (3 buried allergy, 4 session note).

Workaround: the `schemahint` prompt variant adds one line telling Codex to give each descriptor field's type as one name, never a list. It only restates the descriptor format, but it changes the lab's condition, so we report it as "lab release with a schema hint", not the release as shipped. With it, every lab run so far finished (4 marathons, 0 crashes). To do: report the bug to Yucheng with the crashed run folders.

## Agent runs on Dec 1 (gpt-6-luna, 48K window)

Marathon results, subtasks correct out of 16. Set A is `ehr_l4_long` (one marathon), set B is `ehr_l4_long16` (two marathons, 000 and 001). Baseline from Riya's earlier runs: production + proxy v1 got 48 of 48 on these three marathons and 20 of 20 single tasks.

| Condition | Harness | A 000 | B 000 | B 001 | Marathons total | 20 single tasks |
|---|---|---|---|---|---|---|
| `codex+proxy` | lab | 15 | crashed | crashed | 15 of 16 finished, 2 crashes | 7 of 7 finished correct, 2 crashed, rest not run |
| `codex+schemahint` | lab | 15 | 14 | 15 | **44 of 48**, 0 crashes | **19 of 20**, 0 crashes |
| `codex+schemahint+proxy` | lab | 16 | stopped by us | | 16 of 16 (one run) | dropped |
| `codex-shipped+proxy+ledger` (fixes 1, 4) | production | 13 | 11 | 16 | **40 of 48** | **20 of 20** |
| `codex-shipped+proxy2-full` (fixes 2, 3, 5) | production | 16 | 14 | paused | 30 of 32 so far | paused |
| `codex-shipped+proxy2-full+ledger` (fixes 1 to 5) | production | | | | queued | queued |
| `codex-shipped+proxy+findable+ledger2` | production | 14 | 16 | 16 | **46 of 48** | **20 of 20** |
| `codex-shipped+proxy3` (concept search, branch `search-v3`) | production | 16 | 15 | 16 | 47 of 48 | 20 of 20 |
| `codex-shipped+proxy3p` (concept search + patient labels, branch `all-v3`) | production | 16 | 16 | 16 | **48 of 48** | **20 of 20** |
| `codex-shipped+proxy3p+findable+ledger2` (branch `all-v3`) | production | 15 | 16 | 16 | 47 of 48 | 20 of 20 |

What the misses were:

- Lab alone with the hint: all 5 misses (4 in marathons, 1 in single tasks) were the buried allergy, even though the lab's harness saves every tool result to a file. The proxy run on the same harness (set A) made no miss.
- Log only, 8 missed subtasks: 2 buried allergy (B 000, tasks 7 and 11, 4 patients), 3 session notes (two appointment notes in B 000, one skip-patient note in A 000), 2 appointment date slips, and 1 extra medication hold Codex said it had dropped. The log itself was barely used (0, 4, and 18 calls per marathon, never before an order); see the next section for what went wrong.
- Search only: both B 000 misses were the same session note (book diabetes follow-ups as annual wellness visits). The note survived all 3 compactions, so Codex had it and did not apply it.

These are small samples. By marathon, log only is 1 of 3 perfect against the baseline's 3 of 3 (p = 0.4), and 5 of its 8 misses are in one marathon. The 48 of 48 baseline came from another machine on an earlier day.

## Tool discovery after compaction

Analysis of the log-only runs (branch `ledger-v2`, `reports/ledger_v2.md`, not yet merged) found the cause of the buried-allergy misses in production runs. Production Codex runs in code mode with deferred tools: the MCP tool list is not in the prompt, and Codex finds tools by filtering the tool list with a regex. After a compaction it looks tools up again, sometimes with a narrow filter such as `/allerg|patient|encounter|medication|order|note/`. The v1 `search_output` description matches none of those words, so the search tool dropped out of view; Codex then read a chart preview that said "Use search_output with handle OUT-7" and ordered amoxicillin anyway. Across 21 production distance tasks, Codex searched exactly in the 19 where its latest lookup had returned `search_output`.

This affects every proxy condition, not only the log. The fix being built on `ledger-v2` gives the proxy tools descriptions that contain the words Codex filters on (`findable`), plus two ways to show the log without Codex asking for it (`ledger2`: earlier actions shown when a patient is read again, and a summary of the task's actions at `finish`). We then ran `codex-shipped+proxy+findable+ledger2` once on each marathon and on the 20 single tasks: 46 of 48 (14, 16, 16; the plain log got 13, 11, 16) and 20 of 20. Codex searched in every distance task, including after each compaction, and the buried-allergy misses stopped. The two remaining misses were a swapped pair of orders (the allergy was found but attached to the wrong patient) and the diabetes session note. The condition combines two changes, so it cannot separate `findable` from `ledger2`, and without a same-day proxy v1 control the safe claim is that it matches proxy v1 (48 of 48, 20 of 20) and removes the plain log's drop. Details: `reports/ledger_v2.md` on branch `ledger-v2`.

## Proxy v3 and patient labels

Branch `search-v3` adds a concept search (`proxy3`): drug classes and allergy words match both ways, a named drug must match or the result says nothing does, repeated notes collapse, and notes that may not apply are flagged; see `reports/search_v3.md`. Branch `all-v3` merges it with `findable` and `ledger2` and adds patient labels (`proxy3p`): a patient ID in `filter` limits search to that patient's stored outputs, and every result names the patient of each handle. Patient labels fixed the two misses we traced to search in the merged condition: a patient-ID filter that matched nothing (records do not contain the ID), and a swapped pair of orders after correct searches, where results named only the handle.

With patient labels, search only (`codex-shipped+proxy3p`) got 48 of 48 and 20 of 20 on the same day as the other runs, matching the proxy v1 baseline. Adding `findable+ledger2` on top got 47 of 48 and 20 of 20; its one miss, like the only remaining miss in most production conditions, was the diabetes follow-up session note. One run per task.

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
