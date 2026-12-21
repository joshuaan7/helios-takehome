"""The two queries the storage layout is designed around.

Q_A: one patient's full history: every draw and analyte, with its flags and each draw's result
     (the live model version).
     Path: draw (unique index on patient_ref, drawn_at) -> sample (index on draw_key)
           -> measurement (primary key leads with sample_key), one partition per draw month;
           result by (draw_key, model_version).
Q_B: one analyte across every patient at their Nth draw, with one patient's value and percentile.
     Path: measurement_by_analyte index (analyte_key, unit, sample_key) INCLUDE (value), an
           index-only sweep in every partition, hash-joined to the draws numbered N
           (draw_by_number index) and their samples.

Both measured at 50M rows by scripts/scale_test.py.

Run as the model user: analytics code, which can't reach identity data.
"""

from psycopg.rows import namedtuple_row

from helios.rules import LIVE_MODEL

PATIENT_HISTORY = """
SELECT d.draw_number, d.drawn_at, s.delivery_id, s.plate_id, s.passed_qc,
       a.analyte_name, m.unit, m.value, m.blank_reason, m.above_ulod, m.saturated,
       r.model_version, r.result_id, r.status, r.biological_age, r.age_gap, r.gap_percentile, r.low_confidence
FROM assay.draw d
JOIN assay.sample s ON s.draw_key = d.draw_key
LEFT JOIN results.result r ON r.draw_key = d.draw_key AND r.model_version = %(model)s
JOIN assay.measurement m ON m.sample_key = s.sample_key AND m.run_month = s.run_month
JOIN assay.analyte a USING (analyte_key)
WHERE d.patient_ref = %(patient)s
ORDER BY d.drawn_at, a.analyte_key, m.unit
"""

ANALYTE_AT_DRAW = """
WITH analyte_values AS MATERIALIZED (
    -- One index-only sweep of this analyte's slice of measurement_by_analyte: every sample's
    -- value. Measured at 50M rows, 3x faster than one primary-key lookup per patient.
    SELECT m.sample_key, m.value FROM assay.measurement m
    WHERE m.analyte_key = (SELECT analyte_key FROM assay.analyte WHERE analyte_name = %(analyte)s)
      AND m.unit = 'pgML'
), ranked AS (
    -- Below the lower limit is information: lower than anything measured, so it ranks first
    -- (tied), rather than being dropped or counted as zero.
    SELECT d.patient_ref, v.value,
           percent_rank() OVER (ORDER BY v.value NULLS FIRST) AS percentile, count(*) OVER () AS patients
    FROM assay.draw d
    JOIN assay.sample s ON s.draw_key = d.draw_key AND s.passed_qc
    JOIN analyte_values v ON v.sample_key = s.sample_key
    WHERE d.draw_number = %(draw)s
)
-- Only passing wells are ranked, so a blank value here can only mean below the lower limit.
SELECT patient_ref, value, CASE WHEN value IS NULL THEN 'below_llod' END AS blank_reason,
       round((100 * percentile)::numeric, 1) AS percentile, patients
FROM ranked WHERE patient_ref = %(patient)s
"""


def patient_history(conn, patient_ref, model_version=LIVE_MODEL):
    with conn.cursor(row_factory=namedtuple_row) as cur:
        return cur.execute(PATIENT_HISTORY, {"patient": patient_ref, "model": model_version}).fetchall()


def analyte_at_draw(conn, analyte, draw_number, patient_ref):
    row = conn.execute(ANALYTE_AT_DRAW, {"analyte": analyte, "draw": draw_number, "patient": patient_ref}).fetchone()
    if row is None:
        return None
    patient, value, blank, percentile, patients = row
    return {"patient_ref": patient,
            "value": None if value is None else {"amount": value, "unit": "pg/mL"},
            "blank_reason": blank, "percentile": float(percentile), "of_patients": patients}
