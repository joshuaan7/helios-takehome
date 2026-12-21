"""Scoring: give every draw without a result for a model version one. Never touch existing ones.

  score(conn, version) -> (results added, seconds)

Runs as the model database user, which can read assay data and add results, and has no access
to identity data. Backfilling a new version is the same call: score(conn, "age-v2").

What each result carries, and why:
  - biological age with an 80% interval (split conformal, see model.py)
  - the age gap and its percentile in the frozen cohort version the model was trained with
  - the plate offset: how far this plate's reference materials read from the baseline delivery
    (D1), as this model sees them. The same 16 materials sit on every plate, so the offset is
    technical, never biology. The report compares two draws only when their offsets are close
    (report.compare); a result whose own offset is too far from the baseline is low confidence
  - low confidence for slow transit or a hemolysed sample (placeholders until the lab's spec), and
    when a SIG the model weighs is saturated: near the curve's ceiling it is "compressed and
    unreliable" (the brief), so the age built on it is too
  - "not measurable", with no number at all, when the well failed QC
  - the rules it was scored under and a fingerprint of the scoring code, so it can be
    reproduced long after either changes. The limits themselves live in rules.py.
"""
import hashlib
import json
import logging
import time

from pathlib import Path

import numpy as np

from helios import model as models, rules
from helios.rules import (COMPARABLE_WITHIN_YEARS, MAX_HEMOLYSIS_INDEX, MAX_TRANSIT_HOURS,
                          MIN_REFERENCE_MATERIALS)

log = logging.getLogger(__name__)


BATCH = 1000   # draws per transaction: memory stays flat, and an interrupted backfill resumes


def code_fingerprint():
    """SHA-256 of the code that turns measurements into a result. Recorded on every result, so a
    result can be traced to the exact code even where there is no git checkout (the container)."""
    here = Path(__file__).parent
    return hashlib.sha256(b"".join((here / f).read_bytes() for f in ("scoring.py", "model.py", "rules.py"))).hexdigest()


def score(conn, version, batch=BATCH):
    """Results for every draw without one for this version, in batches of `batch` draws, each its
    own transaction. Returns (results added, seconds)."""
    model = models.load(version)
    started = time.perf_counter()
    with conn.transaction():
        _register(conn, model)
        baseline = _baseline_delivery(conn, model)
        if baseline is None:
            log.info("%s: no delivery on the training reagent lot yet, nothing to score", version)
            return 0, 0.0
        _plate_offsets(conn, model, baseline)
    inputs, added = _inputs(conn), 0
    while True:
        with conn.transaction():
            n = _results(conn, model, baseline, inputs, batch)
        added += n
        if n < batch:
            break
    seconds = time.perf_counter() - started
    if added:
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
    """The first delivery run on the reagent lot the model was trained on (D1 here), as
    (lab_id, delivery_id)."""
    return conn.execute("""
        SELECT lab_id, delivery_id FROM assay.plate WHERE reagent_lot = ANY(%s)
        ORDER BY run_date, lab_id, delivery_id LIMIT 1
    """, (model.cohort["reagent_lots"],)).fetchone()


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


def _saturated_inputs(conn, model, sample_keys):
    """The samples in which a SIG the model weighs was flagged saturated at ingest (within 5% of
    sig_max_4pl). None in today's data: the model gives every saturating analyte zero weight."""
    return {k for (k,) in conn.execute("""
        SELECT DISTINCT m.sample_key FROM assay.measurement m JOIN assay.analyte a USING (analyte_key)
        WHERE m.sample_key = ANY(%s) AND m.unit = 'SIG' AND m.saturated AND a.analyte_name = ANY(%s)
    """, (list(sample_keys), model.inputs))}


def _plate_offsets(conn, model, baseline):
    """For each plate with no offset yet under this model: the median over reference materials of
    (predicted age on this plate - predicted age on the baseline delivery's plates)."""
    stored = {p for (p,) in conn.execute("SELECT plate_id FROM results.plate_offset WHERE model_version = %s",
                                         (model.version,))}
    missing = [p for (p,) in conn.execute("SELECT plate_id FROM assay.plate ORDER BY plate_id") if p not in stored]
    if not missing:
        return
    refs = conn.execute("""
        SELECT sample_key, plate_id, (lab_id, delivery_id) = (%s, %s), reference_material_id FROM assay.sample
        WHERE kind = 'reference' AND passed_qc AND (plate_id = ANY(%s) OR (lab_id, delivery_id) = (%s, %s))
        ORDER BY sample_key
    """, (*baseline, missing, *baseline)).fetchall()
    predicted = model.predict(_sig(conn, model, [r[0] for r in refs])) if refs else []
    on_baseline = {}
    for (_, _, is_baseline, material), age in zip(refs, predicted):
        if is_baseline:
            on_baseline.setdefault(material, []).append(age)
    baseline_age = {m: float(np.mean(a)) for m, a in on_baseline.items()}

    shifts = {}
    for (_, plate, _, material), age in zip(refs, predicted):
        if material in baseline_age:
            shifts.setdefault(plate, []).append(age - baseline_age[material])
    for plate in missing:
        values = shifts.get(plate, [])
        offset = round(float(np.median(values)), 2) if len(values) >= MIN_REFERENCE_MATERIALS else None
        conn.execute("INSERT INTO results.plate_offset VALUES (%s, %s, %s, %s, %s)",
                     (model.version, plate, "/".join(baseline), offset, len(values)))


