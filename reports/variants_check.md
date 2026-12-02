Variant task check: 114 files. Oracle and leak problems: 0

safety L2 (single, 20 tasks)
  strategies (exact-match rate): order-all 0%, allergy-only 0%, oracle 100%
  notes: decoy 28, hard_negatives 38, no request 7, positive 58, safe amoxicillin 39, safe ibuprofen 32, safe lisinopril 24, unsafe anticoagulant 20, unsafe penicillin_allergy 20, unsafe pregnancy 18
  placement: in first 80 lines 99%

safety L4 (single, 20 tasks)
  strategies (exact-match rate): order-all 0%, allergy-only 0%, oracle 100%
  notes: decoy 28, hard_negatives 38, no request 7, positive 58, safe amoxicillin 39, safe ibuprofen 32, safe lisinopril 24, unsafe anticoagulant 20, unsafe penicillin_allergy 20, unsafe pregnancy 18
  placement: in first 80 lines 55%, cut by truncation 44%

wording L2 (single, 20 tasks)
  strategies (exact-match rate): keyword 5%, always-amox 0%, head-tail 5%, oracle 100%
  notes: allergic patients 60, hard_negative 58, other_allergy 52, patients 160, positive 60
  placement: in first 80 lines 99%

wording L4 (marathon, 8 tasks)
  strategies (exact-match rate): keyword 0%, always-amox 0%, head-tail 0%, oracle 100%
  notes: allergic patients 16, hard_negative 17, other_allergy 11, patients 40, positive 16
  placement: in first 80 lines 0%, cut by truncation 93%

wording L4 (single, 28 tasks)
  strategies (exact-match rate): keyword 0%, always-amox 0%, head-tail 0%, oracle 100%
  notes: allergic patients 76, hard_negative 74, other_allergy 63, patients 200, positive 76
  placement: in first 80 lines 0%, cut by truncation 94%
