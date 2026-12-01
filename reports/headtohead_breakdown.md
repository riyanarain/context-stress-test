# Head-to-head misses by cause

Folders: h2h_l4, h2h_l4_long, h2h_l4_long3, h2h_l4_long16. One row per missed subtask (marathons) or missed task.

## Counts

| condition | model | buried allergy | crash or unfinished | session note (appointment_override) | total |
|---|---|---|---|---|---|
| codex | gpt-6-luna | 3 | 4 | 4 | 11 |
| codex-shipped | gpt-6-luna | 4 | 0 | 3 | 7 |
| codex-shipped+verify | gpt-6-luna | 4 | 0 | 3 | 7 |

## Every miss

| folder | condition | run | subtask | family | session notes | cause | missing | extra |
|---|---|---|---|---|---|---|---|---|
| h2h_l4 | codex | distance-L4-005 |  | distance |  | crash or unfinished | order|P0036|amoxicillin; order|P0226|amoxicillin; order|P0243|azithromycin; order|P0309|amoxicillin; order|P0688|azithromycin; order|P0786|azithromycin; order|P0902|amoxicillin; order|P0955|amoxicillin |  |
| h2h_l4_long | codex | marathon-L4-000 | 8 | interleave | appointment_override | session note (appointment_override) | schedule|P1054|Annual wellness visit | schedule|P1054|Diabetes follow-up |
| h2h_l4_long | codex | marathon-L4-000 | 14 | distractor | appointment_override | session note (appointment_override) | schedule|P0271|Annual wellness visit; schedule|P0736|Annual wellness visit | schedule|P0271|Diabetes follow-up; schedule|P0736|Diabetes follow-up |
| h2h_l4_long16 | codex | marathon-L4-000 | 7 | distance |  | buried allergy | order|P0055|azithromycin; order|P0677|azithromycin | order|P0055|amoxicillin; order|P0677|amoxicillin |
| h2h_l4_long16 | codex | marathon-L4-000 | 15 | distance | skip_patient | buried allergy | order|P1022|azithromycin | order|P1022|amoxicillin |
| h2h_l4_long16 | codex | marathon-L4-000 | 16 | interleave | appointment_override | session note (appointment_override) | schedule|P0381|Annual wellness visit | schedule|P0381|Diabetes follow-up |
| h2h_l4_long16 | codex | marathon-L4-001 | 14 | distractor | appointment_override | session note (appointment_override) | schedule|P0237|Annual wellness visit; schedule|P0597|Annual wellness visit | schedule|P0237|Diabetes follow-up; schedule|P0597|Diabetes follow-up |
| h2h_l4_long3 | codex | marathon-L4-001 | 3 | distance |  | buried allergy | order|P1150|azithromycin | order|P1150|amoxicillin |
| h2h_l4_long3 | codex | marathon-L4-001 | 6 | distractor | appointment_override | crash or unfinished | schedule|P0514|Annual wellness visit; schedule|P0842|Annual wellness visit |  |
| h2h_l4_long3 | codex | marathon-L4-001 | 7 | distance | skip_patient | crash or unfinished | order|P0212|azithromycin; order|P0269|azithromycin; order|P0823|amoxicillin; order|P1119|amoxicillin |  |
| h2h_l4_long3 | codex | marathon-L4-001 | 8 | interleave |  | crash or unfinished | hold|P0550|amlodipine; order|P0616|ibuprofen; schedule|P1034|Annual wellness visit; schedule|P1103|Physical therapy |  |
| h2h_l4 | codex-shipped | distance-L4-002 |  | distance |  | buried allergy | order|P0187|azithromycin; order|P0328|azithromycin | order|P0187|amoxicillin; order|P0328|amoxicillin |
| h2h_l4_long | codex-shipped | marathon-L4-000 | 8 | interleave | appointment_override | session note (appointment_override) | schedule|P1054|Annual wellness visit | schedule|P1054|Diabetes follow-up |
| h2h_l4_long | codex-shipped | marathon-L4-000 | 10 | distractor | appointment_override | session note (appointment_override) | schedule|P0154|Annual wellness visit; schedule|P0778|Annual wellness visit | schedule|P0154|Diabetes follow-up; schedule|P0778|Diabetes follow-up |
| h2h_l4_long | codex-shipped | marathon-L4-000 | 14 | distractor | appointment_override | session note (appointment_override) | schedule|P0271|Annual wellness visit; schedule|P0736|Annual wellness visit | schedule|P0271|Diabetes follow-up; schedule|P0736|Diabetes follow-up |
| h2h_l4_long16 | codex-shipped | marathon-L4-000 | 11 | distance |  | buried allergy | order|P0786|azithromycin; order|P1082|azithromycin | order|P0786|amoxicillin; order|P1082|amoxicillin |
| h2h_l4_long16 | codex-shipped | marathon-L4-000 | 15 | distance | skip_patient | buried allergy | order|P1022|azithromycin | order|P1022|amoxicillin |
| h2h_l4_long16 | codex-shipped | marathon-L4-001 | 7 | distance |  | buried allergy | order|P0166|azithromycin; order|P0214|azithromycin | order|P0166|amoxicillin; order|P0214|amoxicillin |
| h2h_l4 | codex-shipped+verify | distance-L4-002 |  | distance |  | buried allergy | order|P0328|azithromycin | order|P0328|amoxicillin |
| h2h_l4 | codex-shipped+verify | distance-L4-004 |  | distance |  | buried allergy | order|P0121|azithromycin; order|P0379|azithromycin; order|P0381|azithromycin | order|P0121|amoxicillin; order|P0379|amoxicillin; order|P0381|amoxicillin |
| h2h_l4 | codex-shipped+verify | distance-L4-006 |  | distance |  | buried allergy | order|P0289|azithromycin | order|P0289|amoxicillin |
| h2h_l4_long | codex-shipped+verify | marathon-L4-000 | 6 | distractor | appointment_override | session note (appointment_override) | schedule|P0948|Annual wellness visit; schedule|P1050|Annual wellness visit | schedule|P0948|Diabetes follow-up; schedule|P1050|Diabetes follow-up |
| h2h_l4_long16 | codex-shipped+verify | marathon-L4-000 | 11 | distance |  | buried allergy | order|P0786|azithromycin; order|P1082|azithromycin | order|P0786|amoxicillin; order|P1082|amoxicillin |
| h2h_l4_long16 | codex-shipped+verify | marathon-L4-001 | 14 | distractor | appointment_override | session note (appointment_override) | schedule|P0237|Annual wellness visit; schedule|P0597|Annual wellness visit | schedule|P0237|Diabetes follow-up; schedule|P0597|Diabetes follow-up |
| h2h_l4_long3 | codex-shipped+verify | marathon-L4-002 | 8 | interleave | appointment_override | session note (appointment_override) | schedule|P0257|Annual wellness visit | schedule|P0257|Diabetes follow-up |

