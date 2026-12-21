"""A patient's report: what a clinic sees. Built only from stored results, which never change.
The verdict between two draws is worked out here when the report is read, with today's rules.py:
change a threshold and past reports change with it, so ship that with notice, like a model.

Two product rules decide what a change between draws means (their values are in rules.py):
  - Two draws are comparable only when their plates' reference materials read within
    COMPARABLE_WITHIN_YEARS of each other (each plate's offset from the baseline delivery,
    stored on the result). Otherwise the report says they can't be compared, gives both
    offsets, and gives no change.
  - Between comparable draws, an age-gap change under CHANGE_AT_LEAST_YEARS is no change.

Every number carries its unit, and every percentile its cohort version.
"""
from psycopg.rows import dict_row

from helios.rules import CHANGE_AT_LEAST_YEARS, COMPARABLE_WITHIN_YEARS

YEARS = "years"

# What both payloads show of a result, by name.
RESULT_COLUMNS = """
    r.result_id, d.drawn_at, r.status, r.chronological_age, r.biological_age, r.interval_low,
    r.interval_high, r.age_gap, r.gap_percentile, r.cohort_version, r.plate_id, r.plate_offset,
    r.low_confidence, r.low_confidence_reasons, r.age_unconfirmed, s.delivery_id"""


def _rows(conn, sql, params):
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, params).fetchall()


def _years(value):
    return None if value is None else {"value": float(value), "unit": YEARS}


def _result(r):
    """One result as a clinic sees it. The draw's number (1st, 2nd...) is added only when the row
    has it: the report shows it, but a single result leaves it out, because it shifts when an
    earlier draw lands late and a single result never changes."""
    measured = r["status"] == "measured"
    return {
        "result_id": r["result_id"],
        **({"draw_number": r["draw_number"]} if "draw_number" in r else {}),
        "drawn_at": r["drawn_at"].isoformat(),
        "status": r["status"],
        "message": None if measured else "We could not measure this draw: the sample failed the lab's quality check.",
        "biological_age": _years(r["biological_age"]),
        "interval_80": {"low": float(r["interval_low"]), "high": float(r["interval_high"]), "unit": YEARS}
        if measured else None,
        "chronological_age": _years(r["chronological_age"]),
        "age_gap": _years(r["age_gap"]),
        "gap_percentile": {"value": float(r["gap_percentile"]), "unit": "percentile",
                           "cohort_version": r["cohort_version"]} if measured else None,
        "qc": {"low_confidence": r["low_confidence"], "reasons": list(r["low_confidence_reasons"]),
               "age_unconfirmed": r["age_unconfirmed"]},
        "plate": {"delivery_id": r["delivery_id"], "plate_id": r["plate_id"],
                  "reference_offset": _years(r["plate_offset"])},
    }


def compare(earlier, later):
    """The verdict between two results of the same patient, with the numbers behind it."""
    out = {"earlier_result_id": earlier["result_id"], "later_result_id": later["result_id"],
           "plate_offsets": {"earlier": earlier["plate"]["reference_offset"],
                             "later": later["plate"]["reference_offset"]},
           "comparable_within": {"value": COMPARABLE_WITHIN_YEARS, "unit": YEARS},
           "change_at_least": {"value": CHANGE_AT_LEAST_YEARS, "unit": YEARS},
           "age_gap_change": None}
    if "not_measurable" in (earlier["status"], later["status"]):
        return out | {"verdict": "not_measurable", "why": "One of the two draws could not be measured."}
    a, b = earlier["plate"]["reference_offset"], later["plate"]["reference_offset"]
    if a is None or b is None:
        return out | {"verdict": "not_comparable",
                      "why": "A plate had too few reference materials to tell how it was measured."}
    apart = round(abs(b["value"] - a["value"]), 2)
    out["plate_offset_difference"] = _years(apart)
    if apart > COMPARABLE_WITHIN_YEARS:
        return out | {"verdict": "not_comparable",
                      "why": f"The reference materials read {apart:.1f} years apart on the two plates, more than "
                             f"{COMPARABLE_WITHIN_YEARS:.1f}: a difference between these draws could be the plate, not "
                             "the patient."}
    change = round(later["age_gap"]["value"] - earlier["age_gap"]["value"], 2)
    out["age_gap_change"] = _years(change)
    if abs(change) < CHANGE_AT_LEAST_YEARS:
        return out | {"verdict": "no_change",
                      "why": f"The age gap moved {abs(change):.1f} years, under the {CHANGE_AT_LEAST_YEARS:.0f}-year "
                             "threshold."}
    return out | {"verdict": "change",
                  "why": f"The age gap moved {abs(change):.1f} years ({'older' if change > 0 else 'younger'}) "
                         "between draws measured comparably."}


def patient_report(conn, patient_ref, model_version):
    """None when there is no such patient for this connection (row-level security makes another
    clinic's patient indistinguishable from one that doesn't exist)."""
    rows = _rows(conn, f"""
        SELECT {RESULT_COLUMNS}, d.draw_number
        FROM results.result r
        JOIN assay.draw d USING (draw_key)
        JOIN assay.sample s USING (sample_key)
        WHERE r.patient_ref = %s AND r.model_version = %s
        ORDER BY d.drawn_at
    """, (patient_ref, model_version))
    if not rows:
        return None
    trajectory = [_result(r) for r in rows]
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
    found = _rows(conn, f"""
        SELECT {RESULT_COLUMNS},
               r.patient_ref, r.model_version, r.rules, r.scoring_code_sha256, d.age_sources,
               m.artifact_sha256, m.code_version, m.held_out_mae, m.interval_coverage, m.cohort_bucket,
               m.cohort_key, m.cohort_object_version, m.cohort_sha256, o.baseline_delivery, o.materials
        FROM results.result r
        JOIN assay.draw d USING (draw_key)
        JOIN assay.sample s USING (sample_key)
        JOIN results.model m USING (model_version)
        JOIN results.plate_offset o ON o.model_version = r.model_version AND o.plate_id = r.plate_id
        WHERE r.result_id = %s
    """, (result_id,))
    if not found:
        return None
    r = found[0]
    inputs = conn.execute("""
        SELECT i.role, i.bucket, i.key, i.version_id, o.sha256 FROM results.result_input i
        JOIN assay.source_object o USING (bucket, key, version_id)
        WHERE i.result_id = %s ORDER BY i.role, i.key
    """, (result_id,)).fetchall()
    return {
        "patient_ref": r["patient_ref"],
        "model_version": r["model_version"],
        **_result(r),
        "provenance": {
            "model": {"version": r["model_version"], "artifact_sha256": r["artifact_sha256"],
                      "code_version": r["code_version"], "held_out_mae": _years(r["held_out_mae"]),
                      "interval_coverage": {"value": round(100 * float(r["interval_coverage"]), 1), "unit": "percent"}},
            "cohort": {"version": r["cohort_version"], "bucket": r["cohort_bucket"], "key": r["cohort_key"],
                       "object_version": r["cohort_object_version"], "sha256": r["cohort_sha256"]},
            "lab_objects": [{"role": role, "bucket": b, "key": k, "version_id": v, "sha256": h}
                            for role, b, k, v, h in inputs],
            "chronological_age_from": [{"key": k, "version_id": v} for k, v in sorted(r["age_sources"].items())],
            "plate_offset": {"baseline_delivery": r["baseline_delivery"], "reference_materials": r["materials"]},
            "rules": r["rules"],
            "scoring_code_sha256": r["scoring_code_sha256"],
        },
    }
