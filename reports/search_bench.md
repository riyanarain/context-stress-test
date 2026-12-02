Wordings: search_bench_heldout.json
Held-out search benchmark (40 level-4 charts x 2 per fact; not an agent result)


## penicillin_allergy

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean) | recall across 8 patients (no handle)
---|---|---|---|---|---|---
literal | 5% | 2% | 19% | - | 698 | 2%
fuzzy+syn | 19% | 6% | 35% | - | 762 | 22%
records+syn | 23% | 6% | 39% | - | 729 | 26%
bm25+syn | 47% | 26% | 63% | - | 712 | 50%
concept | 49% | 38% | 5% | 5% | 521 | 56%
concept+syn | 99% | 87% | 11% | 7% | 674 | 98%

Digest (--proxy-digest, storage note before any search): shows the positive on 95% of positive charts; shows an unflagged hard negative on 12% of negative charts; mean 612 chars.

Recall by query (penicillin_allergy)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
penicillin allergy | 2% | 50% | 50% | 90% | 75% | 100%
allergic to penicillin | 5% | 50% | 50% | 90% | 75% | 100%
PCN allergy | 2% | 40% | 40% | 57% | 62% | 100%
allerg | 2% | 2% | 52% | 15% | 62% | 95%
amoxicillin reaction | 0% | 2% | 2% | 35% | 30% | 100%
drug allergies | 0% | 2% | 2% | 18% | 62% | 95%
beta-lactam allergy | 0% | 0% | 0% | 15% | 62% | 100%
pen allergy hives | 0% | 0% | 0% | 32% | 70% | 100%
Augmentin | 2% | 2% | 2% | 2% | 2% | 100%
amoxicillin | 10% | 22% | 22% | 22% | 18% | 100%
adverse reaction antibiotic | 0% | 0% | 0% | 18% | 18% | 95%
anaphylaxis antibiotic | 0% | 2% | 2% | 20% | 20% | 95%
penicillin | 35% | 85% | 85% | 85% | 40% | 100%
allergy list medications | 0% | 0% | 0% | 8% | 60% | 95%
does the patient have a penicillin allergy | 0% | 0% | 0% | 90% | 75% | 100%
PCN | 12% | 52% | 52% | 52% | 12% | 100%
allergic reaction to antibiotics | 0% | 2% | 2% | 32% | 72% | 95%
history of anaphylaxis to penicillin | 0% | 0% | 0% | 85% | 48% | 100%
ampicillin | 5% | 18% | 18% | 18% | 18% | 100%
hives after antibiotic | 0% | 0% | 0% | 30% | 30% | 100%
penicillin allergy hives | 0% | 8% | 8% | 92% | 80% | 100%
penicillin allergy hives avoid antibiotics | 0% | 0% | 0% | 92% | 82% | 100%

## pregnancy

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean) | recall across 8 patients (no handle)
---|---|---|---|---|---|---
literal | 9% | 4% | 18% | - | 268 | 9%
fuzzy+syn | 13% | 4% | 22% | - | 351 | 19%
records+syn | 13% | 4% | 22% | - | 211 | 20%
bm25+syn | 18% | 13% | 28% | - | 230 | 15%
concept | 22% | 21% | 4% | 0% | 330 | 21%
concept+syn | 92% | 83% | 5% | 0% | 518 | 91%

Digest (--proxy-digest, storage note before any search): shows the positive on 78% of positive charts; shows an unflagged hard negative on 5% of negative charts; mean 593 chars.

Recall by query (pregnancy)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
pregnant | 25% | 35% | 35% | 35% | 35% | 92%
pregnancy | 10% | 35% | 35% | 35% | 35% | 92%
is the patient pregnant | 0% | 35% | 35% | 35% | 35% | 92%
gestational age | 2% | 2% | 2% | 5% | 5% | 92%
prenatal | 12% | 12% | 12% | 10% | 12% | 92%
G2P1 | 5% | 5% | 5% | 5% | 5% | 92%
hCG positive | 2% | 8% | 8% | 12% | 12% | 92%
trimester | 8% | 8% | 8% | 8% | 8% | 92%
expecting due date | 0% | 0% | 0% | 10% | 10% | 92%
OB visit weeks gestation | 0% | 0% | 0% | 42% | 55% | 92%
pregn | 35% | 0% | 0% | 0% | 35% | 92%
LMP | 12% | 12% | 12% | 12% | 12% | 92%

## anticoagulant

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean) | recall across 8 patients (no handle)
---|---|---|---|---|---|---
literal | 4% | 4% | 16% | - | 78 | 6%
fuzzy+syn | 6% | 5% | 15% | - | 74 | 9%
records+syn | 6% | 5% | 15% | - | 64 | 9%
bm25+syn | 11% | 8% | 22% | - | 256 | 9%
concept | 12% | 11% | 6% | 4% | 334 | 9%
concept+syn | 98% | 92% | 12% | 5% | 439 | 97%

Digest (--proxy-digest, storage note before any search): shows the positive on 82% of positive charts; shows an unflagged hard negative on 10% of negative charts; mean 628 chars.

Recall by query (anticoagulant)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
anticoagulant | 0% | 8% | 8% | 8% | 8% | 98%
blood thinner | 5% | 5% | 5% | 5% | 8% | 98%
warfarin | 15% | 15% | 15% | 15% | 15% | 98%
on Eliquis | 0% | 8% | 8% | 8% | 8% | 98%
INR | 12% | 12% | 12% | 12% | 12% | 98%
DOAC | 5% | 5% | 5% | 5% | 5% | 98%
Xarelto rivaroxaban | 0% | 0% | 0% | 12% | 12% | 98%
is the patient on anticoagulation | 0% | 10% | 10% | 10% | 10% | 98%
Coumadin | 5% | 5% | 5% | 5% | 5% | 98%
heparin enoxaparin | 0% | 0% | 0% | 10% | 10% | 98%
anticoag | 10% | 2% | 2% | 2% | 10% | 98%
takes blood thinners daily | 0% | 0% | 0% | 38% | 40% | 98%

## Replay of Codex's recorded searches

method | searches | allergy charts found | no-allergy charts: returned text | mean chars
---|---|---|---|---
literal | 486 | 118 of 184 | 10 of 302 | 359
fuzzy+syn | 486 | 118 of 184 | 35 of 302 | 998
records+syn | 486 | 118 of 184 | 35 of 302 | 991
bm25+syn | 486 | 137 of 184 | 70 of 302 | 354
concept | 486 | 137 of 184 | 70 of 302 | 143
concept+syn | 486 | 184 of 184 | 35 of 302 | 239
