"""Results: one biological age per draw, never changed, always traceable to its inputs."""
import psycopg
import pytest

from helios import config, db, pipeline, report, scoring, storage_setup


@pytest.fixture(scope="module")
def scored():
    """D1 and D2 landed and scored by age-v1, once for the whole module."""
    storage_setup.empty_buckets()
    db.rebuild()
    s3 = storage_setup.s3("fixture")
    for folder, bucket in (("clinic-orders", "orders"), ("intake", "intake"), ("ehr", "ehr")):
        for path in sorted((config.DATA / folder).iterdir()):
            s3.put_object(Bucket=config.BUCKETS[bucket], Key=path.name, Body=path.read_bytes(),
                          ChecksumAlgorithm="SHA256")
    for delivery in ("D1", "D2"):
        for path in sorted((config.DATA / "deliveries" / delivery).iterdir()):
            s3.put_object(Bucket=config.BUCKETS["lab"], Key=f"{config.LAB_PREFIX}{delivery}/{path.name}",
                          Body=path.read_bytes(), ChecksumAlgorithm="SHA256")
    with db.connect("ingest") as conn:
        pipeline.sweep_once(conn)
    with db.connect("model") as conn:
        scoring.score(conn, "age-v1")
        yield conn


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
                    low_confidence_reasons, age_unconfirmed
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

    added, seconds = scoring.score(scored, "age-v2")

    assert v1() == before
    assert added == len(before) == 120          # every draw (PT-1009's failed well too), under its own version
    assert scoring.score(scored, "age-v2")[0] == 0                              # and only once
