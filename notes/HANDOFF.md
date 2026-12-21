# Handoff: Helios take-home (written 2026-12-20 22:07 EST)

Read this first in a new session, then `notes/build-plan.md`, `docs/architecture.md`, `GLOSSARY.md`, `docs/adr/`, `notes/small-decisions.md`. The brief is `data/Helios-Founding-Engineer-Take-Home.pdf` (gitignored, present locally) and `data/DATA.md`.

## Who and how

- **Joshua** is doing the Helios founding-engineer take-home. Due 2026-12-22; he wants it finished 2026-12-20. He'll spend an hour with the cofounders changing the repo live, so he must understand and defend every decision. They stress patient-data security and clinic isolation.
- **Working style:** Joshua makes every real decision (offer 2 to 3 options in plain words, a recommendation first, via AskUserQuestion). Claude writes the code. After each build step: a short plain-English walkthrough, 3 quick check questions, then commit and push. He isn't deep in the domain: avoid jargon, explain terms. Keep replies short and end with a one-line bottom line.
- **Always maintain:** `notes/time-log.md` (EST from `date`; add a row when he says start, break, back or stop), `notes/ai-overrides.md` (every AI suggestion rejected or corrected, including Claude's own caught mistakes), `notes/small-decisions.md`, and ADRs in `docs/adr/` only for hard-to-reverse, surprising trade-offs.
- **Use Matt Pocock skills** where they fit: tdd (agree the seams with Joshua first, red before green; where code came first, break each protection on purpose and confirm its test fails), research (Postgres benchmarks for DESIGN.md), prototype (compare age-v2 candidates), grilling (after steps and at the end), code-review (step 6), domain-modeling (glossary terms as they appear).
- **Commits:** commit and push to `main` after each step; end messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Repo is private: github.com/joshuaan7/helios-takehome.

## Environment

- Repo: `C:/Users/joshu/helios-takehome`. Windows; use the Bash tool. Docker CLI isn't on PATH in this VS Code session: `export PATH="/c/Users/joshu/AppData/Local/Programs/DockerDesktop/resources/bin:$PATH"`.
- Services: `docker compose up -d postgres s3` (Postgres 17 on 5432, moto on 5000). If containers were stopped, start them. If S3 setup errors with an invalid token, `docker compose restart s3`.
- Tests: `python -m pytest -q tests/` (22 pass, ~40s). Host Python 3.11 has all requirements.
- Run: `HELIOS_LAND_GAP=0 HELIOS_QUIET_SECONDS=2 python -m helios pipeline` (fast), `python -m helios status`, `python -m helios rebuild`. `docker compose up --build` is the one documented command (currently runs the pipeline and exits; from step 4 it should stay up serving the API).
- Scratch scripts from the first analysis are in the old session's scratchpad (not needed).

## Done (steps 0 to 2)

- **Step 0:** compose with Postgres + moto (MinIO no longer publishes images; moto enforces real IAM policies). One S3 key per party: admin, fixture (runs land.py), lab (PutObject under LAB-01/ only), pipeline (read all, write none), research (read research bucket only). Schemas: identity, assay, results, audit; DB users helios_ingest, helios_model, helios_api (model and api have no access to identity or audit).
- **Step 1 (landing, `helios/landing.py`):** complete = newest manifest + every listed file with matching size and SHA-256 (S3 base64 vs manifest hex). Pins the first matching version of each file. Quiet period 2h (env `HELIOS_QUIET_SECONDS` in demo) fails an incomplete delivery; fingerprint mismatch fails at once; failed isn't final; ingest rejection (`DeliveryRejected`) fails once, never retried for the same files; `DeliveryNotReady` keeps waiting. `deliveries()`, `pinned()`, `status` command.
- **Step 2 (ingest/storage/protection):** `ingest.py` (validates; one row per well/analyte/unit; blank_reason below_llod or failed_well; above_ulod; saturated = SIG ≥ 95% of sig_max_4pl; COPY ~145k rows/s), `clinic_ingest.py` (Secret-wrapped identity to the vault; unmatched questionnaires listed by reference only; EHR from another clinic skipped), `vault.py` (store/read/age_at_draw, ADR 0001), `keys.py` (per-patient AES-GCM key wrapped by a local master key standing in for KMS), `secret.py`, `queries.py` (Q_A ~10ms p95, Q_B ~2ms p95 today). `measurement` partitioned by run month (Joshua's choice). Audit log in `audit` schema, append-only, survives rebuilds.
- Verified against independent counts: D1 1,246 above ULOD, 635 saturated, 41.3% pgML blank in passing wells; PT-1009 D2 failed well; age unconfirmed exactly PT-1000/1003/1004/1007; 120 draws, 75 patients.
- Required tests 1 to 3 written and each proven by mutation. Test 4 (clinic isolation) is step 4.

## Next: step 3, the age model (brief budget 90 min)

Facts from the first analysis (quick throwaway model, to be redone properly):
- Cohort: `research/cohort_results.csv`, 834 draws, 400 participants (1 to 3 draws each), ages 25 to 80, all LOT-A, 10 plates T01 to T10, pgML 41% blank. Read it with the **research** S3 key only.
- ElasticNet on arcsinh(SIG), standardized: MAE ~3.2 y on a participant-grouped split vs ~1.8 y on a leaky row split. This contrast is the honest-validation story. Blank-pgML rate correlates -0.58 with age (blanks are informative), so SIG (always present) is the input; show that evidence.
- Reference materials (16 per plate, `RM-LOT7-xx`): predicted age vs D1 is about +6.1 y on **P2-A**, -0.4 y on P2-B, ~0 on D1 and D3 plates. Of 45 repeat patients, 25 show raw gap change ≥ 3 y: 22 via P2-A (not comparable), 3 via P2-B (the three real changes). **PT-1014** (P1-A to P2-B) changed; **PT-1026** (P1-B to P2-A) not comparable. Deliverable: both report payloads from age-v1 pasted in the README.

To build (see brief Step 3): `results` schema (insert only, never updated; each result records model version, cohort version, and input source objects; a result with no inputs is impossible), age-v1 with an 80% interval justified on held-out data, gap percentile against a frozen cohort version, comparability per plate from reference materials (1.5 y rule; change counts only if gap moves ≥ 3 y between comparable draws), low confidence for hemolysed or slow-transit samples (PT-1046 D1, PT-1102 D2: 4 days transit, hemolysis 0.85) and for plates > 1.5 y from D1, "not measurable" for PT-1009's failed well. Then age-v2 (one defensible change, chosen by Joshua with the prototype skill) and a timed backfill that never touches v1. Decision for Joshua: what v2 changes.

Then step 4 (API, test 4, RLS keyed on clinic, same 404 for "not yours" and "doesn't exist", units and cohort versions on every number), step 5 (README, DESIGN.md: consider measuring Q_A/Q_B at 50M synthetic rows as the basis for p95), step 6 (code-review, grilling, mock interview on deletion requests, migrations under load, the lab's bucket).

## Open items to mention in the README

Manifest signing as an ask of the lab; alerting on a failed delivery; the database-admin gap (closed by a KMS key policy in AWS); bounce-to-sender for unmatched questionnaires in production; HealthLake as the production identity store; DATA.md's MinIO image no longer exists.
