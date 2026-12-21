-- Assay data: what the lab measured. No identifying details live here.
--
-- Impossible, not just unlikely (each enforced by the database itself):
--   two rows for the same sample, analyte and unit  -> measurement primary key
--   a measurement for a sample nobody registered    -> measurement -> sample -> draw -> patient foreign keys
--   a blank value with no reason                    -> measurement CHECK
-- (A result with no record of its inputs is ruled out in 40_results.sql.)

CREATE TYPE assay.unit AS ENUM ('SIG', 'pgML');
CREATE TYPE assay.blank_reason AS ENUM (
    'below_llod',   -- the well passed, the concentration was below the lowest the lab reports
    'failed_well'   -- the well failed QC: nothing was measured at all
);

-- The panel, from analytes.csv (identical in every delivery).
CREATE TABLE assay.analyte (
    analyte_key    smallint PRIMARY KEY,
    analyte_name   text NOT NULL UNIQUE,
    uniprot_id     text NOT NULL,
    gene_id        text NOT NULL,
    sig_max_4pl    double precision NOT NULL,  -- the calibration curve's ceiling, in SIG
    pgml_llod      double precision NOT NULL,  -- lowest concentration reported
    pgml_ulod      double precision NOT NULL,  -- highest concentration the curve can be trusted for
    panel_version  int NOT NULL
);

CREATE TABLE assay.plate (
    plate_id     text PRIMARY KEY,
    lab_id       text NOT NULL,
    delivery_id  text NOT NULL,
    reagent_lot  text NOT NULL,
    run_date     date NOT NULL,
    FOREIGN KEY (lab_id, delivery_id) REFERENCES assay.delivery
);

-- The patient registry: a reference and a clinic, nothing that identifies anyone.
-- Filled from orders, so a patient exists only if a clinic ordered a kit for them.
CREATE TABLE assay.patient (
    patient_ref   text PRIMARY KEY,
    clinic_id     text NOT NULL,
    sex_at_birth  text NOT NULL CHECK (sex_at_birth IN ('F', 'M')),
    UNIQUE (patient_ref, clinic_id)
);

-- The exact version of each clinic file loaded (orders, questionnaire, EHR).
CREATE TABLE assay.clinic_source (
    bucket      text NOT NULL,
    key         text NOT NULL,
    version_id  text NOT NULL,
    loaded_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (bucket, key, version_id)
);

-- One at-home blood collection. Age at draw is the only thing derived from a date of birth.
CREATE TABLE assay.draw (
    draw_key         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    patient_ref      text NOT NULL,
    clinic_id        text NOT NULL,              -- copied for row-level security; the FK keeps it honest
    drawn_at         timestamptz NOT NULL,
    received_at      timestamptz NOT NULL,
    hemolysis_index  double precision NOT NULL,
    age_at_draw      numeric(5, 2) NOT NULL,
    age_unconfirmed  boolean NOT NULL,           -- questionnaire or EHR disagrees by over a year (ADR 0001)
    age_sources      jsonb NOT NULL,             -- object versions the age was computed from
    draw_number      smallint NOT NULL CHECK (draw_number > 0),  -- 1st, 2nd... by drawn_at, not by landing
    UNIQUE (patient_ref, drawn_at),
    -- Checked at commit: a draw that lands late but was drawn earlier shifts the later ones up.
    UNIQUE (patient_ref, draw_number) DEFERRABLE INITIALLY DEFERRED,
    UNIQUE (draw_key, patient_ref, clinic_id),   -- lets results copy the patient and clinic, checked
    FOREIGN KEY (patient_ref, clinic_id) REFERENCES assay.patient (patient_ref, clinic_id)
);

-- Q_B starts from every patient's Nth draw.
CREATE INDEX draw_by_number ON assay.draw (draw_number) INCLUDE (draw_key);

-- What one well held in one delivery.
CREATE TABLE assay.sample (
    sample_key             int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lab_id                 text NOT NULL,
    delivery_id            text NOT NULL,
    sample_id              text NOT NULL,        -- the lab's id, unique within a delivery only
    plate_id               text NOT NULL REFERENCES assay.plate,
    well                   text NOT NULL,
    kind                   text NOT NULL CHECK (kind IN ('patient', 'reference', 'empty')),
    draw_key               bigint REFERENCES assay.draw,
    reference_material_id  text,
    passed_qc              boolean NOT NULL,
    qc_comment             text,
    run_month              date NOT NULL,        -- the measurement partition this sample's rows live in
    UNIQUE (lab_id, delivery_id, sample_id),
    UNIQUE (sample_key, run_month),
    UNIQUE (plate_id, well),
    CHECK ((kind = 'patient') = (draw_key IS NOT NULL)),
    CHECK ((kind = 'reference') = (reference_material_id IS NOT NULL)),
    FOREIGN KEY (lab_id, delivery_id) REFERENCES assay.delivery
);

-- Q_A goes from a patient's draws to their samples through this.
CREATE INDEX sample_by_draw ON assay.sample (draw_key);

-- One analyte, in one unit, in one well. Partitioned by month of the lab run: rows are only
-- ever appended, each month's indexes stay small, and old months can be archived whole.
CREATE TABLE assay.measurement (
    sample_key    int NOT NULL,
    run_month     date NOT NULL,
    analyte_key   smallint NOT NULL REFERENCES assay.analyte,
    unit          assay.unit NOT NULL,
    value         double precision,
    blank_reason  assay.blank_reason,
    above_ulod    boolean NOT NULL,   -- pgML above the curve's trusted range
    saturated     boolean NOT NULL,   -- SIG within 5% of the curve's ceiling: compressed, unreliable
    -- The primary key must include the partition column. The foreign key below ties each
    -- sample to one month, so this still means one row per sample, analyte and unit.
    PRIMARY KEY (sample_key, analyte_key, unit, run_month),
    FOREIGN KEY (sample_key, run_month) REFERENCES assay.sample (sample_key, run_month),
    CHECK ((value IS NULL) = (blank_reason IS NOT NULL))
) PARTITION BY RANGE (run_month);

-- Query A (one patient's full history) uses the primary key: sample first.
-- Query B (one analyte across every patient) uses this one: analyte first, value carried along.
CREATE INDEX measurement_by_analyte ON assay.measurement (analyte_key, unit, sample_key) INCLUDE (value);

DO $$
DECLARE m date := date '2026-01-01';
BEGIN
  WHILE m < date '2028-01-01' LOOP
    EXECUTE format('CREATE TABLE assay.measurement_%s PARTITION OF assay.measurement FOR VALUES FROM (%L) TO (%L)',
                   to_char(m, 'YYYY_MM'), m, m + interval '1 month');
    m := m + interval '1 month';
  END LOOP;
END $$;
CREATE TABLE assay.measurement_other PARTITION OF assay.measurement DEFAULT;  -- never silently lost

-- Questionnaires no clinic ordered for: a reference and where it came from, nothing else.
CREATE TABLE assay.unmatched_intake (
    patient_ref    text NOT NULL,
    bucket         text NOT NULL,
    key            text NOT NULL,
    version_id     text NOT NULL,
    first_seen_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (patient_ref, key)
);

GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA assay TO helios_ingest;
GRANT UPDATE ON assay.delivery TO helios_ingest;
GRANT UPDATE (draw_number) ON assay.draw TO helios_ingest;   -- only to renumber after a late, earlier draw
GRANT SELECT ON ALL TABLES IN SCHEMA assay TO helios_model, helios_api;
