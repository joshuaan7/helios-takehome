"""Ingest one complete delivery: all of it lands, or none of it does.

Runs inside the landing zone's transaction, so a rejection rolls back everything, including
the delivery's own landed record. The lab's 2,007-column file is how the data travels, not
how it is stored: each well becomes one row per analyte per unit.

Both units are kept. pgML (the calibrated concentration) is canonical: it is what a clinic
is shown, with its limits. SIG is kept alongside because it is present in every well that
passed, so it is what tells "below the limit" from "not measured", and it is the model's input.
"""
import io
import json
import logging
import time
from datetime import date, datetime

import numpy as np
import pandas as pd

from helios import vault
from helios.landing import DeliveryNotReady, DeliveryRejected

log = logging.getLogger(__name__)

META = ["sample_id", "client_sample_id", "plate_id", "well", "dilution_fold", "pass_qc", "qc_comment"]
SATURATION = 0.95   # SIG at or above 95% of the curve's ceiling is compressed


def ingest_delivery(s3, pinned, conn):
    lab_id, delivery_id, manifest = pinned.lab_id, pinned.delivery_id, pinned.manifest
    if conn.execute("SELECT 1 FROM assay.sample WHERE lab_id = %s AND delivery_id = %s LIMIT 1",
                    (lab_id, delivery_id)).fetchone():
        return   # already ingested: processing a delivery twice changes nothing

    if manifest.get("delivery_id") != delivery_id:
        raise DeliveryRejected(f"manifest says delivery {manifest.get('delivery_id')!r}, folder says {delivery_id!r}")
    need = {"analytes.csv", "results.csv", "samples.csv"}
    if {f["key"] for f in manifest["files"]} != need:
        raise DeliveryRejected(f"manifest must list exactly {sorted(need)}")

    analytes = pd.read_csv(io.BytesIO(pinned.read(s3, "analytes.csv")))
    samples = pd.read_csv(io.BytesIO(pinned.read(s3, "samples.csv")), dtype=str, keep_default_na=False)
    results = pd.read_csv(io.BytesIO(pinned.read(s3, "results.csv")), dtype={"qc_comment": str})

    panel = _panel(conn, analytes, manifest["panel_version"])
    _check_results(results, samples, panel, manifest)

    run_date = date.fromisoformat(manifest["run_date"])
    run_month = run_date.replace(day=1)
    for plate_id in sorted(results["plate_id"].unique()):
        conn.execute("INSERT INTO assay.plate VALUES (%s, %s, %s, %s, %s)",
                     (plate_id, lab_id, delivery_id, manifest["reagent_lot"], run_date))

    sample_keys = _samples(conn, results, samples, lab_id, delivery_id, run_month)
    rows, seconds = _measurements(conn, results, panel, sample_keys, run_month)
    log.info("delivery %s: %d wells, %d measurements in %.2fs (%.0f rows/s)",
             delivery_id, len(sample_keys), rows, seconds, rows / seconds if seconds else 0)


def _panel(conn, analytes, panel_version):
    """The analyte table, stored on first sight and checked against every later delivery."""
    sig = analytes[analytes["unit"] == "SIG"].set_index("analyte_name")
    pg = analytes[analytes["unit"] == "pgML"].set_index("analyte_name")
    if list(sig.index) != list(pg.index) or len(sig) == 0:
        raise DeliveryRejected("analytes.csv must list each analyte once in SIG and once in pgML, in the same order")
    panel = pd.DataFrame({
        "analyte_key": np.arange(1, len(sig) + 1, dtype=np.int16),
        "uniprot_id": pg["uniprot_id"], "gene_id": pg["gene_id"],
        "sig_max_4pl": sig["sig_max_4pl"], "pgml_llod": pg["pgml_llod"], "pgml_ulod": pg["pgml_ulod"],
    })
    stored = conn.execute("SELECT analyte_name, analyte_key, sig_max_4pl, pgml_llod, pgml_ulod "
                          "FROM assay.analyte ORDER BY analyte_key").fetchall()
    if not stored:
        with conn.cursor().copy("COPY assay.analyte FROM STDIN") as copy:
            for name, r in panel.iterrows():
                copy.write_row((int(r.analyte_key), name, r.uniprot_id, r.gene_id,
                                float(r.sig_max_4pl), float(r.pgml_llod), float(r.pgml_ulod), panel_version))
    elif [(n, k, a, b, c) for n, k, a, b, c in stored] != \
            [(n, int(r.analyte_key), r.sig_max_4pl, r.pgml_llod, r.pgml_ulod) for n, r in panel.iterrows()]:
        raise DeliveryRejected("analytes.csv differs from the panel already stored")
    return panel


def _check_results(results, samples, panel, manifest):
    expected = META + [f"{a} [{u}]" for a in panel.index for u in ("SIG", "pgML")]
    if list(results.columns) != expected:
        raise DeliveryRejected(f"results.csv has {len(results.columns)} columns, expected {len(expected)} "
                               "in the order analytes.csv lists them")
    if results["sample_id"].duplicated().any():
        raise DeliveryRejected("results.csv lists a sample more than once")
    if set(results["sample_id"]) != set(samples["sample_id"]):
        raise DeliveryRejected("results.csv and samples.csv list different samples")
    if not set(results["plate_id"]) <= set(manifest["plate_ids"]):
        raise DeliveryRejected("results.csv names a plate the manifest doesn't")
    passed = results["pass_qc"] == 1
    sig_cols = [f"{a} [SIG]" for a in panel.index]
    if results.loc[passed, sig_cols].isna().any().any():
        raise DeliveryRejected("a well that passed QC is missing a SIG value")
    if results.loc[~passed, sig_cols].notna().any().any():
        raise DeliveryRejected("a well that failed QC has values")
    if (results.loc[passed, "dilution_fold"] != 1).any():
        raise DeliveryRejected("a dilution other than 1 is not supported yet")


