"""Results: one biological age per draw, never changed, always traceable to its inputs."""
from datetime import datetime, timezone

import psycopg
import pytest

from helios import db, model as models, report, rules, scoring


def test_a_failed_well_is_not_measurable_never_a_number(scored):
    (status, age, gap, percentile) = scored.execute("""
        SELECT r.status, r.biological_age, r.age_gap, r.gap_percentile
        FROM results.result r JOIN assay.draw d USING (draw_key)
        WHERE d.patient_ref = 'PT-1009' AND r.model_version = 'age-v1' ORDER BY d.drawn_at DESC LIMIT 1
    """).fetchone()
    assert (status, age, gap, percentile) == ("not_measurable", None, None, None)


def test_a_result_with_no_record_of_its_inputs_is_impossible(scored):
    """Copy a real result under a new ID, without its inputs: the database refuses at commit."""
    with pytest.raises(psycopg.errors.RaiseException, match="no record of its inputs"):
        with scored.transaction():
            scored.execute("""
                INSERT INTO results.model SELECT 'age-test', artifact_sha256, cohort_version, cohort_bucket,
                    cohort_key, cohort_object_version, cohort_sha256, held_out_mae, interval_coverage, code_version
                FROM results.model WHERE model_version = 'age-v1';
                INSERT INTO results.plate_offset SELECT 'age-test', plate_id, baseline_delivery, offset_years, materials
                FROM results.plate_offset WHERE model_version = 'age-v1';
                INSERT INTO results.result SELECT 'res_no_inputs', 'age-test', draw_key, sample_key, patient_ref,
                    clinic_id, status, chronological_age, biological_age, interval_low, interval_high, age_gap,
                    gap_percentile, cohort_version, plate_id, plate_offset, low_confidence,
                    low_confidence_reasons, age_unconfirmed, rules, scoring_code_sha256
                FROM results.result WHERE model_version = 'age-v1' LIMIT 1;
            """)


@pytest.mark.parametrize("user", ["model", "admin"])
@pytest.mark.parametrize("change", ["UPDATE results.result SET biological_age = 30",
                                    "DELETE FROM results.result",
                                    "UPDATE results.result_input SET version_id = 'other'",
                                    "UPDATE results.plate_offset SET offset_years = 0",
                                    "TRUNCATE results.result CASCADE"])
def test_a_stored_result_can_never_change(scored, user, change):
    """Not the scoring user, and not even the database owner: results are added, never changed."""
    with db.connect(user) as conn, pytest.raises(psycopg.Error, match="permission denied|never changed"):
        conn.execute(change)


def test_only_the_three_real_changes_are_reported(scored):
    """25 repeat patients show raw gap changes of 3+ years; only 3 were measured comparably.
    (Found independently from the raw CSVs before this code existed.)"""
    repeats = [p for (p,) in scored.execute(
        "SELECT patient_ref FROM assay.draw GROUP BY patient_ref HAVING count(*) > 1 ORDER BY 1")]
    verdicts = {p: [c["verdict"] for c in report.patient_report(scored, p, "age-v1")["comparisons"]]
                for p in repeats}
    assert sorted(p for p, v in verdicts.items() if "change" in v) == ["PT-1014", "PT-1020", "PT-1043"]

    (pt1026,) = report.patient_report(scored, "PT-1026", "age-v1")["comparisons"]
    assert pt1026["verdict"] == "not_comparable"
    assert pt1026["age_gap_change"] is None                     # no number to draw a trend line from
    offsets = pt1026["plate_offsets"]
    assert abs(offsets["earlier"]["value"]) < 1.5 and offsets["later"]["value"] > 1.5   # P1-B vs P2-A


def test_the_v2_backfill_never_touches_a_v1_result(scored):
    def v1():
        return scored.execute("""
            SELECT r.*, array_agg(i.* ORDER BY i.key) FROM results.result r JOIN results.result_input i USING (result_id)
            WHERE r.model_version = 'age-v1' GROUP BY r.result_id ORDER BY r.result_id""").fetchall()
    before = v1()

    added, seconds = scoring.score(scored, "age-v2", batch=7)   # many batches, as a real backfill would run

    assert v1() == before
    assert added == len(before) == 120          # every draw (PT-1009's failed well too), under its own version
    assert scoring.score(scored, "age-v2")[0] == 0                              # and only once


def test_a_result_records_the_rules_and_code_it_was_scored_with(scored):
    (result_id,) = scored.execute("SELECT result_id FROM results.result WHERE model_version = 'age-v1' "
                                  "AND status = 'measured' LIMIT 1").fetchone()
    provenance = report.single_result(scored, result_id)["provenance"]
    assert provenance["rules"]["max_transit"] == {"value": 48, "unit": "hours"}
    assert len(provenance["scoring_code_sha256"]) == 64


def test_a_different_rule_gives_a_different_result_id():
    same = dict(rules.recorded())
    looser = same | {"max_transit": {"value": 72, "unit": "hours"}}
    args = ("PT-1000", datetime(2026, 2, 1, tzinfo=timezone.utc), 41.5, False, "LAB-01/D1", "P1-A", "A1", [])
    model = models.load("age-v1")
    assert scoring._result_id(model, same, *args) == scoring._result_id(model, dict(same), *args)
    assert scoring._result_id(model, same, *args) != scoring._result_id(model, looser, *args)


def test_a_single_result_carries_nothing_that_can_change_later(scored):
    (result_id,) = scored.execute("SELECT result_id FROM results.result LIMIT 1").fetchone()
    assert "draw_number" not in report.single_result(scored, result_id)   # shifts if an earlier draw lands late


def test_a_saturated_model_input_makes_a_result_low_confidence(scored, monkeypatch):
    """The brief: a SIG near the curve's ceiling is "compressed and unreliable". No input the model
    weighs is saturated in today's data, so flag one, inside a transaction that is rolled back."""
    model = models.load("age-v1")
    samples = [k for (k,) in scored.execute("SELECT sample_key FROM assay.sample WHERE kind = 'patient' AND passed_qc")]
    assert scoring._saturated_inputs(scored, model, samples) == set()      # today: none

    with db.connect("admin") as admin:
        with admin.transaction(force_rollback=True):
            admin.execute("""
                UPDATE assay.measurement SET saturated = true WHERE sample_key = %s AND unit = 'SIG'
                AND analyte_key = (SELECT analyte_key FROM assay.analyte WHERE analyte_name = %s)
            """, (samples[0], model.inputs[0]))
            assert scoring._saturated_inputs(admin, model, samples) == {samples[0]}
            fresh = models.load("age-v1")
            fresh.version = "age-saturation-check"                          # a version no draw has a result for
            monkeypatch.setattr(scoring.models, "load", lambda version: fresh)
            scoring.score(admin, fresh.version)
            reasons = admin.execute("SELECT low_confidence_reasons FROM results.result WHERE sample_key = %s "
                                    "AND model_version = %s", (samples[0], fresh.version)).fetchone()[0]
            assert "saturated_input" in reasons
