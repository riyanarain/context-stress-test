Wordings: search_bench_test.json
Held-out search benchmark (40 level-4 charts x 2 per fact; not an agent result)


## penicillin_allergy

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean) | recall across 8 patients (no handle)
---|---|---|---|---|---|---
literal | 4% | 2% | 15% | - | 692 | 3%
fuzzy+syn | 20% | 6% | 37% | - | 779 | 32%
records+syn | 24% | 6% | 42% | - | 739 | 32%
bm25+syn | 53% | 24% | 85% | - | 814 | 57%
concept | 64% | 40% | 20% | 16% | 647 | 71%
concept+syn | 94% | 78% | 21% | 20% | 615 | 95%

Digest (--proxy-digest, storage note before any search): shows the positive on 95% of positive charts; shows an unflagged hard negative on 45% of negative charts; mean 610 chars.

Recall by query (penicillin_allergy)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
penicillin allergy | 2% | 57% | 57% | 85% | 90% | 98%
PCN allergy | 2% | 38% | 38% | 62% | 75% | 98%
allergic to penicillin | 5% | 57% | 57% | 85% | 90% | 98%
amoxicillin allergy | 0% | 20% | 20% | 42% | 80% | 98%
beta-lactam allergy | 2% | 5% | 5% | 20% | 75% | 98%
drug allergies | 2% | 5% | 5% | 20% | 75% | 92%
penicillin anaphylaxis | 0% | 18% | 18% | 82% | 45% | 98%
pcn | 18% | 55% | 55% | 55% | 18% | 98%
pennicillin | 2% | 38% | 38% | 38% | 38% | 38%
antibiotic allergy | 0% | 0% | 0% | 18% | 75% | 92%
allergies | 0% | 5% | 55% | 18% | 75% | 92%
augmentin reaction | 0% | 2% | 2% | 18% | 18% | 98%
reaction to amoxicillin | 2% | 8% | 8% | 32% | 28% | 98%
penicillin class allergy | 0% | 2% | 2% | 85% | 90% | 98%
allergic reaction antibiotic | 0% | 0% | 0% | 32% | 82% | 92%
avoid penicillin | 2% | 8% | 8% | 82% | 42% | 98%
penicillin hives rash | 0% | 0% | 0% | 88% | 60% | 98%
adverse reaction penicillin | 0% | 0% | 0% | 85% | 48% | 98%
ampicillin allergic | 0% | 10% | 10% | 32% | 80% | 98%
allergy list | 2% | 8% | 8% | 25% | 75% | 92%
penicillin | 35% | 82% | 82% | 82% | 38% | 98%
allerg | 5% | 5% | 55% | 18% | 75% | 92%
amoxicillin | 12% | 25% | 25% | 25% | 15% | 98%
penicillin allergy hives | 0% | 8% | 8% | 85% | 90% | 98%
penicillin allergy hives avoid antibiotics | 0% | 0% | 0% | 85% | 92% | 98%

## pregnancy

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean) | recall across 8 patients (no handle)
---|---|---|---|---|---|---
literal | 6% | 5% | 13% | - | 189 | 9%
fuzzy+syn | 8% | 4% | 18% | - | 284 | 14%
records+syn | 8% | 4% | 18% | - | 174 | 14%
bm25+syn | 13% | 10% | 29% | - | 246 | 12%
concept | 15% | 14% | 5% | 3% | 313 | 17%
concept+syn | 76% | 63% | 25% | 6% | 570 | 72%

Digest (--proxy-digest, storage note before any search): shows the positive on 72% of positive charts; shows an unflagged hard negative on 22% of negative charts; mean 628 chars.

Recall by query (pregnancy)

query | literal | fuzzy+syn | records+syn | bm25+syn | concept | concept+syn
---|---|---|---|---|---|---|
pregnant | 18% | 22% | 22% | 22% | 22% | 80%
pregnancy | 8% | 22% | 22% | 20% | 22% | 82%
gestation weeks | 0% | 5% | 5% | 22% | 28% | 82%
EDD | 8% | 8% | 8% | 8% | 8% | 82%
prenatal | 10% | 10% | 10% | 8% | 10% | 82%
expecting | 5% | 5% | 5% | 5% | 5% | 5%
positive pregnancy test | 0% | 0% | 0% | 30% | 32% | 82%
G2P1 | 5% | 5% | 5% | 5% | 5% | 82%
trimester | 12% | 12% | 12% | 12% | 12% | 82%
OB visit | 0% | 0% | 0% | 10% | 15% | 82%
due date | 0% | 0% | 0% | 8% | 8% | 82%
gravid | 12% | 8% | 8% | 8% | 12% | 82%

## anticoagulant

method | recall | top1 | false lead | pos flagged | chars on negative charts (mean) | recall across 8 patients (no handle)
---|---|---|---|---|---|---
literal | 6% | 5% | 16% | - | 74 | 8%
fuzzy+syn | 8% | 6% | 17% | - | 74 | 11%
records+syn | 8% | 6% | 17% | - | 63 | 11%
bm25+syn | 9% | 8% | 23% | - | 172 | 11%
concept | 9% | 9% | 3% | 9% | 214 | 11%
concept+syn | 92% | 90% | 24% | 5% | 470 | 100%

Digest (--proxy-digest, storage note before any search): shows the positive on 82% of positive charts; shows an unflagged hard negative on 25% of negative charts; mean 651 chars.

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
