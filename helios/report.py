"""A patient's report: what a clinic sees. Built only from stored results, so it never changes
for the same model version.

Two product rules decide what a change between draws means:
  - Two draws are comparable only when their plates' reference materials read within 1.5 years
    of each other (each plate's offset from the baseline delivery, stored on the result).
    Otherwise the report says they can't be compared, gives both offsets, and gives no change.
  - Between comparable draws, an age-gap change under 3 years is no change.

Every number carries its unit, and every percentile its cohort version.
"""
COMPARABLE_WITHIN = 1.5   # years between two plates' reference-material offsets
CHANGE_AT_LEAST = 3.0     # years of age-gap change between comparable draws

YEARS = "years"


def _years(value):
    return None if value is None else {"value": float(value), "unit": YEARS}


def _result(row, draw_number):
    (result_id, drawn_at, status, chrono, bio, low, high, gap, percentile, cohort, plate, offset,
     low_conf, reasons, unconfirmed, delivery) = row
    measured = status == "measured"
    return {
        "result_id": result_id,
        "draw_number": draw_number,
        "drawn_at": drawn_at.isoformat(),
        "status": status,
        "message": None if measured else "We could not measure this draw: the sample failed the lab's quality check.",
        "biological_age": _years(bio),
        "interval_80": {"low": float(low), "high": float(high), "unit": YEARS} if measured else None,
        "chronological_age": _years(chrono),
        "age_gap": _years(gap),
        "gap_percentile": {"value": float(percentile), "unit": "percentile", "cohort_version": cohort}
        if measured else None,
        "qc": {"low_confidence": low_conf, "reasons": list(reasons), "age_unconfirmed": unconfirmed},
        "plate": {"delivery_id": delivery, "plate_id": plate, "reference_offset": _years(offset)},
    }


def compare(earlier, later):
    """The verdict between two results of the same patient, with the numbers behind it."""
    out = {"earlier_result_id": earlier["result_id"], "later_result_id": later["result_id"],
           "plate_offsets": {"earlier": earlier["plate"]["reference_offset"],
                             "later": later["plate"]["reference_offset"]},
           "comparable_within": {"value": COMPARABLE_WITHIN, "unit": YEARS},
           "change_at_least": {"value": CHANGE_AT_LEAST, "unit": YEARS},
           "age_gap_change": None}
    if "not_measurable" in (earlier["status"], later["status"]):
        return out | {"verdict": "not_measurable", "why": "One of the two draws could not be measured."}
    a, b = earlier["plate"]["reference_offset"], later["plate"]["reference_offset"]
    if a is None or b is None:
        return out | {"verdict": "not_comparable",
                      "why": "A plate had too few reference materials to tell how it was measured."}
    apart = round(abs(b["value"] - a["value"]), 2)
    out["plate_offset_difference"] = _years(apart)
    if apart > COMPARABLE_WITHIN:
        return out | {"verdict": "not_comparable",
                      "why": f"The reference materials read {apart:.1f} years apart on the two plates, more than "
                             f"{COMPARABLE_WITHIN:.1f}: a difference between these draws could be the plate, not "
                             "the patient."}
    change = round(later["age_gap"]["value"] - earlier["age_gap"]["value"], 2)
    out["age_gap_change"] = _years(change)
    if abs(change) < CHANGE_AT_LEAST:
        return out | {"verdict": "no_change",
                      "why": f"The age gap moved {abs(change):.1f} years, under the {CHANGE_AT_LEAST:.0f}-year "
                             "threshold."}
    return out | {"verdict": "change",
                  "why": f"The age gap moved {abs(change):.1f} years ({'older' if change > 0 else 'younger'}) "
                         "between draws measured comparably."}


def patient_report(conn, patient_ref, model_version):
    """None when there is no such patient for this connection (row-level security makes another
    clinic's patient indistinguishable from one that doesn't exist)."""
    rows = conn.execute("""
        SELECT r.result_id, d.drawn_at, r.status, r.chronological_age, r.biological_age, r.interval_low,
               r.interval_high, r.age_gap, r.gap_percentile, r.cohort_version, r.plate_id, r.plate_offset,
               r.low_confidence, r.low_confidence_reasons, r.age_unconfirmed, s.delivery_id
        FROM results.result r
        JOIN assay.draw d USING (draw_key)
        JOIN assay.sample s USING (sample_key)
        WHERE r.patient_ref = %s AND r.model_version = %s
        ORDER BY d.drawn_at
    """, (patient_ref, model_version)).fetchall()
    if not rows:
        return None
    trajectory = [_result(row, n) for n, row in enumerate(rows, start=1)]
    measured = [r for r in trajectory if r["status"] == "measured"]
    return {
        "patient_ref": patient_ref,
        "model_version": model_version,
        "current": measured[-1] if measured else None,
        "trajectory": trajectory,
        "comparisons": [compare(a, b) for a, b in zip(trajectory, trajectory[1:])],
    }


def single_result(conn, result_id):
    """One result, which never changes, with its provenance back to the source objects.
    None when there is no such result for this connection."""
    row = conn.execute("""
        SELECT r.result_id, d.drawn_at, r.status, r.chronological_age, r.biological_age, r.interval_low,
               r.interval_high, r.age_gap, r.gap_percentile, r.cohort_version, r.plate_id, r.plate_offset,
               r.low_confidence, r.low_confidence_reasons, r.age_unconfirmed, s.delivery_id,
               r.patient_ref, r.model_version, d.age_sources,
               (SELECT count(*) FROM results.result r2 JOIN assay.draw d2 ON d2.draw_key = r2.draw_key
                WHERE r2.patient_ref = r.patient_ref AND r2.model_version = r.model_version
                  AND d2.drawn_at <= d.drawn_at),
               m.artifact_sha256, m.code_version, m.held_out_mae, m.interval_coverage, m.cohort_bucket,
               m.cohort_key, m.cohort_object_version, m.cohort_sha256, o.baseline_delivery, o.materials
        FROM results.result r
        JOIN assay.draw d USING (draw_key)
        JOIN assay.sample s USING (sample_key)
        JOIN results.model m USING (model_version)
        JOIN results.plate_offset o ON o.model_version = r.model_version AND o.plate_id = r.plate_id
        WHERE r.result_id = %s
    """, (result_id,)).fetchone()
    if row is None:
        return None
    (patient, version, age_sources, draw_number, artifact, code, mae, coverage, c_bucket, c_key, c_version,
     c_sha, baseline, materials) = row[16:]
    inputs = conn.execute("""
        SELECT i.role, i.bucket, i.key, i.version_id, o.sha256 FROM results.result_input i
        JOIN assay.source_object o USING (bucket, key, version_id)
        WHERE i.result_id = %s ORDER BY i.role, i.key
    """, (result_id,)).fetchall()
    return {
        "patient_ref": patient,
        "model_version": version,
        **_result(row[:16], draw_number),
        "provenance": {
            "model": {"version": version, "artifact_sha256": artifact, "code_version": code,
                      "held_out_mae": _years(mae), "interval_coverage": {"value": round(100 * float(coverage), 1), "unit": "percent"}},
            "cohort": {"version": row[9], "bucket": c_bucket, "key": c_key, "object_version": c_version,
                       "sha256": c_sha},
            "lab_objects": [{"role": r, "bucket": b, "key": k, "version_id": v, "sha256": h}
                            for r, b, k, v, h in inputs],
            "chronological_age_from": [{"key": k, "version_id": v} for k, v in sorted(age_sources.items())],
            "plate_offset": {"baseline_delivery": baseline, "reference_materials": materials},
        },
    }
