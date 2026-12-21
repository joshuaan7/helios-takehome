# Helios take-home: from a lab drop to a biological age a clinic can trust

A thin slice from the lab's bucket to a clinic's API. Deliveries land on their own, are checked complete, are stored once, are scored by a frozen age model, and are served to the clinic that ordered them and to no one else.

**Time spent:** about 4.5 hours of work, including a final code review and rehearsal. [notes/time-log.md](notes/time-log.md) logs 6.5 hours from start to stop, which includes breaks I didn't log separately.

## Run it

```
docker compose up --build
```

That one command starts Postgres 17 and an S3 stand-in, runs the data's own `land.py`, picks up the deliveries, scores every draw with age-v1, runs the age-v2 backfill, and serves the API on port 8000. It trains nothing: both models are the frozen files in `models/`, so every run scores with exactly the same model (`python -m helios train` makes a new version). It needs no cloud account.

### What to look at

When the log says `clinic API on http://localhost:8000` (about 2 minutes after the first build), try these in a second terminal. They need only Docker and curl. Each clinic's key is in `.state/clinic-keys.json`; this reads one:

```
key() { grep -o "\"$1\": *\"[^\"]*\"" .state/clinic-keys.json | cut -d'"' -f4; }
```

| # | Command | What it shows |
|---|---|---|
| 1 | `docker compose exec app python -m helios status` | Every delivery and why any failed: **D3 failed, "samples.csv declared in the manifest, not arrived"**; required test 2 checks it left zero rows. Two questionnaires wait for an order |
| 2 | `curl -H "X-Clinic-Key: $(key C-014)" localhost:8000/patients/PT-1014/report` | **A real change.** Under `comparisons`: verdict `change`, plate offsets 0.09 and -0.29 years, the gap moved 6.3 years |
| 3 | `curl -H "X-Clinic-Key: $(key C-031)" localhost:8000/patients/PT-1026/report` | **A look-alike that isn't biology.** Verdict `not_comparable`: draw 2's plate (P2-A) reads 6.08 years off, so `age_gap_change` is `null` and there is no number to draw a trend line from |
| 4 | `curl -i -H "X-Clinic-Key: $(key C-014)" localhost:8000/patients/PT-1026/report` and the same for `PT-9999` | **Clinics can't see each other.** Another clinic's patient and a made-up one get the same 404, byte for byte. With no key: 401 |
| 5 | `curl -H "X-Clinic-Key: $(key C-014)" localhost:8000/results/res_8dd17ac3c58bc689bcffb29e` | **One result and where it came from.** `provenance`: the model file's fingerprint, the cohort version, every source object's S3 version and SHA-256, the clinic file versions the age came from, the rules and a fingerprint of the scoring code |
| 6 | `curl -H "X-Clinic-Key: $(key C-014)" "localhost:8000/patients/PT-1014/report?model=age-v2"` | **v2 beside v1.** Same draws, its own result IDs; every v1 result unchanged |
| 7 | `docker compose exec app python -m helios check` | **Who can reach what.** The model and API database users get "permission denied" on identity data |

Opening `http://localhost:8000/` in a browser gives 404 on purpose: there is no UI, every request needs a clinic key in a header, and the API's self-describing docs page is turned off. On Windows PowerShell, type `curl.exe` (plain `curl` is a different command) and read a key with `(Get-Content .state/clinic-keys.json | ConvertFrom-Json).'C-014'`.

On the host (Python 3.11, `pip install -r requirements.txt`, with `docker compose up -d postgres s3`):

