"""Helios: from a lab's bucket to a clinic's API.

Flat on purpose (about 2,000 lines). The files, grouped by stage, in the order data moves:

  Pipeline, run every few seconds by pipeline.py
    clinic_ingest.py   clinic files: identifying details to the vault, the rest to the registry
    landing.py         notice a lab delivery; decide complete, waiting or failed
    ingest.py          load one complete delivery, all of it or none
    scoring.py         give each draw a result per model version; never touch an existing one

  Rules and the model
    rules.py           every product number: thresholds, QC limits, the live model
    model.py           train once into a frozen file; predict with plain arithmetic

  Identity, behind the wall
    vault.py           the identity store's whole interface, and age at draw
    keys.py            the local key service (stands in for AWS KMS)
    secret.py          a wrapper that prints <redacted>, from parsing to encryption

  Serving clinics
    api.py             two GETs, one clinic per request
    report.py          what a clinic sees: a report, or one result with its provenance
    clinic_keys.py     each clinic's secret key; only hashes reach the database
    queries.py         Q_A and Q_B, the two queries the layout is designed around

  Setup
    __main__.py        python -m helios <command>
    config.py, db.py   settings; one database user per job
    storage_setup.py   buckets, and what each key may do in them

Who may touch what in the database is in db/*.sql, in the same order: 00 users and schemas,
05 audit, 10 landing, 20 assay, 30 identity, 40 results, 50 API (clinic isolation).
"""
