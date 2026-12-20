# Build plan

Order follows the brief. After each step: a 5 to 10 minute walkthrough for Joshua, then commit and push. Budgets are the brief's; ours run longer because Joshua learns each piece well enough to defend it.

| # | Step | Brief's budget | What gets built | Done when | Joshua decides |
|---|---|---|---|---|---|
| 0 | Scaffold | (not budgeted) | Docker Compose with MinIO + Postgres, schemas and database users, `python -m helios demo` skeleton | `demo` starts both services and connects as each user | Nothing new |
| 1 | Landing zone | 30 min | `sweep()`: completeness rule, pinned object versions, deadline, failed-deliveries table, a watcher loop | D1 lands once despite two copies, D2 lands, D3 fails with "samples.csv declared, never arrived" | The deadline for an incomplete delivery |
| 2 | Ingest, store, protect | 75 min | Measurement tables with the impossible made impossible, blank reasons, the two flags, clinic ingest, identity store with encryption and audit log, the redacting wrapper, row-level security, write-rate and query timings | Tests 1 to 3 pass (TDD skill); throughput measured | Partitioning for 600M rows a year; the index for each query |
| 3 | Age model | 90 min | age-v1 with a participant-grouped split, blank-handling evidence, 80% interval, frozen cohort percentiles, comparability from reference materials, results that never change, age-v2 and a timed backfill | The 3 real changes reported, the P2-A look-alikes "can't compare", PT-1014 changed, PT-1026 not comparable | What age-v2 changes |
| 4 | API | 20 min | Two GETs, clinic key, one 404 for "not yours" and "doesn't exist", units and cohort versions on every number | Test 4 passes; both payloads fetched | Payload shape |
| 5 | Write-up | 25 min | README (approach, how to run, error and split, cuts, AI use from `notes/ai-overrides.md`, three notes), DESIGN.md (two answers), PT-1014 and PT-1026 payloads | A clean clone runs with one command | Final wording |
| 6 | Review and rehearsal | (not budgeted) | Code-review skill, grilling skill, a mock interview on deletion requests, migrations under load and the lab's bucket | Joshua can answer every "why" | Fixes from review |

## Cut order if time runs short

The brief's four non-negotiables (integrity, domain handling, ML judgment, security) are never cut. Cut first, and document: polish in the API, the watcher loop (a single sweep command stays), and audit-log hash chaining.

## Skills along the way

- **tdd** in steps 1 to 4: each required test written first and seen failing.
- **research** in steps 2 and 3: published Postgres benchmarks as the basis for DESIGN.md's p95 latency predictions.
- **prototype** in step 3: compare two or three candidate age-v2 changes before choosing one.
- **grilling**: five questions after each step, and the full session in step 6.
- **domain-modeling** throughout, **diagnosing-bugs** if needed, **code-review** in step 6.
