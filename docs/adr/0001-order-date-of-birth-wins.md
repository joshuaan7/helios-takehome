# The order's date of birth wins; the others only flag

Three sources give a patient's age and they disagree for five patients. We take the date of birth from the clinic's order, and when the questionnaire or the EHR disagrees with it by more than a year, the result carries "age unconfirmed" so the clinician confirms the age with the patient. The order is complete (every patient has one), exact (a full date), and the record a clinical lab's rules make authoritative for a patient's age (CLIA, 42 CFR 493.1241(c), the test requisition). It is also where a patient's clinic comes from, so identity has one source.

## Considered options

- **EHR wins.** It usually holds the best-verified date of birth, but Helios receives only an age observation, not the date: 19 of 78 patients have none, and for PT-1027 it is off by a year even where the order and questionnaire agree.
- **Majority vote.** It cannot settle PT-1000, where all three disagree, and it needs a tiebreak rule anyway.
- **The questionnaire.** It is self-typed; all four conflicts keep the month and day and change only the year, which looks like typing errors.
- **Whichever date best fits the protein age.** Rejected outright: it uses the prediction to choose the value the prediction is judged against.

## Consequences

PT-1003 is the case this rule gets wrong (the questionnaire and EHR agree against the order), and the flag is what catches it. The rule lives in one function; nothing else computes age.