| Command | What it does |
|---|---|
| `python -m pytest -q tests/` | 50 tests, about 85 s. They wipe the buckets and the database |
| `python -m helios pipeline` | Set up, land and ingest, then stop. Fast: `HELIOS_LAND_GAP=0 HELIOS_QUIET_SECONDS=2` |
| `python -m helios status` | Every delivery and why any failed: where a person looks first |
| `python -m helios rebuild` | Drop every derived table and rebuild it from the buckets |
| `python -m helios train age-v3` | Train a version into `models/age-v3.json`; refuses to overwrite one |
| `python -m helios backfill age-v2` | Give every draw a v2 result, timed; never touches another version |
| `python -m helios check` | Show what each database user can and cannot reach |
| `python scripts/scale_test.py` | Build a separate 50M-row database and time Q_A and Q_B (about 3 min, about 7 GB) |

## Approach

Python, Postgres and an S3 stand-in, nothing else. Postgres because the exercise centres on the database: partitioning, constraints, row-level security, triggers and per-user grants let the database itself make things impossible, instead of the code promising to be careful. The S3 stand-in is moto, not MinIO: MinIO no longer publishes images, and moto enforces real AWS IAM policies, so the lab's write-only policy is the JSON production would use and a test proves it.

The map of modules, the identity wall and clinic isolation are in [docs/architecture.md](docs/architecture.md); terms in [GLOSSARY.md](GLOSSARY.md); hard-to-reverse choices in [docs/adr/](docs/adr/); 35 smaller choices, each with its reason, in [notes/small-decisions.md](notes/small-decisions.md). In short:

1. **Landing** sweeps the lab's bucket, decides when a delivery is complete (note 3 below), pins the exact object version of every file, and hands it to ingest once.
2. **Ingest** lands a delivery in one transaction or not at all. The 2,007-column file becomes one row per well, analyte and unit. **pgML is canonical** (what a clinic reads, with its limits); **SIG is kept beside it**, because it is present in every passing well, tells "below the limit" from "not measured", and is the model's input. A blank pgML carries its reason (`below_llod` or `failed_well`), and the database refuses a blank without one. Values above the ULOD and SIG within 5% of `sig_max_4pl` are flagged. Clinic files are split: identifying details go encrypted into the identity store, everything else into the registry.
3. **The age model** is trained from the research cohort, frozen into `models/<version>.json`, and predicts with plain arithmetic on stored numbers, so a library upgrade can't change an old version's results. Each result also stores the rule values it was scored under and a fingerprint of the scoring code, so it can be reproduced after either changes; the rule values are part of its ID.
4. **Scoring** gives every draw a result per model version and never touches an existing one. Plate effects are measured from the 16 reference materials, never corrected: a plate's offset is the median of each material's predicted age on that plate minus on the D1 plates (P1-A +0.09, P1-B -0.09, **P2-A +6.08**, P2-B -0.29 years). Comparing two draws needs their offsets within 1.5 years, and a change needs at least 3 years of gap movement. Result: exactly **PT-1014, PT-1020 and PT-1043** change; PT-1026's 6.4-year jump is the P2-A plate, reported as "can't compare". A result is **low confidence** for slow transit, hemolysis, a plate reading over 1.5 years from D1, or a saturated SIG among the model's inputs (the brief: near the ceiling a value is "compressed and unreliable"). Today no result trips the last one: all 20 analytes that ever saturate get zero weight in the model.
5. **The API** serves a patient's report and any single result with its provenance. The product rules live in one file, [helios/rules.py](helios/rules.py).

### The database: layout, the impossible, and write speed

**Layout.** `assay.measurement` holds one row per sample, analyte and unit with compact keys (int sample, smallint analyte, enum unit), partitioned by month of the lab run. Two indexes, one per query:

