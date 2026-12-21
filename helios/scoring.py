"""Scoring: give every draw without a result for a model version one. Never touch existing ones.

  score(conn, version) -> (results added, seconds)

Runs as the model database user, which can read assay data and add results, and has no access
to identity data. Backfilling a new version is the same call: score(conn, "age-v2").

What each result carries, and why:
  - biological age with an 80% interval (split conformal, see model.py)
  - the age gap and its percentile in the frozen cohort version the model was trained with
  - the plate offset: how far this plate's reference materials read from the baseline delivery
    (D1), as this model sees them. The same 16 materials sit on every plate, so the offset is
    technical, never biology. Two draws are comparable when their offsets differ by at most
    1.5 years (comparability.py); a result whose offset is over 1.5 years is low confidence
  - low confidence for slow transit or a hemolysed sample (placeholders until the lab's spec)
  - "not measurable", with no number at all, when the well failed QC
"""
import hashlib
import json
import logging
import time

import numpy as np

from helios import model as models

log = logging.getLogger(__name__)

MAX_PLATE_OFFSET = 1.5        # years from baseline before a single result is low confidence
MAX_TRANSIT_HOURS = 48        # placeholder until the lab gives its specimen acceptance rules
MAX_HEMOLYSIS_INDEX = 0.5     # placeholder, as above
MIN_MATERIALS = 8             # of 16 reference materials, for a plate offset to mean anything


def score(conn, version):
    model = models.load(version)
    started = time.perf_counter()
    with conn.transaction():
        _register(conn, model)
        baseline = _baseline_delivery(conn, model)
        if baseline is None:
            log.info("%s: no delivery on the training reagent lot yet, nothing to score", version)
            return 0, 0.0
        _plate_offsets(conn, model, baseline)
        added = _results(conn, model, baseline)
    seconds = time.perf_counter() - started
    log.info("%s: %d results added in %.2fs", version, added, seconds)
    return added, seconds


def _register(conn, model):
    """Record the model version once. Loading a different file under the same name is refused."""
    row = conn.execute("SELECT artifact_sha256 FROM results.model WHERE model_version = %s",
                       (model.version,)).fetchone()
    if row and row[0] != model.sha256:
        raise RuntimeError(f"models/{model.version}.json is not the file that produced its stored results")
    if not row:
        c = model.cohort
        conn.execute("INSERT INTO results.model VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                     (model.version, model.sha256, c["cohort_version"], c["bucket"], c["key"], c["version_id"],
                      c["sha256"], model.held_out["mae_years"], model.held_out["interval_coverage"],
                      model.code_version))


def _baseline_delivery(conn, model):
    """The first delivery run on the reagent lot the model was trained on: D1 here."""
    row = conn.execute("""
        SELECT delivery_id FROM assay.plate WHERE reagent_lot = ANY(%s)
        ORDER BY run_date, delivery_id LIMIT 1
    """, (model.cohort["reagent_lots"],)).fetchone()
    return row and row[0]


def _sig(conn, model, sample_keys):
    """SIG for each sample, one row per sample, columns in the model's analyte order."""
    order = {name: i for i, name in enumerate(model.analytes)}
    out = np.full((len(sample_keys), len(order)), np.nan)
    row_of = {k: i for i, k in enumerate(sample_keys)}
    for sample_key, name, value in conn.execute("""
            SELECT m.sample_key, a.analyte_name, m.value FROM assay.measurement m
            JOIN assay.analyte a USING (analyte_key)
            WHERE m.sample_key = ANY(%s) AND m.unit = 'SIG'
            """, (list(sample_keys),)):
        if name in order:
            out[row_of[sample_key], order[name]] = value
    if np.isnan(out).any():
        raise RuntimeError("a passing well is missing a SIG value the model needs")
    return out


def _plate_offsets(conn, model, baseline):
    """Median over reference materials of (predicted age on this plate - on the baseline plates)."""
    refs = conn.execute("""
        SELECT sample_key, plate_id, delivery_id, reference_material_id FROM assay.sample
        WHERE kind = 'reference' AND passed_qc ORDER BY sample_key
    """).fetchall()
    if not refs:
        return
    predicted = model.predict(_sig(conn, model, [r[0] for r in refs]))
    on_baseline = {}
    for (_, _, delivery, material), age in zip(refs, predicted):
        if delivery == baseline:
            on_baseline.setdefault(material, []).append(age)
    baseline_age = {m: float(np.mean(a)) for m, a in on_baseline.items()}

    shifts = {}
    for (_, plate, _, material), age in zip(refs, predicted):
        if material in baseline_age:
            shifts.setdefault(plate, []).append(age - baseline_age[material])
    stored = {p for (p,) in conn.execute("SELECT plate_id FROM results.plate_offset WHERE model_version = %s",
                                         (model.version,))}
    plates = [p for (p,) in conn.execute("SELECT plate_id FROM assay.plate ORDER BY plate_id")]
    for plate in plates:
        if plate in stored:
            continue
        values = shifts.get(plate, [])
        offset = round(float(np.median(values)), 2) if len(values) >= MIN_MATERIALS else None
        conn.execute("INSERT INTO results.plate_offset VALUES (%s, %s, %s, %s, %s)",
                     (model.version, plate, baseline, offset, len(values)))


