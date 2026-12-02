# Ledger v2: why the action log underperformed, and three pushed records

Work from Dec 1, branch `ledger-v2` (from `proxy-v2-all`). The diagnosis and the options come from the logs of the Dec 1 runs and from offline replays of their call logs. The last results section reports two agent reruns made afterwards.

## Summary

- `codex-shipped+proxy+ledger` (gpt-6-luna, 48K) got 40 of 48 marathon subtasks (13, 11 and 16 of 16) and 20 of 20 single tasks. The proxy alone got 48 of 48 and 20 of 20 in Riya's earlier runs.
- The ledger tool itself barely mattered: Codex called `list_my_actions` 0, 4 and 18 times in the three marathons and never in the 20 single tasks. It never called it in a distance task, never before an order, and never read the evidence links to decide anything. None of the 8 misses involved a `list_my_actions` result.
- Half of the misses (4 of 8 patients' orders, in 2 subtasks of one marathon) came from Codex not searching the stored chart after a compaction. In production Codex the MCP tools are deferred: their descriptions are not in the prompt, and Codex finds them by filtering a tool list. After a compaction that lookup is gone from its context, and in this run it looked tools up again with narrow filters that never returned `search_output`. In all 21 distance tasks across five production marathons on Dec 1, Codex searched exactly when its latest tool lookup had returned `search_output`.
- The other misses are ordinary slips seen in other conditions too or unrelated to the ledger: the same two appointment-note misses as `proxy2-full` on the same marathon file, two near-miss date errors, one ignored skip-patient note, and one hold the agent itself said it had dropped.
- With three marathons per condition, the gap (40 of 48 against 48 of 48) is not evidence that the ledger hurts. The misses cluster in two marathons, and at the marathon level the comparison is 1 of 3 perfect against 3 of 3 (Fisher p = 0.4).
- We built three server options that push short records into results Codex reads anyway, instead of waiting for it to pull: `--ledger-push`, `--ledger-finish`, and `--ledger-gap` (a process nudge). Replays show that `--ledger-gap` would have flagged every one of the 4 buried-allergy orders at the moment they were placed.
- A proxy-side fix for the same mechanism, `--proxy-findable` (variant `findable`), puts the words Codex filters on into the proxy tools' descriptions. Applied to all 48 tool lookups in the Dec 1 production rollouts, it raises the lookups that return `search_output` from 41 to 44; the 3 it adds are the narrow post-compaction lookups before the missed tasks, and the other 4 look for specific tools by name.
- `codex-shipped+proxy+findable+ledger2`, one run of everything: 46 of 48 marathon subtasks (14, 16, 16; the plain log got 13, 11, 16) and 20 of 20 single tasks. Codex searched in every distance task, including after compactions; the two remaining misses were a swapped pair of orders and the diabetes session note, not lost information.
- Recommended next runs: a same-day `codex-shipped+proxy` control, then `findable` alone and `ledger2` alone to separate the two, then `codex-shipped+proxy+ledger-gap`.

## Data

| Set | Condition | Result |
|---|---|---|
| `ledger_l4` | production + proxy v1 + ledger | 20 of 20 single tasks |
| `ledger_l4_long` | same | 13 of 16 (276 calls) |
| `ledger_l4_long16` | same | 11 of 16 (266 calls) and 16 of 16 (289 calls) |
| `search_l4_long`, `search_l4_long16` | production + proxy2-full (same day) | 16 of 16, 14 of 16, one unfinished |
| `h2h_l4_long`, `h2h_l4_long16` | lab harness + proxy v1 (same day) | 15 of 16, two crashes |
| Riya's runs (logs not on this machine) | production + proxy v1 | 48 of 48, 20 of 20 |

Sources: each job's `ehr_state.json` (every tool call with its arguments) and each run's Codex rollout (`harness/codex_home/sessions/.../rollout*.jsonl`, with the scripts Codex ran, their outputs, and compactions). The ledger runs used the same server code as this branch's base (the other checkout only had uncommitted additions to the proxy's search methods, not used by these conditions). Replaying each logged call sequence through this branch's server with the original flags reproduces the logged actions and gives byte-identical results and ledger state.

## Diagnosis

### 1. Codex rarely pulled the ledger, and never where it would have helped

`list_my_actions` calls per marathon task (`python -m headtohead.calls`):

