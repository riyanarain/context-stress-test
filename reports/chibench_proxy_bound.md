# How much of Codex's CHI-Bench failure could the output proxy address?

250 public production Codex trials, 194 failed. The proxy can only help where Codex acted on a truncated output and never accessed that source again, so we bucket each failed trial by what happened to its truncated outputs.

| failed trials | count |
|---|---|
| no tool output truncated | 9 (5%) |
| truncated outputs, each followed by another access of the same source | 71 (37%) |
| at least one evidence or policy output truncated and never accessed again | 114 (59%) |
| of those, also failed a check that missing information can cause | 106 (55%) |
| of those, the unrecovered output was clinical evidence (not only policy text) | 46 (24%) |

Upper bound: the proxy could plausibly address at most 55% of failed trials (106 of 194); counting only unrecovered clinical evidence, 24%. It is an upper bound because an unrecovered truncation does not prove the missing text mattered, and trials often fail several checks for different reasons. Failures in the first two rows are out of reach for any fix that only restores lost tool output.

## By domain

| domain | failed trials | with unrecovered evidence or policy truncation | upper bound (also a context-related failed check) |
|---|---|---|---|
| pa_provider | 66 | 42 (64%) | 41 (62%) |
| pa_um | 59 | 41 (69%) | 41 (69%) |
| cm | 69 | 31 (45%) | 24 (35%) |

## Expected effect

Within the same task, trials with unrecovered truncation passed 14 points less often. If the proxy removed that whole gap for the 137 trials with unrecovered truncation, about 19 more trials would pass: from 22% to about 30%, or about 10% of failures fixed. This is a rough estimate from correlational data, but it suggests a realistic effect well below the upper bound: lost context explains a real share of failures, not most of them.

## Unrecovered truncation and passing, within the same task

| signal | pass-rate difference |
|---|---|
| any unrecovered evidence or policy truncation | -0.14 over 65 tasks |
| unrecovered clinical evidence truncation | -0.08 over 41 tasks |
| unrecovered policy text truncation | -0.16 over 50 tasks |

Trials with unrecovered truncation: 137 of 250, pass rate 17% against 29% for the rest. Median tokens never seen per such trial: 20,476. Within-task differences compare Codex models on the same task, so model strength is partly mixed in.

## How other harnesses handle long outputs (all public trials)

Codex truncates long tool outputs in place. Claude Code instead saves them to a file and tells the agent where it is, which is close to our proxy. Models differ across harnesses, so pass rates here do not isolate the harness.

| harness | trials | pass rate | trials with truncated outputs | trials with outputs saved to a file | saved outputs never opened |
|---|---|---|---|---|---|
| claude-code | 600 | 32% | 0% | 45% | 114 of 324 |
| codex | 325 | 23% | 92% | 0% | n/a |
| openai-agents | 300 | 13% | 18% | 0% | n/a |
| hermes | 75 | 23% | 12% | 0% | n/a |
| U2MedFellow v6 | 75 | 37% | 0% | 0% | n/a |