def _results(conn, model, baseline):
    """One result per draw that has none for this model. A draw measured in more than one well
    (a re-run) is read from its first passing well, in delivery order."""
    draws = conn.execute("""
        SELECT DISTINCT ON (d.draw_key)
               d.draw_key, d.patient_ref, d.clinic_id, d.drawn_at, d.received_at, d.hemolysis_index,
               d.age_at_draw, d.age_unconfirmed, s.sample_key, s.delivery_id, s.plate_id, s.well,
               s.passed_qc, o.offset_years
        FROM assay.draw d
        JOIN assay.sample s ON s.draw_key = d.draw_key
        JOIN assay.plate p ON p.plate_id = s.plate_id
        JOIN results.plate_offset o ON o.plate_id = s.plate_id AND o.model_version = %(v)s
        WHERE NOT EXISTS (SELECT 1 FROM results.result r
                          WHERE r.draw_key = d.draw_key AND r.model_version = %(v)s)
        ORDER BY d.draw_key, s.passed_qc DESC, p.run_date, s.sample_key
    """, {"v": model.version}).fetchall()
    if not draws:
        return 0
    inputs = _inputs(conn, baseline)
    measured = [d for d in draws if d[12]]
    ages = dict(zip([d[8] for d in measured], model.predict(_sig(conn, model, [d[8] for d in measured]))
                    if measured else []))

    for (draw_key, patient, clinic, drawn_at, received_at, hemolysis, chrono, unconfirmed,
         sample_key, delivery, plate, well, passed, offset) in draws:
        reasons = []
        if (received_at - drawn_at).total_seconds() > MAX_TRANSIT_HOURS * 3600:
            reasons.append("slow_transit")
        if hemolysis > MAX_HEMOLYSIS_INDEX:
            reasons.append("hemolysed")
        if offset is None:
            reasons.append("plate_reference_materials_missing")
        elif abs(offset) > MAX_PLATE_OFFSET:
            reasons.append("plate_reads_unlike_baseline")

        bio = low = high = gap = percentile = None
        if passed:
            predicted = float(ages[sample_key])
            bio = round(predicted, 2)
            lo, hi = model.interval(predicted)
            low, high = round(float(lo), 2), round(float(hi), 2)
            gap = round(bio - float(chrono), 2)
            percentile = round(float(model.percentile(gap)), 1)

        rows = inputs[delivery] + ([] if delivery == baseline else   # D1 is its own baseline
                                   [("reference_baseline", *x[1:]) for x in inputs[baseline]])
        result_id = _result_id(model, patient, drawn_at, delivery, plate, well, rows)
        conn.execute("""
            INSERT INTO results.result VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                               %s, %s, %s, %s, %s, %s)
        """, (result_id, model.version, draw_key, sample_key, patient, clinic,
              "measured" if passed else "not_measurable", chrono, bio, low, high, gap, percentile,
              model.cohort["cohort_version"], plate, offset, bool(reasons), reasons, unconfirmed))
        for role, bucket, key, version_id, _ in rows:
            conn.execute("INSERT INTO results.result_input VALUES (%s, %s, %s, %s, %s)",
                         (result_id, role, bucket, key, version_id))
    return len(draws)


def _inputs(conn, baseline):
    """Every landed delivery's pinned objects: (role, bucket, key, version_id, sha256)."""
    out = {}
    for delivery, bucket, key, version_id, sha in conn.execute(
            "SELECT delivery_id, bucket, key, version_id, sha256 FROM assay.source_object ORDER BY key"):
        out.setdefault(delivery, []).append(("delivery", bucket, key, version_id, sha))
    return out


def _result_id(model, patient, drawn_at, delivery, plate, well, rows):
    """A fingerprint of what produced the result, by content rather than storage version ids,
    so rebuilding from the same files gives the same ID."""
    basis = json.dumps([model.version, model.sha256, patient, drawn_at.isoformat(), delivery, plate, well,
                        sorted((role, key, sha) for role, _, key, _, sha in rows)])
    return "res_" + hashlib.sha256(basis.encode()).hexdigest()[:24]