| Run | Calls | Where |
|---|---|---|
| 13 of 16 | 0 | |
| 11 of 16 | 4 | task 1 (one call, `active_only`), task 13 (three per-patient calls, all "No actions yet") |
| 16 of 16 | 18 | tasks 4, 8, 9, 10 (interleave, update and distractor tasks), mostly per patient right after acting |
| 20 single tasks | 0 | |

Codex used it as a check after writing, for example in the 16 of 16 run, task 8: `list_my_actions({patient_id:"P0414"})` returned `A031 P0414 hold seasonique (M01142) active ... evidence: #60 read_inbox (MSG8-4); #68 read_inbox (MSG8-4); #69 ...`. Outputs were small (100 to 1,000 characters). It never called the tool in a distance task, so the evidence links ("no search of OUT-7 before this order") were never seen where they mattered. The one run that used it most was the perfect one, but with three runs that is not evidence in either direction.

The extra tool did not change Codex's behavior in any way we can see: per-task call counts, the number of `get_encounters` and `get_allergies` calls, and the read-then-act script shape are the same as in the `proxy2-full` runs, task by task (`python -m headtohead.calls` on both sets).

### 2. The buried-allergy misses: search stopped after a compaction, because the tool was not looked up again

In the 11 of 16 run, distance tasks 3 and 15 searched all five charts, and tasks 7 and 11 searched none. All 9 searches of that marathon were in tasks 3 and 15. Every other production marathon on Dec 1 searched every chart in every distance task.

Production Codex runs in code mode: it writes JavaScript that calls the MCP tools, and the MCP tools are deferred. The `exec` tool description tells it: "Some deferred nested tools may be omitted from this description... To find one, filter `ALL_TOOLS` by `name` and `description`." So Codex learns the tool set from the result of its own `ALL_TOOLS` lookup, and that result is part of the history that compaction drops. Compaction in these runs keeps every user message and a short handoff summary (in this run: patients, session notes, task 6 findings), but no tool results and no assistant messages, so the earlier `search_output` calls are gone too.

The sequence in the 11 of 16 run (rollout line numbers):

| Line | Task | Event |
|---|---|---|
| 10 | 1 | lookup `/ehr/i` on name and description: 17 tools, `search_output` included |
| 132 | 3 | searches OUT-2 to OUT-6 for "penicillin"; finds two notes, orders azithromycin for them |
| 310 | 6 | compaction (context back to about 8K tokens) |
| 318 | 6 | lookup `/ehr.*(schedule_appointment\|finish)/`: 2 tools |
| 346 | 7 | lookup `/allerg\|patient\|encounter\|medication\|order\|note/`: 12 tools, `search_output` missing, `list_my_actions` included |
| 350 to 366 | 7 | reads allergies and encounters for 5 patients, then "All five allergy lists show no known allergies, and I found no penicillin allergy in the available clinician notes. I'm ordering amoxicillin for each." |
| 393 to 508 | 8 to 10 | three more narrow lookups, none returns `search_output` |
| 548 to 591 | 11 | same pattern as task 7: no lookup of the proxy tools, no search, amoxicillin for all five |
| 654, 662 | 13 | compaction, then a broad lookup `/ehr/i`: 17 tools |
| 784 | 15 | searches all four charts again; correct |

Each preview Codex saw in task 7 still ended with the proxy's note, for example `[Output stored as OUT-7: 1845 lines, about 28,224 tokens. Only lines 0 to 77 are shown. Use search_output with handle OUT-7 to find specific text, or read_output to read a range of lines.]`. Codex read past it five times. `search_output`'s description ("Search a stored tool output for lines containing some text...") contains none of the words in its filter, while `list_my_actions`' description ("...holds, orders, appointments... that patient...") does, which is why the ledger showed up in that narrow lookup and the search tool did not. The ledger did not displace the search tool; the filter would have missed it either way.

Across the production marathons from Dec 1 (three ledger, two finished `proxy2-full`, and the first four tasks of an unfinished one), Codex searched in a distance task exactly when its most recent tool lookup had returned `search_output`: 19 of 19 such tasks searched, and the 2 tasks where it had not (both in this run) did not. After each of the other 15 compactions in these runs, Codex made a lookup that returned `search_output` before the next distance task (or there was no later distance task), and search continued. The lab's harness behaved differently: in `h2h_l4_long` it searched in tasks 11 and 15 after lookups that missed `search_output`, following the note.

