"""The two queries the storage layout is designed around.

Q_A: one patient's full history: every draw and analyte, with its flags.
     Path: draw (unique index on patient_ref, drawn_at) -> sample (index on draw_key)
           -> measurement (primary key leads with sample_key), one partition per draw month.
Q_B: one analyte across every patient at their Nth draw, with one patient's value and percentile.
     Path: measurement_by_analyte index (analyte_key, unit, sample_key) INCLUDE (value), an
           index-only scan in every partition, then sample and draw by key.

Run as the model user: analytics code, which can't reach identity data.
"""

PATIENT_HISTORY = """
SELECT n.draw_number, d.drawn_at, s.delivery_id, s.plate_id, s.passed_qc,
       a.analyte_name, m.unit, m.value, m.blank_reason, m.above_ulod, m.saturated
FROM assay.draw d
JOIN assay.draw_number n USING (draw_key)
JOIN assay.sample s ON s.draw_key = d.draw_key
JOIN assay.measurement m ON m.sample_key = s.sample_key AND m.run_month = s.run_month
JOIN assay.analyte a USING (analyte_key)
WHERE d.patient_ref = %(patient)s
ORDER BY d.drawn_at, a.analyte_key, m.unit
"""

ANALYTE_AT_DRAW = """
WITH everyone AS (
    SELECT d.patient_ref, m.value, m.blank_reason
    FROM assay.measurement m
    JOIN assay.sample s ON s.sample_key = m.sample_key AND s.run_month = m.run_month
    JOIN assay.draw d ON d.draw_key = s.draw_key
    JOIN assay.draw_number n ON n.draw_key = d.draw_key
    WHERE m.analyte_key = (SELECT analyte_key FROM assay.analyte WHERE analyte_name = %(analyte)s)
      AND m.unit = 'pgML' AND s.passed_qc AND n.draw_number = %(draw)s
), ranked AS (
    -- Below the lower limit is information: lower than anything measured, so it ranks first
    -- (tied), rather than being dropped or counted as zero.
    SELECT patient_ref, value, blank_reason,
           percent_rank() OVER (ORDER BY value NULLS FIRST) AS percentile,
           count(*) OVER () AS patients
    FROM everyone
)
SELECT patient_ref, value, blank_reason, round((100 * percentile)::numeric, 1) AS percentile, patients
FROM ranked WHERE patient_ref = %(patient)s
"""


def patient_history(conn, patient_ref):
    return conn.execute(PATIENT_HISTORY, {"patient": patient_ref}).fetchall()


def analyte_at_draw(conn, analyte, draw_number, patient_ref):
    row = conn.execute(ANALYTE_AT_DRAW, {"analyte": analyte, "draw": draw_number, "patient": patient_ref}).fetchone()
    if row is None:
        return None
    patient, value, blank, percentile, patients = row
    return {"patient_ref": patient,
            "value": None if value is None else {"amount": value, "unit": "pg/mL"},
            "blank_reason": blank, "percentile": float(percentile), "of_patients": patients}
