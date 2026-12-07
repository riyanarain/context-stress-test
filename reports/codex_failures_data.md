# Production Codex on CHI-Bench: failure data

225 public leaderboard trials from 3 production Codex runs (one trial per task each). Overall pass rate 17%.

| run | trials | pass rate |
|---|---|---|
| 2026-07-24-gpt-5-6-sol-codex | 75 | 25% |
| 2026-07-24-gpt-5-6-terra-codex | 75 | 13% |
| 2026-07-24-gpt-5-6-luna-codex | 75 | 13% |

## Failure categories (share of failed trials with at least one failed check in the category)

| category | pa_provider | pa_um | cm |
|---|---|---|---|
| Wrong decision | 72% | 71% | 16% |
| Workflow left incomplete | 59% | 71% | 16% |
| Wrong field in the record | 66% | 0% | 17% |
| Weak rationale or evidence | 12% | 85% | 0% |
| Inconsistent across stages | 19% | 0% | 71% |
| Weak patient or peer communication | 0% | 14% | 94% |
| Other | 5% | 12% | 0% |

Failed trials per domain: pa_provider 58 of 75, pa_um 59 of 75, cm 69 of 75

## Truncation of tool outputs

224 of 225 trials had at least one tool output truncated. Median tokens hidden per truncated trial: 61,033. Of 653 truncated outputs, 361 (55%) were followed by another access of the same source.

| truncated source | trials |
|---|---|
| handbook | 157 |
| exec | 84 |
| cm_chart_get_chart_data | 70 |
| chart_get_patient_chart_by_patient | 60 |
| payer_intake_hub_list_intake_queue | 52 |
| chart_search_patients | 50 |
| cm_intake_list_referral_queue | 43 |
| cases_list_cases | 23 |
| docs_create_submission_bundle | 22 |
| determination_get_summary | 15 |

## Context signals vs passing, within the same task (across Codex models)

| signal | pass-rate difference |
|---|---|
| clinical evidence output truncated (chart, review data, intake case, case documents) | -0.14 over 18 tasks |
| handbook policy text truncated | -0.04 over 45 tasks |
| over 50K tokens hidden by truncation | -0.09 over 45 tasks |
| went back for every truncated source (trials with truncation only) | +0.12 over 45 tasks |

These compare different Codex models on the same task, so model strength is partly mixed in. They show where to look; the head-to-head runs test causes.