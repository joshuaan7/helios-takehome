"""The product rules, in one place. Scoring and the report both read them from here.

  - Two draws are comparable only when their plates' reference materials read within
    COMPARABLE_WITHIN_YEARS of each other; the same test against the baseline delivery (D1)
    marks a single result low confidence, since the model trained on that reagent lot.
  - Between comparable draws, an age-gap change under CHANGE_AT_LEAST_YEARS is no change.
  - Slow transit or a hemolysed sample makes a result low confidence. These two limits are our
    placeholders until the lab gives its specimen acceptance rules (CLIA 42 CFR 493.1242(a)).
"""
LIVE_MODEL = "age-v1"            # what clinics see, and what every newly landed draw is scored with

COMPARABLE_WITHIN_YEARS = 1.5
CHANGE_AT_LEAST_YEARS = 3.0
MAX_TRANSIT_HOURS = 48
MAX_HEMOLYSIS_INDEX = 0.5
MIN_REFERENCE_MATERIALS = 8      # of 16, for a plate offset to mean anything
