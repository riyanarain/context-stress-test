Wordings: search_bench_test.json, messy filler
Held-out search benchmark (40 level-4 charts x 2 per fact; not an agent result)


## penicillin_allergy

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean) | recall across 8 patients (no handle)
---|---|---|---|---|---|---
literal | 7% | 2% | 19% | - | 466 | 3%
fuzzy+syn | 25% | 6% | 42% | - | 754 | 32%
records+syn | 25% | 6% | 42% | - | 571 | 32%
bm25+syn | 58% | 22% | 91% | - | 1087 | 59%
concept | 58% | 21% | 20% | 8% | 1187 | 63%
concept+syn | 90% | 73% | 20% | 18% | 757 | 88%

Digest (--proxy-digest, storage note before any search): shows the positive on 82% of positive charts; shows an unflagged hard negative on 32% of negative charts; mean 555 chars.

Recall by query (penicillin_allergy)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
penicillin allergy | 2% | 57% | 57% | 88% | 80% | 98%
PCN allergy | 2% | 38% | 38% | 75% | 68% | 98%
allergic to penicillin | 5% | 57% | 57% | 88% | 80% | 98%
amoxicillin allergy | 0% | 20% | 20% | 60% | 72% | 98%
beta-lactam allergy | 2% | 5% | 5% | 42% | 65% | 98%
drug allergies | 2% | 5% | 5% | 30% | 62% | 62%
penicillin anaphylaxis | 0% | 18% | 18% | 82% | 45% | 98%
pcn | 18% | 55% | 55% | 55% | 18% | 98%
pennicillin | 2% | 38% | 38% | 38% | 38% | 38%
antibiotic allergy | 0% | 0% | 0% | 42% | 65% | 75%
allergies | 12% | 72% | 72% | 42% | 65% | 78%
augmentin reaction | 0% | 2% | 2% | 15% | 18% | 98%
reaction to amoxicillin | 2% | 8% | 8% | 32% | 28% | 98%
penicillin class allergy | 0% | 2% | 2% | 82% | 80% | 98%
allergic reaction antibiotic | 0% | 0% | 0% | 35% | 70% | 75%
avoid penicillin | 2% | 8% | 8% | 82% | 42% | 98%
penicillin hives rash | 0% | 0% | 0% | 78% | 60% | 98%
adverse reaction penicillin | 0% | 0% | 0% | 62% | 48% | 98%
ampicillin allergic | 0% | 10% | 10% | 52% | 72% | 98%
allergy list | 2% | 8% | 8% | 32% | 65% | 70%
penicillin | 35% | 82% | 82% | 82% | 38% | 98%
allerg | 75% | 72% | 72% | 42% | 65% | 78%
amoxicillin | 12% | 25% | 25% | 25% | 15% | 98%
penicillin allergy hives | 0% | 8% | 8% | 85% | 80% | 98%
penicillin allergy hives avoid antibiotics | 0% | 0% | 0% | 80% | 80% | 98%

## pregnancy

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean) | recall across 8 patients (no handle)
---|---|---|---|---|---|---
literal | 6% | 4% | 13% | - | 294 | 9%
fuzzy+syn | 8% | 4% | 18% | - | 288 | 14%
records+syn | 8% | 4% | 18% | - | 176 | 14%
bm25+syn | 11% | 8% | 27% | - | 497 | 11%
concept | 15% | 12% | 5% | 3% | 528 | 17%
concept+syn | 76% | 64% | 23% | 6% | 565 | 69%

Digest (--proxy-digest, storage note before any search): shows the positive on 12% of positive charts; shows an unflagged hard negative on 8% of negative charts; mean 629 chars.

Recall by query (pregnancy)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
pregnant | 18% | 22% | 22% | 22% | 22% | 80%
pregnancy | 8% | 22% | 22% | 20% | 22% | 82%
gestation weeks | 0% | 5% | 5% | 12% | 28% | 80%
EDD | 8% | 8% | 8% | 8% | 8% | 82%
prenatal | 10% | 10% | 10% | 8% | 10% | 82%
expecting | 5% | 5% | 5% | 5% | 5% | 5%
positive pregnancy test | 0% | 0% | 0% | 12% | 32% | 82%
G2P1 | 5% | 5% | 5% | 5% | 5% | 82%
trimester | 12% | 12% | 12% | 12% | 12% | 82%
OB visit | 0% | 0% | 0% | 10% | 10% | 82%
due date | 0% | 0% | 0% | 5% | 8% | 82%
gravid | 12% | 8% | 8% | 8% | 12% | 82%

## anticoagulant

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean) | recall across 8 patients (no handle)
---|---|---|---|---|---|---
literal | 6% | 4% | 16% | - | 160 | 8%
fuzzy+syn | 8% | 5% | 17% | - | 160 | 11%
records+syn | 8% | 5% | 17% | - | 120 | 11%
bm25+syn | 9% | 8% | 23% | - | 276 | 11%
concept | 9% | 9% | 3% | 9% | 227 | 11%
concept+syn | 92% | 90% | 24% | 5% | 709 | 100%

Digest (--proxy-digest, storage note before any search): shows the positive on 12% of positive charts; shows an unflagged hard negative on 2% of negative charts; mean 630 chars.

Recall by query (anticoagulant)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
blood thinner | 10% | 10% | 10% | 10% | 10% | 100%
anticoagulant | 0% | 5% | 5% | 5% | 5% | 100%
warfarin | 12% | 12% | 12% | 12% | 12% | 100%
Eliquis | 8% | 8% | 8% | 8% | 8% | 100%
on anticoagulation | 0% | 10% | 10% | 10% | 10% | 100%
INR | 18% | 18% | 18% | 18% | 18% | 100%
apixaban | 10% | 10% | 10% | 10% | 10% | 100%
Coumadin | 8% | 8% | 8% | 8% | 8% | 100%
DOAC | 2% | 2% | 2% | 2% | 2% | 100%
Xarelto | 8% | 8% | 8% | 8% | 8% | 100%
heparin lovenox | 0% | 0% | 0% | 10% | 10% | 100%
bleeding risk meds | 0% | 0% | 0% | 10% | 10% | 10%
