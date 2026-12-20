# The data

## Land it

`land.py` writes to any S3-compatible endpoint. This is one way to run one locally:

```
docker run -p 9000:9000 minio/minio server /data
pip install boto3
python land.py --endpoint http://localhost:9000 --gap 3
```

The script creates the buckets and turns on versioning. A full landing takes about three minutes; use `--gap 0` in tests. Nothing here touches real AWS.

## Three lab deliveries

`s3://helios-lab-dropbox/LAB-01/{D1,D2,D3}/`

| | D1 | D2 | D3 |
|---|---|---|---|
| Reagent lot | `LOT-A` | `LOT-B` | `LOT-A` |
| Plates | `P1-A`, `P1-B` | `P2-A`, `P2-B` | `P3-A`, `P3-B` |
| Patient samples | 60 | 60, of which 45 are D1 patients drawing again | 24 |
| Failed patient wells | 0 | 1 | 0 |
| Reference wells | 32 (16 materials on each plate) | 32 (the same 16) | 32 |
| Empty wells | 3 | 3 | 3 |
| Total wells | 95 | 95 | 59 |
| Draws | baseline | about four months later | a re-run a week after D1 |

Each delivery has four files:

- `manifest.json` has `delivery_id, lab_id, panel_version, reagent_lot, plate_ids[], run_date, files[]`. Each file entry is `{key, bytes, sha256}`. The digest is hex and S3 returns base64, so compare them in one encoding.
- `results.csv` has one row per well and 2,007 columns: seven metadata columns, then `"<GENE> [SIG]"` and `"<GENE> [pgML]"` for each of 1,000 analytes.
- `analytes.csv` has one row per analyte per unit, with `sig_max_4pl` on SIG rows and `pgml_llod` and `pgml_ulod` on pgML rows. It's identical across deliveries, because all three run the same panel.
- `samples.csv` has `sample_id, patient_ref, draw_datetime, received_datetime, hemolysis_index, control_type, reference_material_id`.

D3 is truncated. Its manifest declares `samples.csv`, and that object never arrives. D1 is written twice, byte-identical, about two minutes apart. D2 finishes landing before D1 does.

## The research cohort

`s3://helios-research/cohort_results.csv` holds 834 draws from 400 de-identified study participants, aged 25 to 80, with one to three draws each. It has the same 2,000 analyte columns as `results.csv`, plus `participant_id`, `age_at_draw`, `sex_at_birth`, `plate_id`, and `reagent_lot`. The whole cohort ran on `LOT-A`. This is your training data.

## Clinic and patient sources

- `s3://helios-clinic-orders/clinics.csv` lists three clinics.
- `s3://helios-clinic-orders/orders.csv` has one row per patient a clinic ordered a kit for: `clinic_id`, `patient_ref`, `legal_name`, `email`, `date_of_birth`, and `sex_at_birth`. It covers 78 patients, and three of them never gave a sample. A patient's clinic comes from this file. The lab files don't carry it.
- `s3://helios-intake/questionnaire.csv` has one row per ordered patient, plus two for patients no clinic ordered. `self_reported_conditions` and `current_medications` are free text, and they contain what free text contains.
- `s3://helios-ehr/observations.ndjson` has four to six observations per patient from the clinic's EHR, covering six LOINC codes. Each has a free-text `note`.

## What will bite you

- About 41% of pgML cells in passing wells are blank. A blank is not zero. Some analytes quantify in every well, and some in none. SIG is populated wherever the well passed QC, and it can be negative. How you treat a blank changes what a model learns.
- Each analyte has two limits in `analytes.csv`. Nothing is emitted below `pgml_llod`, and values above `pgml_ulod` are emitted anyway. When SIG sits near `sig_max_4pl`, the pgML value looks real and is wrong.
- Failed and empty wells keep their row, with every analyte cell blank. The failed well belongs to a patient who also appears in D1.
- Reference wells have no `patient_ref`. Each one is an aliquot of the same material, and `reference_material_id` links it across plates and deliveries.
- One patient sample in each delivery spent four days in transit and is hemolysed. `received_datetime` and `hemolysis_index` will find it.
- The order, the questionnaire, and the EHR disagree about age for several patients. The EHR carries an age observation rather than a date of birth, so it implies a third birth year.
- `sample_id` is scoped to a delivery and a plate. The same reference material has a different sample ID in every well it appears in.
- D2 ran on a new reagent lot, on new plates. Its values moved, and most of that movement is not biology. The plates don't all behave the same way.