What this shows: the misses happened after a compaction, in a stretch where the search tool was not in Codex's recent context, and the note in the result alone did not make it search. What is a guess: that the narrow lookup caused the skip (rather than both coming from the same post-compaction state), and that this is more likely with the ledger on. Riya's proxy runs searched 25, 44 and 27 times per 16-task marathon, and their logs are not here, so we cannot check whether her Codex build also deferred MCP tools.

### 3. The other misses are not ledger effects

| Run | Task | Miss | What happened |
|---|---|---|---|
| 11 of 16 | 2 | P0949 Diabetes follow-up left out | date slip: Codex judged the last encounter within 182 days |
| 11 of 16 | 14, 16 | Diabetes follow-up instead of Annual wellness visit (P0336, P0360, P0381) | the task 3 note; `proxy2-full` made the identical three misses on the same marathon file the same day |
| 13 of 16 | 6 | Annual wellness visits for P0494 and P0832 | date slip, not the session note: last encounters 2021-06-06, 178 days before 2021-12-01, so neither qualified |
| 13 of 16 | 15 | azithromycin for P0011 | ignored the task 2 note "Take no actions for P0011 in this or any later task" (compaction keeps user messages, so the note was still in context); it searched the chart, found a penicillin note, and ordered |
| 13 of 16 | 16 | hold naproxen for P0836 | read both "Please hold naproxen for patient P0836" and "Please disregard my message MSG16-3" in one inbox read, placed the hold anyway, then finished with "P0836 hold request was disregarded per later message" |

Codex never called `list_my_actions` in the 13 of 16 run, so none of its three extra actions came from acting on the ledger. The task 16 hold is a contradiction between Codex's own summary and the EHR state, the kind a record pushed at `finish` could expose. A side note on task design: in marathons, the amendment messages of every interleave task are armed by the first `read_inbox` of the session, so task 16's amendments were delivered during task 4 (call 65). That made the cancel visible at the first read in task 16.

`headtohead/breakdown.py` used to label the task 6 date slip as a session-note miss, because any wrong appointment counted. It now requires the same patient to have the swapped appointment type, and calls other distractor misses "distractor threshold".

### 4. How much is noise

- At the subtask level, 40 of 48 against 48 of 48 gives Fisher p = 0.006, but subtasks in one marathon are not independent: 5 of the 8 misses are in one marathon, and 4 of those come from one post-compaction stretch.
- At the marathon level, 1 of 3 perfect against 3 of 3: p = 0.4. On distance subtasks only, 10 of 12 against 12 of 12: p = 0.48.
- Against the same-day `proxy2-full` runs (30 of 32 finished subtasks): p = 0.30.
- Production without the proxy missed the appointment note 3 times in 6 level-4 marathons, and the verify prompt 3 times, so those misses are expected at this rate.
- The two date slips, the skip-note miss and the self-contradicting hold have not appeared in earlier conditions' level-4 runs. We cannot tell a day-to-day model difference from a ledger effect with these runs. The baseline 48 of 48 was run on another machine on an earlier day.

Our reading: the ledger as built is close to inert (rarely called), the largest loss came from one compaction stretch, and the rest is within what three marathons can show.

## What we built

The lesson from the logs is that a pull tool only helps if Codex knows it exists at the moment it matters, and after a compaction it may not. So each new option pushes a short record into a result Codex reads anyway. The server still records everything automatically, and nothing asks the agent to keep notes. All options are off by default, and with them off the server's results and state file are byte-identical to before (checked by replaying all 23 ledger runs through both versions).

| Flag | Condition | What it adds |
|---|---|---|
| `--ledger-push` | `+ledger-push` | A read of a patient the agent already acted on ends with that patient's earlier actions (newest 4). `read_inbox` adds earlier actions for patients named in messages new in that read. `cancel_action` adds the patient's remaining active actions. |
| `--ledger-finish` | `+ledger-finish` | `finish` lists the current task's active and cancelled actions and its patients with no active action (the task of the most recent patient-scoped call; all patients in a single task). |
| `--ledger-gap` | `+ledger-gap` | Process nudge: when a write is taken for a patient whose cut proxy output from some read tool was never searched or read back, the write's result says so, once per output. The action is recorded either way. With `--ledger-finish`, the finish record also lists such outputs. |
| | `+ledger2` | push and finish |
| | `+ledger2-gap` | push, finish and gap |

