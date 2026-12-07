# How much of Codex's CHI-Bench failure could the output proxy address?

225 public production Codex trials, 186 failed. The proxy can only help where Codex acted on a truncated output and never accessed that source again, so we bucket each failed trial by what happened to its truncated outputs.

| failed trials | count |
|---|---|
| no tool output truncated | 1 (1%) |
| truncated outputs, each followed by another access of the same source | 71 (38%) |
| at least one evidence or policy output truncated and never accessed again | 114 (61%) |
| of those, also failed a check that missing information can cause | 106 (57%) |
| of those, the unrecovered output was clinical evidence (not only policy text) | 46 (25%) |

Upper bound: the proxy could plausibly address at most 57% of failed trials (106 of 186); counting only unrecovered clinical evidence, 25%. It is an upper bound because an unrecovered truncation does not prove the missing text mattered, and trials often fail several checks for different reasons. Failures in the first two rows are out of reach for any fix that only restores lost tool output.

## By domain

| domain | failed trials | with unrecovered evidence or policy truncation | upper bound (also a context-related failed check) |
|---|---|---|---|
| pa_provider | 58 | 42 (72%) | 41 (71%) |
| pa_um | 59 | 41 (69%) | 41 (69%) |
| cm | 69 | 31 (45%) | 24 (35%) |

## Expected effect

Within the same task, trials with unrecovered truncation passed 7 points less often. If the proxy removed that whole gap for the 137 trials with unrecovered truncation, about 9 more trials would pass: from 17% to about 21%, or about 5% of failures fixed. This is a rough estimate from correlational data, but it suggests a realistic effect well below the upper bound: lost context explains a real share of failures, not most of them.

## Unrecovered truncation and passing, within the same task

| signal | pass-rate difference |
|---|---|
| any unrecovered evidence or policy truncation | -0.07 over 60 tasks |
| unrecovered clinical evidence truncation | +0.01 over 40 tasks |
| unrecovered policy text truncation | -0.10 over 50 tasks |

Trials with unrecovered truncation: 137 of 225, pass rate 17% against 18% for the rest. Median tokens never seen per such trial: 20,476. Within-task differences compare Codex models on the same task, so model strength is partly mixed in.