# Where I overrode AI tools

Feeds the README's "how I used AI tools" section. One entry per time an AI suggestion was rejected or corrected, with the evidence.

## Overrides

1. **Date of birth source (2026-12-20).** Gemini said the EHR should win. I chose the order, with the EHR and questionnaire as checks that flag a disagreement over a year. Evidence: the EHR has no date of birth, only an age observation, and 19 of 78 patients have none at all; for PT-1027 its age is off by one even where the order and questionnaire agree; US lab rules (CLIA, 42 CFR 493.1241(c)) make the test requisition, our order, the record of the patient's age.

## AI mistakes caught on review

1. **Date of birth conflicts (2026-12-20).** Claude's first pass compared birth years only and reported four conflicting patients. Checking exact age on the EHR's date found a fifth (PT-1027).