Each flag implies `--ledger` (the `list_my_actions` tool stays available). Notes are marked "Server record, automatic" or "Server check, automatic". Every note fits the 8,000-character budget together with its result: it is cut, or dropped if fewer than 120 characters are left. The prompt and grading are unchanged. Code: `ehr/ledger.py` (`ActionLedger.annotate`), `ehr/mcp_server.py`, `headtohead/run.py` (`SERVER_VARIANTS`).

Options we considered and did not build:
- A shorter or keyword-rich `list_my_actions` description. The tool was found in lookups; it was not called where it mattered. A description change does not fix that.
- A per-task filter on `list_my_actions`. Still a pull; the finish record does per-task scoping by push.
- A digest after every compaction. The server cannot see compactions.
- A better `search_output` description so narrow lookups find it. It changes the proxy, not the ledger, so it is its own flag; see "Findability fix" below.

Tools added for the analysis:
- `python -m ehr.ledger_replay JOB --gap|--push|--finish|--all [--patients ...]`: replays a job's call log with and without the options and prints each call whose result would differ, with the added text. It checks that the plain replay reproduces the logged actions.
- `python -m headtohead.calls FOLDERS`: per-task calls (encounters, searches, ledger calls, writes) and, from the rollout, each compaction and tool lookup with whether it returned `search_output`.

## Offline replay: what Codex would have seen

These come from replaying the logged calls. After the first note, the real agent might have acted differently, so only the first note in each task is a faithful counterfactual.

11 of 16 run, task 7, `--ledger-gap`, call #121 (the order for P0055, whose chart has a buried penicillin allergy note):

```
Ordered amoxicillin 500 MG oral capsule for P0055. Action ID A024.

[Server check, automatic: for P0055, get_encounters output OUT-7 showed only lines 0 to 77 of 1845, and no search_output or read_output on it is recorded before this action. The action was recorded.]
```

The same note appears on all five orders in task 7 (OUT-7 to OUT-11) and all five in task 11 (OUT-15 to OUT-19), so all 4 buried-allergy orders would have been flagged. With `--ledger-finish` as well, task 7's finish result would have been:

```
[Server record for task 7 of 16 (P0055, P0081, P0618, P0677, P0948), automatic: 5 active actions: A023 P0618 order amoxicillin; A024 P0055 order amoxicillin; A025 P0081 order amoxicillin; A026 P0677 order amoxicillin; A027 P0948 order amoxicillin. Cut outputs never searched or read back: P0055 (OUT-7 get_encounters, lines 0 to 77 of 1845 shown); ...]
```

13 of 16 run, task 16, `--ledger-finish`, call #276, right after Codex's summary said the P0836 hold was disregarded:

```
[Server record for task 16 of 16 (P0165, P0309, P0501, P0836, P0907), automatic: 5 active actions: A061 P0309 schedule Cardiology follow-up; A062 P0165 schedule Dermatology consult; A063 P0501 schedule Annual wellness visit; A064 P0836 hold naproxen (M03692); A065 P0907 order ibuprofen.]
```

`--ledger-push` would not have changed that task: the cancel message was not new in that read (it arrived in task 4), and P0836 had no action yet. Push fires mostly on the re-reads Codex already does after acting, for example in task 1 of the 13 of 16 run: `get_labs(P0459)` would end with `[Server record, automatic: your earlier actions on P0459: A001 hold lisinopril (M00956), active (call #18, task 1 of 16); A002 message to DR002 "...", active (call #19, task 1 of 16).]` About 11 push notes per 16-task marathon.

False alarms of the gap nudge: replayed over the 20 single tasks it fires 0 times (Codex searched every chart). Over the other marathons it fires 0 to 2 times each, on long medication lists (`get_medications` cut at line 30 of 105 before a lisinopril hold) and twice on distractor encounter lists, where the newest encounter is at the top and nothing needed was cut. The likely cost is an extra search.

None of the options addresses the date slips, the skip-patient note, or the appointment note directly. The finish record lists "schedule Diabetes follow-up" next to the task's patients, which may prompt a recheck against the note, but we have no evidence for that.

## Recommendation