def _samples(conn, results, samples, lab_id, delivery_id, run_month):
    """Register every well. Patient wells get a draw, with age at draw from the vault."""
    registered = {r[0] for r in conn.execute("SELECT patient_ref FROM assay.patient")}
    refs = set(samples.loc[samples["patient_ref"] != "", "patient_ref"])
    missing = refs - registered
    if missing:
        # Orders normally arrive first. Wait rather than reject: the order may just be late.
        raise DeliveryNotReady(f"{len(missing)} samples name patients with no order yet")

    info = samples.set_index("sample_id")
    keys = {}
    for _, w in results.iterrows():
        s = info.loc[w["sample_id"]]
        passed = bool(w["pass_qc"] == 1)
        comment = w["qc_comment"] if isinstance(w["qc_comment"], str) else None
        draw_key, kind, material = None, "empty", None
        if s["control_type"] == "REFERENCE":
            kind, material = "reference", s["reference_material_id"]
        elif s["patient_ref"]:
            kind, draw_key = "patient", _draw(conn, s)
        keys[w["sample_id"]] = (conn.execute("""
            INSERT INTO assay.sample (lab_id, delivery_id, sample_id, plate_id, well, kind, draw_key,
                                      reference_material_id, passed_qc, qc_comment, run_month)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING sample_key
        """, (lab_id, delivery_id, w["sample_id"], w["plate_id"], w["well"], kind, draw_key,
              material, passed, comment, run_month)).fetchone()[0], kind)
    return keys


def _draw(conn, s):
    """The draw a patient sample came from. A re-run of the same draw reuses it."""
    drawn_at = datetime.fromisoformat(s["draw_datetime"])
    found = conn.execute("SELECT draw_key FROM assay.draw WHERE patient_ref = %s AND drawn_at = %s",
                         (s["patient_ref"], drawn_at)).fetchone()
    if found:
        return found[0]
    age = vault.age_at_draw(conn, s["patient_ref"], drawn_at)
    sources = {k: v for k, v in conn.execute(
        "SELECT key, max(version_id) FROM assay.clinic_source GROUP BY key").fetchall()}
    # Numbered by when it was drawn, not when it landed: D2 can land before D1. A draw that
    # arrives late but was drawn earlier takes its place and shifts the later ones up.
    conn.execute("UPDATE assay.draw SET draw_number = draw_number + 1 WHERE patient_ref = %s AND drawn_at > %s",
                 (s["patient_ref"], drawn_at))
    return conn.execute("""
        INSERT INTO assay.draw (patient_ref, clinic_id, drawn_at, received_at, hemolysis_index,
                                age_at_draw, age_unconfirmed, age_sources, draw_number)
        SELECT %(p)s, clinic_id, %(at)s, %(received)s, %(hemolysis)s, %(age)s, %(unconfirmed)s, %(sources)s,
               (SELECT count(*) + 1 FROM assay.draw WHERE patient_ref = %(p)s AND drawn_at < %(at)s)
        FROM assay.patient WHERE patient_ref = %(p)s
        RETURNING draw_key
    """, {"p": s["patient_ref"], "at": drawn_at, "received": datetime.fromisoformat(s["received_datetime"]),
          "hemolysis": float(s["hemolysis_index"]), "age": age.years, "unconfirmed": age.unconfirmed,
          "sources": json.dumps(sources, sort_keys=True)}).fetchone()[0]


def _measurements(conn, results, panel, sample_keys, run_month):
    """One row per well, analyte and unit, bulk-loaded with COPY. Empty wells have none."""
    measured = results[[sample_keys[sid][1] != "empty" for sid in results["sample_id"]]]
    n, a = len(measured), len(panel)
    sig = measured[[f"{x} [SIG]" for x in panel.index]].to_numpy(float)
    pg = measured[[f"{x} [pgML]" for x in panel.index]].to_numpy(float)
    failed = (measured["pass_qc"] != 1).to_numpy()[:, None].repeat(a, axis=1)
    saturated = sig >= SATURATION * panel["sig_max_4pl"].to_numpy()[None, :]
    above_ulod = pg > panel["pgml_ulod"].to_numpy()[None, :]

    def blank(values):
        reason = np.where(failed, "failed_well", "below_llod")
        return np.where(np.isnan(values), reason, "")

    keys = np.array([sample_keys[sid][0] for sid in measured["sample_id"]])[:, None].repeat(a, axis=1)
    analyte = panel["analyte_key"].to_numpy()[None, :].repeat(n, axis=0)
    frames = []
    for unit, values, ulod in (("SIG", sig, np.zeros_like(above_ulod)), ("pgML", pg, above_ulod)):
        frames.append(pd.DataFrame({
            "sample_key": keys.ravel(), "run_month": run_month.isoformat(), "analyte_key": analyte.ravel(),
            "unit": unit, "value": values.ravel(), "blank_reason": blank(values).ravel(),
            "above_ulod": (ulod & ~np.isnan(values)).ravel(), "saturated": (saturated & ~failed).ravel(),
        }))
    rows = pd.concat(frames)
    buf = io.StringIO()
    rows.to_csv(buf, index=False, header=False, na_rep="", float_format="%.17g")
    started = time.perf_counter()
    with conn.cursor().copy("COPY assay.measurement (sample_key, run_month, analyte_key, unit, value, "
                            "blank_reason, above_ulod, saturated) FROM STDIN WITH (FORMAT csv)") as copy:
        copy.write(buf.getvalue())
    return len(rows), time.perf_counter() - started
