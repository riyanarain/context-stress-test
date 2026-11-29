# Where production Codex breaks on CHI-Bench, and what to fix

Source: 250 public CHI-Bench leaderboard trials of production Codex (gpt-5.5 on prior authorization, and gpt-5.6 sol, terra, and luna on all three domains; one trial per task each). The numbers come from `python -m chibench.codex_failures` (full tables in [codex_failures_data.md](codex_failures_data.md)). The example cases come from reading failed traces next to passing traces of the same task.

Production Codex passed 22% of these trials: 66 of 100 failed in provider prior authorization, 59 of 75 in payer review, and 69 of 75 in care management. Most failures are partial. A trial passes only if every check passes.

## Failure categories

Share of failed trials with at least one failed check in each category:

| Category | Provider PA | Payer review | Care management | Likely context-related |
|---|---|---|---|---|
| 1. Wrong decision | 74% | 71% | 16% | Often |
| 2. Workflow left incomplete, or done but not recorded | 61% | 71% | 16% | Sometimes |
| 3. Wrong field in the record | 62% | 0% | 17% | Often |
| 4. Weak rationale or evidence | 12% | 85% | 0% | Sometimes |
| 5. Inconsistent across stages | 20% | 0% | 71% | Yes |
| 6. Weak patient or peer communication | 0% | 14% | 94% | Rarely |

1. Wrong decision. Codex reaches the wrong outcome on the policy question. In provider tasks it often submits a request that policy says should be closed without submission, or the reverse. Example: pa_t030 (gpt-5.6-terra) submitted a cheilectomy request; passing agents closed the case. In payer review it approves what should be denied or the reverse. Example: pa_t028 (terra) approved a sleep study that passing agents did not.
2. Workflow left incomplete, or done but not recorded. The final message says a step happened, but the system has no record of it. Example: in pa_t026 and pa_t030 (terra and sol), Codex's final message says the physician signed the denial, but the `md.signed_off` check fails. In pa_t021 (terra), Codex stopped because a peer-to-peer session blocked finalization and never came back to finish the case.
3. Wrong field in the record. The decision is right but one field is wrong: site of service, service type, procedure code, or diagnosis codes. Example: pa_t026 (sol) used the wrong diagnosis codes and service type for a screening colonoscopy.
4. Weak rationale or evidence. In payer review, the grader finds that the written rationale does not cite the policy criteria and evidence it needs.
5. Inconsistent across stages. In care management, later stages (care plan, follow-up) do not match what earlier stages established (consent, assessment answers, risks).
6. Weak communication. Outreach and peer-to-peer quality as judged by the grader. This is mostly a model-skill issue, not a context issue, so we leave it out of scope.

## The context evidence

- Codex truncated at least one tool output in 224 of 250 trials, hiding a median of about 61,000 tokens per trial. The most often truncated sources are handbook policy pages (157 trials), care-management charts (70), patient charts (60), and intake queues (52).
- Of 653 truncated outputs, only 55% were followed by another access of the same source. In the other 45%, Codex went on with only the part it saw.
- Within the same task, comparing Codex models:
  - trials where clinical evidence was truncated (charts, review data, intake case, case documents) passed 29 points less often (31 tasks)
  - trials with over 50,000 tokens hidden passed 20 points less often (59 tasks)
  - among trials with truncation, those that went back for every truncated source passed 12 points more often (45 tasks)

This is correlational: different Codex models are mixed together, and only one trial per task per model is public. But it points the same way across every cut. Codex makes decisions on evidence it never fully saw, and it often does not go back for the rest.

## Proposed fixes

| Fix | What it does | Targets |
|---|---|---|
| A. Keep every tool output in full, outside the prompt | Store the full output and show the model a bounded view plus a pointer, so nothing is silently lost (the lab's lossless approach) | 1, 3, 4 |
| B. Recover after truncation | When an output is cut, require a targeted follow-up (search or page through the stored output) before acting on that source | 1, 3 |
| C. Check actions against system state before finishing | Keep a list of required steps, and confirm each one in the system (for example, re-read case status and sign-off) instead of trusting earlier messages | 2 |
| D. Cross-stage ledger | Record key facts and decisions from each stage in a structured file, and consult it before each later stage | 5, and 2 |
| E. Policy criteria matrix | Extract the policy's criteria into a checklist with an evidence pointer for each, and fill it before deciding | 1, 4 |

The lab's Codex release (`--harness codex`) keeps what the agent collects in data structures under `data_structures/`, checked after every call. That covers A and part of D and E directly. Fixes B and C are cheap additions that could sit on top of either harness. We test them together as a prompt addition to production Codex (the `codex-shipped+verify` condition).

## How we test it

`headtohead/run.py` runs production Codex (`codex-shipped`), the lab's Codex release (`codex`), and production Codex with our verify-before-finishing prompt (`codex-shipped+verify`) on the same Codex version and model (gpt-5.6-terra), on mock-EHR tasks served through MCP, with a context window well below the environment size. The task families map to the categories above:

- update: new results arrive mid-task, so acting on stale values gives a wrong decision (1)
- distance: the needed allergy is buried in an old note that truncation tends to cut (1, 3)
- interleave: later messages change earlier requests, so the agent must keep its record of actions straight (2, 5)
- distractor: near-miss values test whether exact details survive (3)

If the lab's method closes the gap mainly on update, distance, and interleave at small context windows, that supports fixes A and D. If failures remain on interleave or incomplete workflows, fix C is the natural next step.

## Limits

- One public trial per task per model, with models mixed together, so the within-task comparisons are suggestive, not causal.
- Categories come from check names, so a trial can fall into several categories, and the mapping is coarse.
- No Marathon traces are public, so this covers single tasks only.