- **Q_A** (one patient's history with its results) uses the primary key `(sample_key, analyte_key, unit, run_month)`: a patient has a few samples, and each sample's rows sit together. Each sample carries its run month, so Postgres skips every month the patient has no draws in.
- **Q_B** (one analyte across every patient at draw N, with one patient's value and percentile) uses `measurement_by_analyte (analyte_key, unit, sample_key) INCLUDE (value)`: one index-only sweep of that analyte's slice, joined to draws by their stored draw number, ranked with `percent_rank()`.

**Impossible, and where:**

| Must be impossible | Enforced by |
|---|---|
| Two rows for one sample, analyte and unit | The primary key. It must include the partition column, so a foreign key ties each sample to one month, keeping the rule airtight across partitions |
| A result with no record of its inputs | A deferred constraint trigger (`result_has_inputs`): a result whose transaction commits without rows in `result_input`, each pointing at a pinned object version, is rejected |
| A measurement for a sample nobody registered | Foreign key from `measurement (sample_key, run_month)` to `sample` |
| A result changing after it's issued | Triggers refuse UPDATE, DELETE and TRUNCATE on results, even for the table's owner |
| A blank with no reason | A CHECK constraint |

**Write speed.** Ingest's bulk load (the COPY step, timed on its own) runs at about **150,000 rows/s** on a laptop, and a whole delivery of 184,000 rows, parsing included, lands in about 2 seconds; the 50M-row test loads at about **500,000 rows/s** with both indexes live. At 100,000 patients x 2,000 measurements x 3 draws a year, 600M rows a year is about **20 rows/s on average**. Deliveries arrive in bursts, but a whole year's rows would load in under an hour at the measured rate, so writes are not the constraint; reads as the table grows are (DESIGN.md).

## The model and its held-out error

**Held-out mean absolute error: 2.86 years** (across the five folds, 2.63 to 3.28).

**The split:** nested cross-validation grouped by participant, 5 outer folds by 5 inner. Each participant's one to three draws stay on the same side, so the error is measured on people the model never saw; the inner loop picks the settings, so the outer error isn't flattered by tuning. With 400 people, guidance on prediction models (TRIPOD; Steyerberg et al. 2001) prefers resampling to one held-out split, which would rest on 80 people. Splitting by row instead reports as little as **1.73 years** (3.47 by participant with the same settings): the model recognises a person's other draws. Every number is in `models/age-v1.json` under `validation`.

**Model:** ElasticNet on arcsinh(SIG), 58 analytes kept. Sophistication was not the goal; honest validation was.

**Blank pgML, with the evidence.** 41% of pgML cells are blank, and a draw's blank rate correlates with age (-0.58), so how blanks are filled is something the model learns. Using SIG, present in every passing well, needs no invented values and does best:

| Treatment of a blank | Held-out error |
|---|---|
| **SIG for every analyte (chosen)** | **2.87 y** |
| pgML, blank filled with half the lower limit | 3.24 y |
| pgML, blank filled with 1 pg/mL | 3.49 y |
| pgML, only the 444 analytes never blank | 4.30 y |

**The 80% interval** is split conformal: the 10th to 90th percentile of errors on held-out people (Lei et al. 2018), which assumes nothing about the error's shape. It covers **81%** of held-out draws, but only **71% at ages 70 to 80**, stated in every model file rather than hidden.

**Percentiles** rank a gap against the cohort's 834 held-out gaps, stored in the model file with the cohort's version, so a percentile can't drift: a bigger cohort is a new cohort version, used only by a new model version.

**age-v2** changes one thing: it corrects v1's pull toward middle age (young people read older, +2.0 years at 25 to 39; old people younger, -2.5 years at 70 to 80). Error stays 2.86 years, but the gap now means the same at 30 and at 75 (its correlation with age drops from -0.44 to -0.02). The backfill (`score(conn, "age-v2")`) gave all **120 draws a v2 result in 0.24 s** without touching a v1 result; a test checks every v1 result and its recorded inputs are unchanged afterwards. It finds the same three changes.

## Three notes

### 1. How the data is protected

**What we defended against, and how:**

| Threat | Defence |
|---|---|
| Model, scoring or API code reading identifying details | They run as database users with no permission on the identity schema (a test logs in as each one). The values are ciphertext anyway, with per-patient keys from a key service they never get. Only age at draw crosses the wall, computed once at ingest |
| Free text leaking into logs, errors or responses | Identifying values are wrapped from parsing in a type that prints `<redacted>`. Failure reasons name files, columns and counts, never values; any other crash records only the error's type. The brief's PHI test checks stdout, stderr and log files after a full run |
| An unrecorded read | No user can read identity tables directly, not even ingest. The only door is one database function that returns one field's encrypted values and writes who, what, when and why to the audit log in the same step. The raw clinic files hold identifying details too, so each read of one is also recorded (who, which file version, when, why) before it happens, and each version is read once, not on every sweep. Both logs are insert-only (updates and deletes revoked and blocked by a trigger), in their own schema that rebuilds never drop |
| One clinic seeing another's patients, even through a buggy endpoint | Row-level security tied to the clinic's **secret key**, not a clinic ID: the database hashes the key and filters every row. A query with no clinic filter still sees one clinic, and buggy code can't claim another clinic without its secret. Another clinic's patient and a made-up one get the same 404, byte for byte |
| The lab doing more than delivering | Its key can only put new objects under `LAB-01/`: no reading, listing, deleting. Versioning keeps the original if it overwrites. Our pipeline reads with a separate key that can change nothing |
| Holding data no clinic sent us | Questionnaires with no order (PT-1300, PT-1301) are not copied in; a list shows only that they are waiting |

**Before real patient data:** a real key service (AWS KMS) with a key policy that denies the database's administrators decrypt rights, closing today's gap that a database admin can read ciphertext (never plaintext); a dedicated identity store such as HealthLake behind the same three functions (ADR 0003); OAuth client credentials or mutual TLS instead of a header key, with rate limiting; S3 Object Lock and a bucket policy limited to the lab's network; the audit log hash-chained and copied to write-once storage; alerting on failed deliveries and on unusual reads; a deletion-request command (per-patient keys already make it a key deletion: crypto-shredding reaches backups too); a lifecycle rule that purges unmatched intake after a set window; and business associate agreements with the lab and the cloud provider.

### 2. Date of birth: the order wins

The clinic's order wins; the questionnaire and the EHR only check it ([ADR 0001](docs/adr/0001-order-date-of-birth-wins.md)). When either disagrees with the order by more than a year, the result says **"age unconfirmed"** so the clinician confirms it with the patient. That flags four patients (PT-1000, PT-1003, PT-1004, PT-1007).

Why the order: every patient has one; it is an exact date; it is the test requisition, which US lab rules make the record of the patient's age (CLIA, 42 CFR 493.1241(c)); and it is where a patient's clinic comes from, so identity has one source. The EHR holds only an age observation, missing for 19 of 78 patients and off by a year for PT-1027 even where the other two agree. The questionnaire is self-typed: its conflicts keep the month and day and change only the year. Rejected outright: picking whichever date best fits the protein age, which judges the prediction against a value it chose. The rule's known miss is PT-1003, where questionnaire and EHR agree against the order; the flag catches it. The rule lives in one function, `vault.age_at_draw`; nothing else computes age, and the model never sees a date of birth.

### 3. Noticing a delivery, deciding it is complete, and what we'd ask the lab

**Noticing:** a sweep lists the bucket's object versions every few seconds. Nobody at Helios does anything. Production would add S3 event notifications for speed and keep the sweep as the safety net, since notifications can be lost.

**Complete** means the newest manifest and every file it lists have arrived, each matching its declared size and SHA-256 (the manifest's hex compared to the checksum S3 stored at upload). Then it lands at once, pinned to the first matching version of each file, so D1's byte-identical second upload changes nothing, and D2 overtaking D1 doesn't matter. A file that doesn't match its fingerprint fails the delivery at once. An incomplete delivery waits and fails after a **quiet period** (no new file for 2 hours; 20 seconds in the demo), so a slow delivery still making progress isn't failed and a silent one is caught within hours. D3 fails as "samples.csv declared in the manifest, not arrived". Failed is not final: if the file turns up, the next sweep lands it (the demo keeps sweeping while it serves the API). A delivery ingest rejects fails once, in a rolled-back transaction, and is never retried with the same files. One that names a patient with no order yet waits under the same quiet period, and is tried again only when its own files or a clinic file change, never on every sweep. A landed delivery is final: if the lab later uploads a file into it that differs from what landed (a correction, say), it is never applied, because results are records, but the delivery's status names the file for a person to act on, so a correction is never silently ignored either. `python -m helios status` shows every delivery and why.

**What we'd ask the lab:**
1. **Sign the manifest**, with a key separate from their upload credentials. This is the ask that matters most: the manifest's sizes and SHA-256s are written by whoever uploads it, so today anyone holding the lab's upload key could make a delivery that looks complete and correct, naming real patient references, or slip a newer manifest and altered files into a delivery still arriving. Signing makes upload access alone not enough to create a delivery.
2. **Write a completion marker last**, so "complete" is the lab's statement rather than our inference.
3. **Their specimen acceptance limits** for transit time and hemolysis. Ours (48 hours, index 0.5) are placeholders: CLIA makes each lab set its own (42 CFR 493.1242(a)).

**If they say no:** the completeness rule already needs none of these. Without signing, authorship rests on the lab's write-only key, which alone can write under `LAB-01/`, and on versioning, so nothing they wrote can be lost; the manifest is a checksum list, not a proof. So we would protect that key harder instead: short-lived credentials, uploads only from the lab's network, and an alert on any delivery we didn't expect. A forged delivery still can't read anything, and a sample naming a patient with no order waits and then fails. Without a marker, the manifest plus fingerprints plus the quiet period decide. Without their limits, we keep ours, documented, and mark low confidence generously: the two bad samples sit far beyond them (4 days, 0.85) and normal ones far below (at most 1.5 days, 0.26).

## What I cut, and why

| Cut | Why, and what replaces it |
|---|---|
| A re-run policy beyond "the first passing well" | D3, the re-run, never landed (it is the truncated delivery), so there was nothing to test a policy against |
| Comparing anything but consecutive draws | Small steps that each count as no change could add up to one between first and latest. Easy to add; the report's shape allows it |
| Real QC limits | Placeholders until the lab gives its own (note 3) |
| Manifest signing, completion marker | Need the lab (note 3) |
| Alerting | A failed delivery is recorded with its reason and shown by `status`; nothing pages anyone |
| AWS KMS and HealthLake | No cloud account allowed. A local key service stands in for KMS (one small class, the only seam); the identity store is a schema behind one module (ADR 0003) |
| Audit log hash chaining | Insert-only by grants and a trigger; a database admin could still alter it, which chaining plus write-once storage would expose |
| S3 event notifications | A polling sweep every few seconds; production keeps it as the safety net |
| OAuth, mutual TLS, rate limiting | Not evaluated; a hashed per-clinic key stands in |
| Each job holding only its own credentials | Locally, ingest, scoring and the API run in one process that holds every database password, the local key service's master key and the read-everything S3 key, so model code *could* log in as ingest. The database wall holds per login (the model's and API's users can't reach identity data, tested), but separating the credentials is the production half: each job runs as its own service with only its own secret (a secrets manager, an IAM role), and only ingest's role may call the key service to decrypt. The first thing I'd change |
| Bounce to sender for unmatched questionnaires | The questionnaire file names no clinic. The has-an-order check is one function, so production can run it at upload |
| A command for a named person to read identity data, and a deletion-request command | Designed for (one more database user with the same single audited grant; per-patient keys make deletion a key deletion) but not built. Today only ingest reads identity data, to compute age at draw. A deletion request comes through the clinic (we are its business associate); identity goes at once by deleting the patient's key, while lab records stay for their retention period (CLIA, 42 CFR 493.1105), keyed by a reference that then leads nowhere |
| Expiring raw clinic files | `orders.csv` and the questionnaire keep every patient's name in readable text, and one row of a shared file can't be crypto-shredded, so today a deletion can't reach them. Expiring them after ingest would fix that but break the brief's "every derived table rebuilds from the bucket": the identity store is rebuilt from them. Production would rebuild identity from the vault's own backups and expire the raw files; locally, moto stores lifecycle rules but never runs them |
| Applying a lab correction | A changed file under a landed delivery is reported, never applied. Applying it would mean a corrected result that points back to the original, which is kept, as lab rules require for corrected reports (CLIA, 42 CFR 493.1291(k)), and an agreement with the lab on how corrections are sent |
| MinIO | No longer published; moto instead (above) |

## How I used AI tools

Claude Code (Opus) wrote nearly all of the code and drafts. I made every real decision: for each, Claude gave two or three options in plain words with the industry-standard practice and its source first, and I chose. Gemini was a second opinion on one question. Each decision is written down with its reason in `notes/small-decisions.md` or an ADR, so I can defend it.

Generating a subsystem in ten minutes is only safe if something other than the generator checks it. What did that here: tests written before the code where I followed test-first; then **breaking each protection on purpose** to confirm its test fails (that caught a test passing for the wrong reason); an architecture review before this write-up, with a 50M-row measurement instead of an estimate.

**Where I overrode or corrected AI** (full list with evidence: [notes/ai-overrides.md](notes/ai-overrides.md)):
- **Date of birth.** Gemini said the EHR should win. The EHR has no date of birth, misses 19 of 78 patients, and is wrong for PT-1027; the order wins (note 2).
- **The validation split.** Claude first recommended locking away 20% of participants. Asked for the standard, it found that guidance prefers resampling at this size; switched to nested grouped cross-validation.
- **A test that passed for the wrong reason.** The truncated-delivery test still passed with landing's completeness check removed, because ingest also failed the delivery. It now checks the reason.
- **The audit log in a rebuilt schema.** Claude's first version put it where "rebuild every derived table" would wipe it. It moved to its own schema, with a test.
- **Wrong facts about unmatched questionnaires,** a first-pass date-of-birth count that missed PT-1027, a scale test whose "random" months all landed in 3 of 24 partitions, and two wrong claims about how Q_A and Q_B grow (the measured plans showed otherwise): each caught on review and fixed.
- **Claude's own gaps found by the architecture review:** Q_A returned no results, a product rule was written twice, and Q_B never used the index designed for it. All six findings fixed.
- **Found by a final code review** (one reviewer against the brief, one against our own documents): a delivery waiting on an order was re-ingested every 5 seconds forever; results didn't record the rules they were scored under; a draw recorded a random version of a clinic file; a "never changes" result carried a draw number that can shift; and the docs described an audit command and a training step that don't exist. All fixed, the code ones with a test that fails without the fix.

## Report payloads (age-v1)

Fetched through the API with each patient's own clinic key (`python -m helios payloads`, files in [docs/payloads/](docs/payloads/)). Both patients were drawn in D1 and again in D2.

| | Draw 1 (D1) | Draw 2 (D2) | Plate offsets | Verdict |
|---|---|---|---|---|
| **PT-1014** | 59.93 y, gap -9.77 | 66.58 y, gap -3.48 | P1-A +0.09, P2-B -0.29: 0.38 apart | **change**: gap +6.3 years between comparable draws |
| **PT-1026** | 65.37 y, gap -3.68 | 72.08 y, gap +2.69 | P1-B -0.09, P2-A +6.08: 6.17 apart | **not comparable**: `age_gap_change` is `null`; draw 2 is low confidence (plate reads unlike baseline) |

PT-1026's raw jump (+6.4 years) is as large as PT-1014's, and it is the plate.

<details>
<summary>PT-1014: changed</summary>

```json
{
  "patient_ref": "PT-1014",
  "model_version": "age-v1",
  "current": {
    "result_id": "res_8dd17ac3c58bc689bcffb29e",
    "draw_number": 2,
    "drawn_at": "2026-06-17T14:00:00+00:00",
    "status": "measured",
    "message": null,
    "biological_age": {
      "value": 66.58,
      "unit": "years"
    },
    "interval_80": {
      "low": 61.69,
      "high": 71.36,
      "unit": "years"
    },
    "chronological_age": {
      "value": 70.06,
      "unit": "years"
    },
    "age_gap": {
      "value": -3.48,
      "unit": "years"
    },
    "gap_percentile": {
      "value": 15.2,
      "unit": "percentile",
      "cohort_version": "cohort-f7736035681b"
    },
    "qc": {
      "low_confidence": false,
      "reasons": [],
      "age_unconfirmed": false
    },
    "plate": {
      "delivery_id": "D2",
      "plate_id": "P2-B",
      "reference_offset": {
        "value": -0.29,
        "unit": "years"
      }
    }
  },
  "trajectory": [
    {
      "result_id": "res_33a16bef5a862a1c31d04ee0",
      "draw_number": 1,
      "drawn_at": "2026-02-04T21:00:00+00:00",
      "status": "measured",
      "message": null,
      "biological_age": {
        "value": 59.93,
        "unit": "years"
      },
      "interval_80": {
        "low": 55.05,
        "high": 64.72,
        "unit": "years"
      },
      "chronological_age": {
        "value": 69.7,
        "unit": "years"
      },
      "age_gap": {
        "value": -9.77,
        "unit": "years"
      },
      "gap_percentile": {
        "value": 0.4,
        "unit": "percentile",
        "cohort_version": "cohort-f7736035681b"
      },
      "qc": {
        "low_confidence": false,
        "reasons": [],
        "age_unconfirmed": false
      },
      "plate": {
        "delivery_id": "D1",
        "plate_id": "P1-A",
        "reference_offset": {
          "value": 0.09,
          "unit": "years"
        }
      }
    },
    {
      "result_id": "res_8dd17ac3c58bc689bcffb29e",
      "draw_number": 2,
      "drawn_at": "2026-06-17T14:00:00+00:00",
      "status": "measured",
      "message": null,
      "biological_age": {
        "value": 66.58,
        "unit": "years"
      },
      "interval_80": {
        "low": 61.69,
        "high": 71.36,
        "unit": "years"
      },
      "chronological_age": {
        "value": 70.06,
        "unit": "years"
      },
      "age_gap": {
        "value": -3.48,
        "unit": "years"
      },
      "gap_percentile": {
        "value": 15.2,
        "unit": "percentile",
        "cohort_version": "cohort-f7736035681b"
      },
      "qc": {
        "low_confidence": false,
        "reasons": [],
        "age_unconfirmed": false
      },
      "plate": {
        "delivery_id": "D2",
        "plate_id": "P2-B",
        "reference_offset": {
          "value": -0.29,
          "unit": "years"
        }
      }
    }
  ],
  "comparisons": [
    {
      "earlier_result_id": "res_33a16bef5a862a1c31d04ee0",
      "later_result_id": "res_8dd17ac3c58bc689bcffb29e",
      "plate_offsets": {
        "earlier": {
          "value": 0.09,
          "unit": "years"
        },
        "later": {
          "value": -0.29,
          "unit": "years"
        }
      },
      "comparable_within": {
        "value": 1.5,
        "unit": "years"
      },
      "change_at_least": {
        "value": 3.0,
        "unit": "years"
      },
      "age_gap_change": {
        "value": 6.29,
        "unit": "years"
      },
      "plate_offset_difference": {
        "value": 0.38,
        "unit": "years"
      },
      "verdict": "change",
      "why": "The age gap moved 6.3 years (older) between draws measured comparably."
    }
  ]
}
```
</details>

<details>
<summary>PT-1026: can't be compared</summary>

```json
{
  "patient_ref": "PT-1026",
  "model_version": "age-v1",
  "current": {
    "result_id": "res_a6e04aab7d97fe7a778ffc5e",
    "draw_number": 2,
    "drawn_at": "2026-06-11T04:00:00+00:00",
    "status": "measured",
    "message": null,
    "biological_age": {
      "value": 72.08,
      "unit": "years"
    },
    "interval_80": {
      "low": 67.2,
      "high": 76.87,
      "unit": "years"
    },
    "chronological_age": {
      "value": 69.39,
      "unit": "years"
    },
    "age_gap": {
      "value": 2.69,
      "unit": "years"
    },
    "gap_percentile": {
      "value": 77.3,
      "unit": "percentile",
      "cohort_version": "cohort-f7736035681b"
    },
    "qc": {
      "low_confidence": true,
      "reasons": [
        "plate_reads_unlike_baseline"
      ],
      "age_unconfirmed": false
    },
    "plate": {
      "delivery_id": "D2",
      "plate_id": "P2-A",
      "reference_offset": {
        "value": 6.08,
        "unit": "years"
      }
    }
  },
  "trajectory": [
    {
      "result_id": "res_aaba620299c3d92964cb53d9",
      "draw_number": 1,
      "drawn_at": "2026-02-05T18:00:00+00:00",
      "status": "measured",
      "message": null,
      "biological_age": {
        "value": 65.37,
        "unit": "years"
      },
      "interval_80": {
        "low": 60.49,
        "high": 70.16,
        "unit": "years"
      },
      "chronological_age": {
        "value": 69.05,
        "unit": "years"
      },
      "age_gap": {
        "value": -3.68,
        "unit": "years"
      },
      "gap_percentile": {
        "value": 13.9,
        "unit": "percentile",
        "cohort_version": "cohort-f7736035681b"
      },
      "qc": {
        "low_confidence": false,
        "reasons": [],
        "age_unconfirmed": false
      },
      "plate": {
        "delivery_id": "D1",
        "plate_id": "P1-B",
        "reference_offset": {
          "value": -0.09,
          "unit": "years"
        }
      }
    },
    {
      "result_id": "res_a6e04aab7d97fe7a778ffc5e",
      "draw_number": 2,
      "drawn_at": "2026-06-11T04:00:00+00:00",
      "status": "measured",
      "message": null,
      "biological_age": {
        "value": 72.08,
        "unit": "years"
      },
      "interval_80": {
        "low": 67.2,
        "high": 76.87,
        "unit": "years"
      },
      "chronological_age": {
        "value": 69.39,
        "unit": "years"
      },
      "age_gap": {
        "value": 2.69,
        "unit": "years"
      },
      "gap_percentile": {
        "value": 77.3,
        "unit": "percentile",
        "cohort_version": "cohort-f7736035681b"
      },
      "qc": {
        "low_confidence": true,
        "reasons": [
          "plate_reads_unlike_baseline"
        ],
        "age_unconfirmed": false
      },
      "plate": {
        "delivery_id": "D2",
        "plate_id": "P2-A",
        "reference_offset": {
          "value": 6.08,
          "unit": "years"
        }
      }
    }
  ],
  "comparisons": [
    {
      "earlier_result_id": "res_aaba620299c3d92964cb53d9",
      "later_result_id": "res_a6e04aab7d97fe7a778ffc5e",
      "plate_offsets": {
        "earlier": {
          "value": -0.09,
          "unit": "years"
        },
        "later": {
          "value": 6.08,
          "unit": "years"
        }
      },
      "comparable_within": {
        "value": 1.5,
        "unit": "years"
      },
      "change_at_least": {
        "value": 3.0,
        "unit": "years"
      },
      "age_gap_change": null,
      "plate_offset_difference": {
        "value": 6.17,
        "unit": "years"
      },
      "verdict": "not_comparable",
      "why": "The reference materials read 6.2 years apart on the two plates, more than 1.5: a difference between these draws could be the plate, not the patient."
    }
  ]
}
```
</details>
