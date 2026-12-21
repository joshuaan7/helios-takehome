# How the system is put together

Plain-English map of the modules, what each one hides, and who can reach what. Terms are from [GLOSSARY.md](../GLOSSARY.md).

## The flow

```
 Lab ──writes──▶ [lab dropbox bucket]          Clinics ──send──▶ [orders / intake / EHR buckets]
                       │                                                  │
                  1. landing                                       2b. clinic ingest
          (is the delivery complete?                       (split identifying details
           pin exact object versions)                       from everything else)
                       │                                         │                 │
                  2a. ingest                                     ▼                 ▼
          (one delivery, one transaction)              ┌─────────────────┐  patient registry
                       │                               │ IDENTITY STORE  │  (patient ref +
                       ▼                               │ encrypted name, │   clinic only)
              ┌──────────────────┐   age at draw only  │ email, DOB,     │        │
              │ ASSAY + RESULTS  │◀────────────────────│ free text       │        │
              │ draws, samples,  │                     │ + audit log     │        │
              │ measurements,    │◀───────────────────────────────────────────────┘
              │ results          │                     └─────────────────┘
              └──────────────────┘                       nobody below can reach this
                │            ▲
           reads│            │ writes new results only
                ▼            │
          3. model + scoring ──── [research bucket] (de-identified cohort, training only)
                │
                ▼
          4. API (one clinic per request, rows filtered by the database)
```

## The modules

Each module has a small interface and hides a lot. If you can describe it in one sentence, the interface is right.

| Module | Its whole interface | What it hides |
|---|---|---|
| **landing** | `sweep()`: look at the dropbox once, hand each newly complete delivery to ingest, fail the ones past their deadline | Listing object versions, reading manifests, comparing SHA-256 in hex vs base64, the completeness rule, the deadline, recording the exact version of every object |
| **ingest** | `ingest_delivery(pinned)`: all of it lands or none of it does | Parsing the 2,007-column file into one row per measurement, validation, the blank reason, the above-limit and saturation flags, transit and hemolysis, bulk loading |
| **clinic ingest** | `ingest_clinic_files(pinned)` | Splitting identifying details off into the identity store, skipping questionnaires with no order, the unmatched list |
| **identity store** | `register()`, `age_at_draw(patient, date)`, `reveal(patient, field, who, why)` | Encryption, the date-of-birth rule (ADR 0001, its only home), the audit log |
| **model** | `train(version)` writes `models/<version>.json` once; `load(version)` gives `predict`, `interval`, `percentile` | Features, blank handling, nested participant-grouped validation, the conformal interval, each version's recipe (v2's age-bias correction), the frozen cohort gaps. Prediction is plain arithmetic on stored numbers |
| **scoring** | `score(conn, version)`: give every draw without a result for that version one; never touch existing ones | Plate offsets from the reference materials, low-confidence rules, which well a re-run draw is read from, result IDs as fingerprints of their inputs. The age-v2 backfill is just `score(conn, "age-v2")` |
| **report** | `patient_report(conn, patient, version)` | The two product rules: comparable within 1.5 years of plate offset, change only at 3 years or more; units on every number |
| **api** | `GET /patients/{ref}/report[?model=]`, `GET /results/{id}` | Handing the clinic key to the database, the 404 that looks the same for "not yours" and "doesn't exist", 401 for an unknown key |

One command (`python -m helios demo`) runs it all: start the services, land the data, sweep until the deliveries settle, train v1, score, train v2, backfill, serve.

## The identity wall: enforced by the system, not by care

The brief: the model and analytics code "cannot reach identifying details at all", "because of how the system is built". Three layers, each enough on its own:

1. **The database refuses.** The identity data sits in its own schema. The database user the model, scoring and API run as has no permission on that schema, so a query fails with "permission denied" however the code is written. A test logs in as that user and proves it.
2. **The data is ciphertext.** Names, emails, dates of birth and free text are encrypted before they reach the database. The key lives in a local key service the model never gets, so even a full database dump shows nothing readable. It stands in for AWS KMS, and each patient gets their own key, so deleting that key erases the patient everywhere at once, backups included (crypto-shredding).
3. **The model never needs it.** Ingest asks the identity store for age at draw once and stores that number on the draw. Age is the only thing that crosses the wall, never the date of birth.

**Free text can't leak by accident:** identifying values are wrapped from the moment they're parsed in a type that prints as `<redacted>`. A stray log line or an exception message shows the wrapper, not the phone number.

**Every read is recorded, and there is no other door:** no database user can read the identity tables directly, not even ingest. The only way in is one database function that returns a single encrypted value and writes who, what, when and why to the audit log in the same step, so a read without an audit entry can't happen. Ingest calls it to compute age at draw; a named person calls it through a command that requires their name and a reason. What comes out is still encrypted, and only ingest and that command are given the key. The log accepts new rows only: updates and deletes are revoked and blocked by a trigger.

**The honest gap:** a database administrator can bypass anything inside the database, but sees only encrypted text, because the key lives outside it. In AWS this closes with a KMS key policy that denies the database's administrators decrypt rights, and a logged break-glass procedure.

## Clinic isolation, below the endpoint

Each request carries its clinic's secret key in the `X-Clinic-Key` header. The API opens a transaction as `helios_api` and hands the key to the database (`set_config`, this transaction only). A database function, `api.clinic()`, hashes it and looks the clinic up in a table the API user can't read; row-level security on patients, draws, samples, results and result inputs compares every row against it. So any query, including one from an endpoint that forgot to filter by clinic, sees only that clinic's rows; with no key it sees nothing; and buggy code can't claim another clinic by setting an ID, because it would need that clinic's secret (tested in `tests/test_api.py`). Another clinic's patient and a patient that doesn't exist both come back as nothing, so both get the same 404, byte for byte. The API's user also can't read measurements, the unmatched-questionnaire list or anything in the identity schema: a report and a result's provenance need none of them.

## The lab's access

The lab can put new objects under its own folder and nothing else: no reading, listing or deleting. Versioning keeps every object, so an overwrite only adds a version and can't destroy what landed. Our pipeline reads with a separate read-only user. Locally an IAM policy enforced by moto shows this (`tests/test_lab_access.py`); in production it's the same policy, plus a bucket policy and Object Lock.

## Seams, honestly counted

A seam is only real when two things plug into it. The **key service** has one today (the local file) and AWS KMS in production, so it's a small class, not a framework. Storage and the database get no wrapper layer: tests run against the S3 stand-in (moto) and the real Postgres, and the code takes its clients as arguments, so tests can point them anywhere.

## What changes at 600 million rows a year

Designed in the storage step, written up in DESIGN.md: partitioning the measurement table, the index for each of the two required queries, bulk loading, and the measured write rate.
