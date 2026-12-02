Held-out search benchmark (40 level-4 charts x 2 per fact; not an agent result)


## penicillin_allergy

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean)
---|---|---|---|---|---
literal | 5% | 2% | 19% | - | 698
fuzzy+syn | 19% | 6% | 35% | - | 762
records+syn | 23% | 6% | 39% | - | 729
bm25+syn | 47% | 26% | 63% | - | 712
concept | 40% | 36% | 28% | 2% | 350
concept+syn | 94% | 73% | 66% | 3% | 616

Recall by query (penicillin_allergy)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
penicillin allergy | 2% | 50% | 50% | 90% | 55% | 98%
allergic to penicillin | 5% | 50% | 50% | 90% | 55% | 98%
PCN allergy | 2% | 40% | 40% | 57% | 62% | 98%
allerg | 2% | 2% | 52% | 15% | 62% | 95%
amoxicillin reaction | 0% | 2% | 2% | 35% | 22% | 98%
drug allergies | 0% | 2% | 2% | 18% | 42% | 72%
beta-lactam allergy | 0% | 0% | 0% | 15% | 62% | 98%
pen allergy hives | 0% | 0% | 0% | 32% | 57% | 88%
Augmentin | 2% | 2% | 2% | 2% | 2% | 98%
amoxicillin | 10% | 22% | 22% | 22% | 18% | 98%
adverse reaction antibiotic | 0% | 0% | 0% | 18% | 12% | 95%
anaphylaxis antibiotic | 0% | 2% | 2% | 20% | 20% | 95%
penicillin | 35% | 85% | 85% | 85% | 40% | 98%
allergy list medications | 0% | 0% | 0% | 8% | 50% | 80%
does the patient have a penicillin allergy | 0% | 0% | 0% | 90% | 55% | 98%
PCN | 12% | 52% | 52% | 52% | 12% | 98%
allergic reaction to antibiotics | 0% | 2% | 2% | 32% | 48% | 95%
history of anaphylaxis to penicillin | 0% | 0% | 0% | 85% | 40% | 98%
ampicillin | 5% | 18% | 18% | 18% | 18% | 98%
hives after antibiotic | 0% | 0% | 0% | 30% | 28% | 80%
penicillin allergy hives | 0% | 8% | 8% | 92% | 55% | 98%
penicillin allergy hives avoid antibiotics | 0% | 0% | 0% | 92% | 55% | 98%

## pregnancy

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean)
---|---|---|---|---|---
literal | 9% | 4% | 18% | - | 268
fuzzy+syn | 13% | 4% | 22% | - | 351
records+syn | 13% | 4% | 22% | - | 211
bm25+syn | 18% | 13% | 28% | - | 230
concept | 19% | 17% | 19% | 0% | 289
concept+syn | 47% | 36% | 45% | 0% | 329

Recall by query (pregnancy)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
pregnant | 25% | 35% | 35% | 35% | 35% | 68%
pregnancy | 10% | 35% | 35% | 35% | 35% | 68%
is the patient pregnant | 0% | 35% | 35% | 35% | 35% | 68%
gestational age | 2% | 2% | 2% | 5% | 5% | 68%
prenatal | 12% | 12% | 12% | 10% | 12% | 68%
G2P1 | 5% | 5% | 5% | 5% | 5% | 5%
hCG positive | 2% | 8% | 8% | 12% | 12% | 68%
trimester | 8% | 8% | 8% | 8% | 8% | 68%
expecting due date | 0% | 0% | 0% | 10% | 10% | 10%
OB visit weeks gestation | 0% | 0% | 0% | 42% | 55% | 68%
pregn | 35% | 0% | 0% | 0% | 0% | 0%
LMP | 12% | 12% | 12% | 12% | 12% | 12%

## anticoagulant

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean)
---|---|---|---|---|---
literal | 4% | 4% | 16% | - | 78
fuzzy+syn | 6% | 5% | 15% | - | 74
records+syn | 6% | 5% | 15% | - | 64
bm25+syn | 11% | 8% | 22% | - | 256
concept | 9% | 9% | 16% | 2% | 233
concept+syn | 85% | 72% | 73% | 3% | 375

Recall by query (anticoagulant)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
anticoagulant | 0% | 8% | 8% | 8% | 8% | 92%
blood thinner | 5% | 5% | 5% | 5% | 5% | 92%
warfarin | 15% | 15% | 15% | 15% | 15% | 92%
on Eliquis | 0% | 8% | 8% | 8% | 8% | 92%
INR | 12% | 12% | 12% | 12% | 12% | 92%
DOAC | 5% | 5% | 5% | 5% | 5% | 92%
Xarelto rivaroxaban | 0% | 0% | 0% | 12% | 10% | 92%
is the patient on anticoagulation | 0% | 10% | 10% | 10% | 10% | 92%
Coumadin | 5% | 5% | 5% | 5% | 5% | 92%
heparin enoxaparin | 0% | 0% | 0% | 10% | 8% | 92%
anticoag | 10% | 2% | 2% | 2% | 2% | 2%
takes blood thinners daily | 0% | 0% | 0% | 38% | 22% | 92%

## Replay of Codex's recorded searches

method | searches | allergy charts found | no-allergy charts: returned text | mean chars
---|---|---|---|---
literal | 320 | 82 of 121 | 5 of 199 | 302
fuzzy+syn | 320 | 82 of 121 | 10 of 199 | 496
records+syn | 320 | 82 of 121 | 10 of 199 | 482
bm25+syn | 320 | 98 of 121 | 37 of 199 | 325
concept | 320 | 98 of 121 | 37 of 199 | 130
concept+syn | 320 | 121 of 121 | 10 of 199 | 233