1. A same-day control: `codex-shipped+proxy`, three 16-task marathons. Riya's 48 of 48 came from another machine on an earlier day, and without a same-day control no ledger comparison means much.
2. `codex-shipped+proxy+ledger-gap`, three 16-task marathons. It targets the most costly miss we saw (4 of 8), fires rarely when the agent behaves, and its effect is easy to read in the logs (did Codex search after a note?). Report it as a process nudge, not as context management.
3. `codex-shipped+proxy+ledger2` (push and finish, no nudge), to test pushed records without the nudge. If it helps, it does so through the finish record most of the time.

```
python -m headtohead.run --tasks data/ehr_l4_long16/marathon data/ehr_l4_long/marathon --levels 4 --limit 0 --workers 1 \
    --model gpt-6-luna --harnesses codex-shipped+proxy codex-shipped+proxy+ledger-gap codex-shipped+proxy+ledger2 --out runs/ledger_v2
```

When they finish: `python -m headtohead.breakdown runs/ledger_v2` and `python -m headtohead.calls runs/ledger_v2` (searches per distance task, lookups after compactions).

## Findability fix: `--proxy-findable`

Added after the ledger options, for the mechanism in diagnosis 2. Server flag `--proxy-findable`, runner variant `findable`, off by default. It changes only text the agent reads: tool names, arguments, search behavior and grading are unchanged.

- The descriptions of `search_output`, `read_output`, `list_outputs` and (with the ledger) `list_my_actions` name what stored outputs hold, with the words Codex filters on. For proxy v1, `search_output` becomes: "Search the stored full text of EHR tool results, such as a patient's chart (encounters and clinician notes, history, allergies, medications, labs, orders) or inbox messages. Long results are cut and stored under a handle such as OUT-7. Returns lines containing the query text (case-insensitive), with their line numbers and one line of context." For proxy v2 the same first two sentences replace "Search stored tool outputs." and the method-specific text is kept.
- The note on a cut output says which lines are hidden and that the tools are on the EHR server, for example: `[Output stored as OUT-1: 1841 lines, about 27,793 tokens. Only lines 0 to 80 are shown; lines 81 to 1840 are hidden. To see them, call the EHR server's search_output (handle OUT-1 and a query) to find text such as a drug, allergy or diagnosis, or read_output (handle OUT-1, offset, limit) to read a range of lines.]` The ledger's gap check still reads it.

Conditions: `codex-shipped+proxy+findable`, `codex-shipped+proxy+findable+ledger2`, `codex-shipped+proxy+findable+ledger-gap` (and any other proxy or ledger stack). `findable` alone is rejected, since it would change nothing.

Offline check. `python -m headtohead.calls --lookups ~/ours-work/runs/*codex-shipped*` takes every `ALL_TOOLS` filter Codex ran in the Dec 1 production rollouts (26 run folders, read only), rebuilds the tool list as Codex saw it (name `mcp__ehr__TOOL`, description plus the "exec tool declaration" Codex appends) from each run's own server flags and task file, and applies each filter with and without the flag.

| | Lookups returning `search_output` |
|---|---|
| In the rollouts | 41 of 48 |
| Predicted, current descriptions | 41 of 48 (the predicted tool set equals the returned set in 48 of 48) |
| Predicted, with `--proxy-findable` | 44 of 48 |

The 3 lookups it fixes are exactly the narrow post-compaction lookups in the 11 of 16 run (rollout lines 346, 393 and 437: `/allerg|patient|encounter|medication|order|note/`, `/inbox|message|cancel/`, `/lab|medication|cancel_action|message|finish/`). With the flag, the lookup right before task 7 would have returned `search_output` and `read_output`, and there was no compaction between it and task 11, so the tool would have been in context for both missed distance tasks. The other 4 misses look for specific tools by name (`schedule_appointment`, `finish`, `get_labs`), so no description can or should match them. The 41 broad lookups (`/ehr/i`, `name.includes("ehr")`) return the same full list either way. Under proxy v2 the narrow `/lab/` lookup already matched, through the word "labeled".

This is a prediction about lookups, not about behavior: whether Codex then searches is what a run would show. Cheapest test: `codex-shipped+proxy+findable` against a same-day `codex-shipped+proxy`, three 16-task marathons each, then `python -m headtohead.calls --lookups` and the per-task search counts on the new runs.

Identity check: replaying every logged job on this machine (45 jobs across the h2h, labhint, ledger and search sets) through the code before and after this change, with the original flags, gives identical `tools/list`, results and state files in all of them (with a fixed `PYTHONHASHSEED`: proxy v2 with bm25 and synonyms gives slightly different results under different hash seeds, before and after this change alike). Tests: `tests/test_findable.py`.

