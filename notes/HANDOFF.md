# Handoff: Helios take-home (updated 2026-12-20 23:50 EST, after steps 0 to 5)

Read this first in a new session, then `notes/small-decisions.md` (27 decisions, each with its why), `docs/architecture.md`, `GLOSSARY.md`, `docs/adr/`, `notes/ai-overrides.md`. The brief is `data/Helios-Founding-Engineer-Take-Home.pdf` (gitignored, present locally) and `data/DATA.md`.

## Who and how

- **Joshua** is doing the Helios founding-engineer take-home. Due 2026-12-22; he wants it finished 2026-12-20. He'll spend an hour with the cofounders changing the repo live, so he must understand and defend every decision. They stress patient-data security and clinic isolation.
- **Working style:** Joshua makes every real decision (2 to 3 options in plain words, a recommendation first, via AskUserQuestion). **He asks "what's the industry standard?"**: lead each option with the standard practice and a source (it changed one recommendation: see ai-overrides #6). Claude writes the code. After each step: a short plain-English walkthrough, 3 quick check questions, then commit and push. He isn't deep in the domain: avoid jargon, explain terms, and when he asks for something simpler, answer in a sentence or two with the actual numbers in a small table.
- **Always maintain:** `notes/time-log.md` (EST from `date`; add a row when he says start, break, back or stop), `notes/ai-overrides.md` (every AI suggestion rejected or corrected, including Claude's own caught mistakes), `notes/small-decisions.md`, ADRs in `docs/adr/` only for hard-to-reverse, surprising trade-offs.
- **Matt Pocock skills** used so far: tdd (seams agreed first, red before green, each protection broken on purpose to confirm its test fails), prototype (v2 candidates), codebase-design (architecture review), research-style web checks for standards. Still to use: **code-review** and **grilling** in step 6.
- **Commits:** commit and push to `main` after each step; end messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Private repo: github.com/joshuaan7/helios-takehome.

## Environment

- Repo `C:/Users/joshu/helios-takehome`. Windows; use the Bash tool. Docker CLI isn't on PATH in VS Code: `export PATH="/c/Users/joshu/AppData/Local/Programs/DockerDesktop/resources/bin:$PATH"`.
- Services: `docker compose up -d postgres s3` (Postgres 17 on 5432, moto on 5000). If S3 setup errors with an invalid token: `docker compose restart s3`. Stop the `app` container when not demoing (it holds port 8000).
- Tests: `python -m pytest -q tests/` (42 pass, ~72 s). They wipe buckets and database; rerun the pipeline afterwards if you need data.
- Commands (`python -m helios <cmd>`): `demo` (everything, then serves the API; what `docker compose up --build` runs, verified), `pipeline` (fast with `HELIOS_LAND_GAP=0 HELIOS_QUIET_SECONDS=2`), `status`, `rebuild`, `train <v>` (refuses to overwrite), `backfill <v>`, `serve`, `payloads` (writes `docs/payloads/` through the API). Clinic keys: `.state/clinic-keys.json`; PT-1014 is C-014's, PT-1026 is C-031's.
- `python scripts/scale_test.py`: builds a separate `helios_scale` database with 50M rows and times Q_A/Q_B (~3 min; drop the database afterwards, it is ~7 GB).

## Where things stand

| Step | State | Key facts |
|---|---|---|
| 0 Scaffold | done | Compose with Postgres + moto (MinIO no longer publishes images). One S3 key per party with real IAM policies; lab can only PutObject under `LAB-01/`. DB users ingest, model, api; model and api can't reach identity. |
| 1 Landing | done | Complete = newest manifest + every file matching size and SHA-256; pinned versions; quiet period fails an incomplete delivery; D3 fails "samples.csv not arrived". |
| 2 Ingest/protect | done | One row per well/analyte/unit, blank reasons, above-ULOD and saturated flags, measurement partitioned by run month, COPY ~145k rows/s. Identity encrypted per patient (local key service standing in for KMS), one audited door, append-only audit log. Required tests 1 to 3. |
| 3 Age model | done | ElasticNet on arcsinh(SIG). **Nested grouped CV MAE 2.86 y** (folds 2.63 to 3.28); leaky row split would say 1.73 y. Blank evidence: SIG 2.87 vs pgML fills 3.24 to 4.30. **80% split-conformal interval covers 81%** (71% at ages 70-80). Frozen `models/age-v1.json`, `age-v2.json` (v2 = age-bias correction, same error, gap-age r -0.44 to -0.02, moves ages up to 3.4 y). Plate offsets P1-A +0.09, P1-B -0.09, **P2-A +6.08**, P2-B -0.29. Changes: exactly **PT-1014, PT-1020, PT-1043**; PT-1026 not comparable. Results never change (triggers, even for the owner); no result without inputs (deferred check). v2 backfill 120 results in 0.24 s. Prototype on branch `prototype/age-v2-candidates`. |
| 4 API | done | `GET /patients/{ref}/report[?model=]`, `GET /results/{id}` with provenance. `X-Clinic-Key` header; RLS tied to the key (`api.clinic()`), so a query with no clinic filter sees one clinic and an ID can't be claimed. Same 404 byte for byte. Required test 4 plus two. |
| Review | done | codebase-design + 50M-row measurement; six fixes (small-decisions #26). **At 50M rows: Q_A p95 29 ms, Q_B p95 9.5 ms** (was 76), load ~500k rows/s, `docs/scale-test-50M.txt`. |
| 5 Write-up | done | README.md (approach, run, error and split, database layout, three notes, cuts, AI use, both payloads pasted) and DESIGN.md (Q1 freeze issued results + switch with notice; Q2 measured 29 / 9.5 ms, 100 ms trigger, Q_B crosses it in about a year). Decisions 28, 29; ai-overrides 9. |
| **6 Review and rehearsal** | **next** | code-review skill; grilling; mock interview on deletion requests, migrations under load, locking down the lab's bucket. |

## Done: step 5, the write-up (kept for reference)

Written for the Helios cofounders. Joshua decides the final wording and the DESIGN.md answers.

**README.md** must cover, with where the material is:
- Approach: `docs/architecture.md` (flow diagram, modules, identity wall, clinic isolation).
- How to run: `docker compose up --build`, then curl with a key from `.state/clinic-keys.json`; tests; the commands above.
- Held-out error and the split: step 3 row above; `models/age-v1.json` → `validation` has every number (nested CV folds, by age band, leaky contrast, blank evidence).
- What was cut, and why (brief: an undocumented gap scores as a failure): no re-run policy beyond "first passing well" (D3 never landed); comparisons only between consecutive draws; QC limits are placeholders; no manifest signing; no alerting; local key service, not KMS; identity store is a schema standing in for HealthLake (ADR 0003); no audit-log hash chaining; watcher is a polling sweep (no S3 events); API has no rate limiting or OAuth.
- How AI tools were used, with overrides: `notes/ai-overrides.md` (8 entries).
- Three notes: (1) data protection: what we defended against, how, what to add before real data (architecture.md + small-decisions 1, 8, 11, 21, 22 + the database-admin gap closed by a KMS key policy); (2) date of birth: ADR 0001 (order wins; questionnaire/EHR disagreeing by over a year flags "age unconfirmed"; CLIA 42 CFR 493.1241(c)); (3) landing: small-decisions 6, 7, 12 + asks of the lab (manifest signing, a completion marker, their specimen acceptance limits for transit and hemolysis) and what we do if they say no.
- Paste `docs/payloads/PT-1014.report.age-v1.json` (change) and `PT-1026.report.age-v1.json` (not comparable). Regenerate first with `python -m helios payloads` after a pipeline run (result IDs are stable).

**DESIGN.md**, about 150 words each:
1. Shipping a model version: real case, v2 moves ages up to 3.4 y. Draft position: never recompute or replace an issued result (it's a record; CLIA 42 CFR 493.1291(k) keeps originals even for corrections); v2 goes live for new draws from a switch date; v2 re-reads of old draws available alongside, labelled; trajectories never mix versions; tell clinics before the switch. Joshua decides.
2. Scale: measured, not estimated (small-decisions #27): Q_A p95 29 ms, Q_B p95 9.5 ms at 50M rows on container defaults. What to measure next and what would change the layout (e.g., Q_B grows with patients at draw N; if p95 passes a set budget, a per-analyte summary table or columnar store for analytics; partition pruning holding as months accumulate; write rate vs 600M rows a year ≈ 20 rows/s average).

## Open items to mention in the README

Manifest signing as an ask of the lab; alerting on a failed delivery; the database-admin gap (closed by a KMS key policy in AWS); bounce-to-sender for unmatched questionnaires in production; HealthLake as the production identity store; DATA.md's MinIO image no longer exists; QC limits 48 h / 0.5 are placeholders pending the lab's spec.
