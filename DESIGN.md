# Design questions

## 1. Shipping a model version

Neither alone: **freeze what was issued, and switch with notice.**

An issued result is a record a clinician has discussed with a patient, so it never changes: the database refuses updates, even from its owner, and lab rules keep the original even when a report is corrected (CLIA, 42 CFR 493.1291(k)). Recomputing would silently rewrite those conversations.

Clinics get notice first: the date, what changed (v1 read the young older and the old younger; v2 removes that pull), and that ages move by up to 3.4 years. A dashboard can preview v2 with `?model=age-v2`.

On the date, the live model (`rules.LIVE_MODEL`) becomes v2. New draws get v2 results, and the backfill has already given every old draw its own v2 result. **What the clinic sees:** each trajectory in one model only, so the switch can't look like a patient aging three years; every point names its model; a dated "model updated" note (not built yet); the v1 originals still fetchable by their IDs.

## 2. Scale, with numbers

**Prediction: p95 about 30 ms for Q_A and 10 ms for Q_B at 50 million rows.** Measured, not estimated: `scripts/scale_test.py` builds this layout (8,334 synthetic patients x 3 draws x 2,000 measurements, 24 monthly partitions, Postgres 17 defaults with 128 MB of cache: pessimistic) and times 200 random runs: **Q_A 29 ms, Q_B 9.5 ms** (plans in `docs/scale-test-50M.txt`).

At full scale, 50M rows is about one month. **Q_A** stays flat: it reads one patient's rows by primary key and skips months without their draws. **Q_B** grows: it reads the analyte for every sample ever measured, then keeps draw N, so after a year (12 times the test's samples) roughly 110 ms if time tracks rows.

**I'd measure** Q_B against total samples, Q_A's planning time past 100 partitions, and both during a bulk load. **Trigger:** p95 above 100 ms, where a response stops feeling instant (Google's RAIL guideline). Then Q_B gets a per-analyte summary by draw number, updated at ingest; Q_A gets yearly partitions.