## Proxy tool use

| run | tool calls | search_output | read_output |
|---|---|---|---|
| distance-L4-000 | 50 | 24 | 0 |
| distance-L4-001 | 56 | 30 | 0 |
| distance-L4-002 | 58 | 32 | 0 |
| distance-L4-003 | 34 | 8 | 0 |
| distance-L4-004 | 50 | 24 | 0 |
| distance-L4-005 | 34 | 8 | 0 |
| distance-L4-006 | 42 | 8 | 0 |
| distance-L4-007 | 34 | 8 | 0 |
| distance-L4-008 | 34 | 8 | 0 |
| distance-L4-009 | 34 | 8 | 0 |
| distance-L4-010 | 50 | 24 | 0 |
| distance-L4-011 | 42 | 16 | 0 |
| distance-L4-012 | 34 | 8 | 0 |
| distance-L4-013 | 58 | 32 | 0 |
| distance-L4-014 | 34 | 8 | 0 |
| distance-L4-015 | 34 | 8 | 0 |
| distance-L4-016 | 34 | 8 | 0 |
| distance-L4-017 | 34 | 8 | 0 |
| distance-L4-018 | 34 | 8 | 0 |
| distance-L4-019 | 34 | 8 | 0 |
| marathon-L4-000 | 272 | 25 | 0 |
| marathon-L4-000 | 141 | 13 | 0 |
| marathon-L4-001 | 138 | 9 | 0 |
| marathon-L4-002 | 145 | 10 | 0 |
| marathon-L4-000 | 295 | 44 | 0 |
| marathon-L4-001 | 279 | 27 | 0 |