def _results(conn, model, baseline, inputs, batch):
    """Up to `batch` results for draws that have none for this model. A draw measured in more than
    one well (a re-run) is read from its first passing well, in delivery order."""
    draws = conn.execute("""
        SELECT DISTINCT ON (d.draw_key)
               d.draw_key, d.patient_ref, d.clinic_id, d.drawn_at, d.received_at, d.hemolysis_index,
               d.age_at_draw, d.age_unconfirmed, s.sample_key, s.lab_id, s.delivery_id, s.plate_id, s.well,
               s.passed_qc, o.offset_years
        FROM assay.draw d
        JOIN assay.sample s ON s.draw_key = d.draw_key
        JOIN assay.plate p ON p.plate_id = s.plate_id
        JOIN results.plate_offset o ON o.plate_id = s.plate_id AND o.model_version = %(v)s
        WHERE NOT EXISTS (SELECT 1 FROM results.result r
                          WHERE r.draw_key = d.draw_key AND r.model_version = %(v)s)
        ORDER BY d.draw_key, s.passed_qc DESC, p.run_date, s.sample_key
        LIMIT %(n)s
    """, {"v": model.version, "n": batch}).fetchall()
    if not draws:
        return 0
    measured = [d[8] for d in draws if d[13]]
    ages = dict(zip(measured, model.predict(_sig(conn, model, measured)))) if measured else {}
    saturated = _saturated_inputs(conn, model, measured) if measured else set()

    results, result_inputs = [], []
    rule_values, code = rules.recorded(), code_fingerprint()
    for (draw_key, patient, clinic, drawn_at, received_at, hemolysis, chrono, unconfirmed,
         sample_key, lab, delivery, plate, well, passed, offset) in draws:
        reasons = []
        if (received_at - drawn_at).total_seconds() > MAX_TRANSIT_HOURS * 3600:
            reasons.append("slow_transit")
        if hemolysis > MAX_HEMOLYSIS_INDEX:
            reasons.append("hemolysed")
        if sample_key in saturated:
            reasons.append("saturated_input")
        if offset is None:
            reasons.append("plate_reference_materials_missing")
        elif abs(offset) > COMPARABLE_WITHIN_YEARS:
            reasons.append("plate_reads_unlike_baseline")

        bio = low = high = gap = percentile = None
        if passed:
            predicted = float(ages[sample_key])
            bio = round(predicted, 2)
            lo, hi = model.interval(predicted)
            low, high = round(float(lo), 2), round(float(hi), 2)
            gap = round(bio - float(chrono), 2)
            percentile = round(float(model.percentile(gap)), 1)

        source = (lab, delivery)
        rows = inputs[source] + ([] if source == tuple(baseline) else   # D1 is its own baseline
                                 [("reference_baseline", *x[1:]) for x in inputs[tuple(baseline)]])
        result_id = _result_id(model, rule_values, patient, drawn_at, chrono, unconfirmed, f"{lab}/{delivery}",
                               plate, well, rows)
        results.append((result_id, model.version, draw_key, sample_key, patient, clinic,
                        "measured" if passed else "not_measurable", chrono, bio, low, high, gap, percentile,
                        model.cohort["cohort_version"], plate, offset, bool(reasons), reasons, unconfirmed,
                        json.dumps(rule_values), code))
        result_inputs += [(result_id, role, bucket, key, version_id) for role, bucket, key, version_id, _ in rows]

    # One batched round trip per table (Postgres refuses COPY into tables with row-level
    # security). Each result's inputs arrive in the same transaction, which the database checks
    # at commit (results.require_inputs).
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO results.result VALUES (" + ", ".join(["%s"] * 21) + ")", results)
        cur.executemany("INSERT INTO results.result_input VALUES (%s, %s, %s, %s, %s)", result_inputs)
    return len(draws)


def _inputs(conn):
    """Every landed delivery's pinned objects, by (lab_id, delivery_id): (role, bucket, key,
    version_id, sha256). Keyed by lab too, so two labs' "D1" never mix."""
    out = {}
    for lab, delivery, bucket, key, version_id, sha in conn.execute(
            "SELECT lab_id, delivery_id, bucket, key, version_id, sha256 FROM assay.source_object ORDER BY key"):
        out.setdefault((lab, delivery), []).append(("delivery", bucket, key, version_id, sha))
    return out


def _result_id(model, rule_values, patient, drawn_at, chrono, unconfirmed, delivery, plate, well, rows):
    """A fingerprint of what produced the result, by content rather than storage version ids, so
    rebuilding from the same files under the same rules gives the same ID. The code fingerprint is
    recorded beside it, not in it: a comment edit shouldn't renumber every result."""
    basis = json.dumps([model.version, model.sha256, rule_values, patient, drawn_at.isoformat(), float(chrono),
                        unconfirmed, delivery, plate, well, sorted((role, key, sha) for role, _, key, _, sha in rows)],
                       sort_keys=True)
    return "res_" + hashlib.sha256(basis.encode()).hexdigest()[:24]
