"""The two queries the layout is designed around: Q_A (one patient's history) and Q_B (one analyte
across every patient at draw N)."""
import pandas as pd

from helios import config, db, pipeline, queries, scoring


def test_draws_are_numbered_by_when_they_were_drawn_not_when_they_landed(clinic, lab, conn):
    lab("D2")                                     # D2 lands first, as DATA.md warns it can
    pipeline.sweep_once(conn)
    lab("D1")
    pipeline.sweep_once(conn)
    with db.connect("model") as model_conn:        # Q_A runs as analytics code
        numbers = {(r.draw_number, r.delivery_id) for r in queries.patient_history(model_conn, "PT-1014")}
    assert numbers == {(1, "D1"), (2, "D2")}


def test_patient_history_carries_each_draws_result(clinic, lab, conn):
    lab("D1")
    pipeline.sweep_once(conn)
    with db.connect("model") as model_conn:
        scoring.score(model_conn, "age-v1")
        rows = queries.patient_history(model_conn, "PT-1014")
    assert len(rows) == 2000                      # 1,000 analytes x 2 units, one draw so far
    assert {(r.model_version, r.status) for r in rows} == {("age-v1", "measured")}
    assert all(r.result_id.startswith("res_") and r.biological_age is not None for r in rows)


def first_draw_percentile(analyte, patient):
    """Computed straight from the lab's CSV files, not through the database."""
    wells = []
    for delivery in ("D1", "D2"):
        folder = config.DATA / "deliveries" / delivery
        samples = pd.read_csv(folder / "samples.csv")
        results = pd.read_csv(folder / "results.csv", usecols=["sample_id", "pass_qc", f"{analyte} [pgML]"])
        wells.append(samples.merge(results, on="sample_id"))
    wells = pd.concat(wells).dropna(subset=["patient_ref"]).sort_values("draw_datetime")
    first = wells.groupby("patient_ref").head(1)
    first = first[first["pass_qc"] == 1]
    value = first[f"{analyte} [pgML]"].fillna(-1)   # below the lower limit ranks lowest, tied
    rank = value.rank(method="min") - 1
    return round(100 * rank[first["patient_ref"] == patient].iloc[0] / (len(first) - 1), 1), len(first)


def test_analyte_at_draw_ranks_a_patient_among_everyone_at_that_draw(clinic, lab, conn):
    lab("D1")
    lab("D2")
    pipeline.sweep_once(conn)
    analyte = pd.read_csv(config.DATA / "deliveries" / "D1" / "analytes.csv")["analyte_name"].iloc[0]
    expected_percentile, patients = first_draw_percentile(analyte, "PT-1014")
    got = queries.analyte_at_draw(conn, analyte, 1, "PT-1014")
    assert (got["percentile"], got["of_patients"]) == (expected_percentile, patients)
