# Small decisions

Decisions too easy to reverse for an ADR, kept so they reach the README. Big ones live in `docs/adr/`.

1. **Questionnaires with no order are rejected and nothing is kept (2026-12-20).** PT-1300 and PT-1301 filled in questionnaires but no clinic ordered for them. We store none of their identifying details and log only the count of rejected rows. Holding sensitive data on people no clinic is accountable for is pure risk; if a late order shows up, the clinic can resend the questionnaire.
2. **A failed well still gets a result (2026-12-20).** PT-1009's D2 draw gets a result with a stable ID and the status "not measurable", and no age. It shows in the trajectory, so the clinic sees the draw happened and why there is no number.