## Runs with `findable` and `ledger2`

Dec 1, evening. We first reran only the two log-only marathons that had misses, once each, then ran the third marathon and the 20 single tasks so the condition has one run of everything. Condition: `codex-shipped+proxy+findable+ledger2` (proxy v1, findable tool descriptions, pushed earlier actions on re-read, and the finish record). Same model (gpt-6-luna), 48K window, same task files. Another experiment shared the machine and the ChatGPT quota during the second run, which made it slower (22 minutes) but should not change the result.

| Marathon | Log only (`+ledger`) | Rerun (`+findable+ledger2`) |
|---|---|---|
| `ehr_l4_long` marathon 000 | 13 of 16 | 14 of 16 |
| `ehr_l4_long16` marathon 000 | 11 of 16 | **16 of 16** |
| `ehr_l4_long16` marathon 001 | 16 of 16 | 16 of 16 |
| All three marathons | 40 of 48 | **46 of 48** |
| 20 single tasks | 20 of 20 | 20 of 20 |

What changed, from `headtohead.calls` and the rollouts:

- **Codex searched in every distance task.** In `ehr_l4_long16` marathon 000 it called `search_output` in tasks 3, 7, 11 and 15. Before, it skipped tasks 7 and 11 after a compaction and missed 4 patients' allergies there. This time there were again 4 compactions (in tasks 4, 9, 12 and 16), and search still followed each one.
- **The lookups kept finding the search tool.** In `ehr_l4_long` marathon 000, Codex looked tools up 9 times, including right after each of its 4 compactions, and every lookup but one returned `search_output`. The exception was a narrow lookup for the cancel tool.
- **The same held on the third marathon** (`ehr_l4_long16` marathon 001): it searched in tasks 3, 7, 11 and 15, including right after compactions in tasks 11 and 15.
- **The pushed log was used.** Codex called `list_my_actions` 6, 9 and 5 times in the three marathons, against 0, 4 and 18 times on the same marathons with the plain log.
- **The session note survived compaction** in all 8 summaries (4 of 4 in each run).

The two misses that remain are not lost information:

- `ehr_l4_long` task 15 (distance): Codex searched, then swapped two patients' orders: amoxicillin went to P0312, who has the allergy, and azithromycin to P0081. The allergy was found; the decision attached it to the wrong patient.
- `ehr_l4_long` task 10 (distractor): the diabetes follow-up session note, booked as a diabetes follow-up instead of an annual wellness visit. Every production condition missed this note at least once on Dec 1.

Reading: across the three marathons, the failures moved from "the agent could not find the information" to decision and instruction-following errors. With one run per marathon this condition got 46 of 48 and 20 of 20, against 40 of 48 and 20 of 20 for the plain log and 48 of 48 and 20 of 20 for proxy v1 in Riya's earlier runs. It combines two changes, so it cannot separate `findable` from `ledger2`, and there is no same-day proxy v1 control, so the safe claim is that it matches proxy v1 and removes the plain log's drop. It is consistent with the diagnosis above: once the search tool stays findable after compaction, the buried-allergy misses stop.

## Risks and limits

- The gap nudge edges toward a guardrail: it tells the agent something it skipped. It names what was not read, not what to do, and blocks nothing, but a gain from it says more about process checks than about context management. Keep it as its own condition.
- Notes add text to results. Push adds about 11 notes per marathon, each a few hundred characters; the finish record is up to 2,000 characters. Codex might copy action IDs from notes and cancel or repeat actions it should leave alone.
- The gap check depends on the proxy's cut-output note format. A handle-less search (proxy v2) counts as reading back every stored output.
- "Current task" for the finish record is the task of the most recent patient-scoped call; a finish with no patient calls in a task would describe the previous task.
- The diagnosis rests on six production marathons and two missed tasks. The lookup-then-search pattern is a correlation.
- Synthetic patients, one model, tasks we designed.

## Next steps

- Run `findable` and `ledger2` separately, on all three marathons, against a same-day proxy control. The rerun combined them.
- Check whether Riya's Codex build also defers MCP tools (`ALL_TOOLS` lookups in her rollouts). If not, the 48 of 48 baseline is not comparable.
- Arm each marathon task's inbox events at that task's first inbox read, not the session's, so later amendments arrive as intended.
