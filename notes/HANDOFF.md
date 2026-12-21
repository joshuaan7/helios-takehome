# Handoff: Helios take-home (updated 2026-12-20 after step 3)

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
- Tests: `python -m pytest -q tests/` (36 pass, ~50s). Host Python 3.11 has all requirements.
- Run: `HELIOS_LAND_GAP=0 HELIOS_QUIET_SECONDS=2 python -m helios pipeline` (fast), `python -m helios status`, `python -m helios rebuild`. `docker compose up --build` is the one documented command (currently runs the pipeline and exits; from step 4 it should stay up serving the API).
- Scratch scripts from the first analysis are in the old session's scratchpad (not needed).

## Done (steps 0 to 2)

- **Step 0:** compose with Postgres + moto (MinIO no longer publishes images; moto enforces real IAM policies). One S3 key per party: admin, fixture (runs land.py), lab (PutObject under LAB-01/ only), pipeline (read all, write none), research (read research bucket only). Schemas: identity, assay, results, audit; DB users helios_ingest, helios_model, helios_api (model and api have no access to identity or audit).
- **Step 1 (landing, `helios/landing.py`):** complete = newest manifest + every listed file with matching size and SHA-256 (S3 base64 vs manifest hex). Pins the first matching version of each file. Quiet period 2h (env `HELIOS_QUIET_SECONDS` in demo) fails an incomplete delivery; fingerprint mismatch fails at once; failed isn't final; ingest rejection (`DeliveryRejected`) fails once, never retried for the same files; `DeliveryNotReady` keeps waiting. `deliveries()`, `pinned()`, `status` command.
- **Step 2 (ingest/storage/protection):** `ingest.py` (validates; one row per well/analyte/unit; blank_reason below_llod or failed_well; above_ulod; saturated = SIG ≥ 95% of sig_max_4pl; COPY ~145k rows/s), `clinic_ingest.py` (Secret-wrapped identity to the vault; unmatched questionnaires listed by reference only; EHR from another clinic skipped), `vault.py` (store/read/age_at_draw, ADR 0001), `keys.py` (per-patient AES-GCM key wrapped by a local master key standing in for KMS), `secret.py`, `queries.py` (Q_A ~10ms p95, Q_B ~2ms p95 today). `measurement` partitioned by run month (Joshua's choice). Audit log in `audit` schema, append-only, survives rebuilds.
- Verified against independent counts: D1 1,246 above ULOD, 635 saturated, 41.3% pgML blank in passing wells; PT-1009 D2 failed well; age unconfirmed exactly PT-1000/1003/1004/1007; 120 draws, 75 patients.
- Required tests 1 to 3 written and each proven by mutation. Test 4 (clinic isolation) is step 4.

## Done: step 3 (age model), 2026-12-20 22:11 to ~22:42

- `helios/model.py`: ElasticNet on arcsinh(SIG), standardized; alpha picked by grouped CV from [0.25, 0.5, 1, 2] (1.0 wins). **Nested grouped CV (5x5): MAE 2.86 y, folds 2.63 to 3.28; 80% split-conformal interval covers 81%** (71% at ages 70-80, v1's weak spot). Leaky row split at alpha 0.05 says 1.73 y vs 3.47 y honest. Blank evidence: SIG 2.87, pgML LLOD/2 fill 3.24, fill 1 pg/mL 3.49, never-blank analytes only 4.30; blank rate vs age r = -0.58. All in `models/age-v1.json` under `validation`.
- `models/age-v1.json`, `models/age-v2.json`: frozen, trained at ddf499c, `models/** binary` in .gitattributes; `train` refuses to overwrite. Recipes in `model.VERSIONS`. v2 = age-bias correction (de Lange & Cole 2020): same 2.86 y, gap-age correlation -0.44 to -0.02, moves patients up to 3.4 y.
- `helios/scoring.py` (`score(conn, version)`), `helios/report.py` (`patient_report`, `compare`), `db/40_results.sql` (results.model, plate_offset, result, result_input; never-change triggers even for the owner; deferred check that every result has inputs). Result IDs are fingerprints of content, so `rebuild` reproduces all 240 results exactly (checked by hash).
- Plate offsets (v1): P1-A +0.09, P1-B -0.09, P2-A +6.08, P2-B -0.29. Changes: exactly PT-1014 (+6.3 y, offset diff 0.38), PT-1020, PT-1043; PT-1026 not comparable (6.17 y apart). Low confidence: 30 P2-A results + PT-1046 (P1-B) + PT-1102 (P2-B). Backfill v2: 120 results in ~0.57 s.
- Tests: `tests/test_results.py` (5 agreed; each mutation-checked). 36 pass in ~50 s.
- Prototype of the v2 candidates is on branch `prototype/age-v2-candidates` (not main).
- Decisions 14 to 20 in small-decisions.md; override 6 in ai-overrides.md.
- Commands: `python -m helios train <v>`, `python -m helios backfill <v>`; `pipeline`/`demo` score age-v1 as deliveries land, then backfill age-v2. `status` shows result counts.

## Next: step 4, the API (brief budget 20 min)

Two GETs (patient report, single result with provenance back to source objects via results.result_input -> assay.source_object, plus draw.age_sources and the model's cohort object), clinic key in a header, RLS keyed on clinic on patient-scoped tables (assay.draw, assay.sample?, results.result have clinic_id or reach it), same 404 for "not yours" and "doesn't exist", test 4. Joshua decides payload shape: `report.patient_report` is the draft (verdict + both plate offsets + difference; age_gap_change is null when not comparable). Then regenerate the PT-1014 and PT-1026 age-v1 payloads for the README. DESIGN.md Q1 has a real case: v2 moves ages up to 3.4 y.

## Open items to mention in the README

Manifest signing as an ask of the lab; alerting on a failed delivery; the database-admin gap (closed by a KMS key policy in AWS); bounce-to-sender for unmatched questionnaires in production; HealthLake as the production identity store; DATA.md's MinIO image no longer exists.
