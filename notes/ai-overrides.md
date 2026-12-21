# Where I overrode AI tools

Feeds the README's "how I used AI tools" section. One entry per time an AI suggestion was rejected or corrected, with the evidence.

## Overrides

1. **Date of birth source (2026-12-20).** Gemini said the EHR should win. I chose the order, with the EHR and questionnaire as checks that flag a disagreement over a year. Evidence: the EHR has no date of birth, only an age observation, and 19 of 78 patients have none at all; for PT-1027 its age is off by one even where the order and questionnaire agree; US lab rules (CLIA, 42 CFR 493.1241(c)) make the test requisition, our order, the record of the patient's age.

## AI mistakes caught on review

1. **Date of birth conflicts (2026-12-20).** Claude's first pass compared birth years only and reported four conflicting patients. Checking exact age on the EHR's date found a fifth (PT-1027).
2. **"Reject and keep nothing" for unmatched questionnaires (2026-12-20).** Claude called rejecting "the right call" and said nothing is kept. Asked why, it was wrong on the facts: raw objects are never changed, so the questionnaire stays in the bucket, and because derived tables rebuild from the bucket, a late order brings those rows in on the next run. The decision stood; the reasoning changed from "keep nothing" to "the bucket is the holding area."
3. **The rebuild wiped the audit log (2026-12-20).** Claude first put the access log in the identity schema, which "rebuild every derived table" drops. The log isn't derived, and the brief says nobody can edit it. Moved to its own `audit` schema that rebuilds never touch, with a test.
4. **A required test passed for the wrong reason (2026-12-20).** Breaking each protection on purpose showed the truncated-delivery test still passed with landing's completeness check removed, because ingest's own validation also failed the delivery. The test now checks the reason ("samples.csv ... not arrived"), and all three break-it checks are caught.
5. **Code before tests in ingest (2026-12-20).** For step 2 Claude wrote ingest before its tests, against the TDD skill's red-first rule. Compensated by breaking each protection on purpose and confirming its test fails.
6. **A single held-out split for the model's error (2026-12-20).** Claude first recommended locking away 20% of participants as a final exam. Asked for the industry standard, it found that prediction-model guidance (TRIPOD, Steyerberg) calls a single split inefficient and noisy at 400 people and prefers resampling. Switched to nested grouped cross-validation.
7. **Claude's own gaps found by the architecture review (2026-12-20).** Q_A, written in step 2, returned measurements without results although the brief says "with its results"; the 1.5-year rule had been written into two modules; scoring keyed source files by delivery name alone; and Q_B, designed around an index, never used it (the plan showed one lookup per patient). All fixed with tests or a re-measure.
8. **A scale test that measured the wrong thing (2026-12-20).** Claude's first synthetic data gave every patient the same start month, because the "random" month was computed once for all rows, so 50M rows sat in 3 of 24 partitions. Caught by reading the load log; fixed by deriving the month from each patient, and re-measured.
