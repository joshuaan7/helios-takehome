-- Results: one biological age per draw per model version. Rows are added, never changed.
--
-- A new model version goes live by adding rows under its own name; it can't touch an old one.
-- Rebuilding reproduces every row exactly: models are frozen files (models/*.json), inputs are
-- pinned object versions, and result IDs are fingerprints of what went in.

-- A model version as it was loaded: the frozen file's fingerprint and the cohort it ranks against.
CREATE TABLE results.model (
    model_version     text PRIMARY KEY,
    artifact_sha256   text NOT NULL,      -- fingerprint of models/<version>.json
    cohort_version    text NOT NULL,      -- the frozen research cohort every percentile ranks in
    cohort_bucket     text NOT NULL,
    cohort_key        text NOT NULL,
    cohort_object_version text NOT NULL,  -- the research file's S3 version id when trained
    cohort_sha256     text NOT NULL,
    held_out_mae      numeric(4, 2) NOT NULL,   -- years, nested cross-validation by participant
    interval_coverage numeric(4, 3) NOT NULL,   -- share of held-out true ages inside the 80% interval
    code_version      text NOT NULL             -- git commit that trained it
);

-- How far a plate's reference materials read from the baseline delivery, as this model sees them.
-- Technical, never biology: the same material is on every plate.
CREATE TABLE results.plate_offset (
    model_version      text NOT NULL REFERENCES results.model,
    plate_id           text NOT NULL REFERENCES assay.plate,
    baseline_delivery  text NOT NULL,              -- the first delivery on the training reagent lot (D1)
    offset_years       numeric(5, 2),              -- median over materials; NULL when too few were measured
    materials          smallint NOT NULL,          -- how many of the 16 the median is over
    PRIMARY KEY (model_version, plate_id)
);

CREATE TYPE results.status AS ENUM ('measured', 'not_measurable');

CREATE TABLE results.result (
    result_id          text PRIMARY KEY,           -- fingerprint of model, draw and inputs: stable across rebuilds
    model_version      text NOT NULL REFERENCES results.model,
    draw_key           bigint NOT NULL REFERENCES assay.draw,
    sample_key         int NOT NULL REFERENCES assay.sample,
    patient_ref        text NOT NULL,
    clinic_id          text NOT NULL,              -- for row-level security
    status             results.status NOT NULL,
    chronological_age  numeric(5, 2) NOT NULL,     -- years, from the draw (ADR 0001)
    biological_age     numeric(5, 2),              -- years
    interval_low       numeric(5, 2),              -- 80% interval on biological age, years
    interval_high      numeric(5, 2),
    age_gap            numeric(5, 2),              -- biological minus chronological, years
    gap_percentile     numeric(4, 1),              -- 0-100, in cohort_version
    cohort_version     text NOT NULL,
    plate_id           text NOT NULL,
    plate_offset       numeric(5, 2),              -- copied from plate_offset: the result carries its own evidence
    low_confidence     boolean NOT NULL,
    low_confidence_reasons text[] NOT NULL,
    age_unconfirmed    boolean NOT NULL,
    rules              jsonb NOT NULL,             -- the rule values it was scored under (rules.recorded())
    scoring_code_sha256 text NOT NULL,             -- fingerprint of the code that scored it
    UNIQUE (draw_key, model_version),
    FOREIGN KEY (model_version, plate_id) REFERENCES results.plate_offset,
    FOREIGN KEY (draw_key, patient_ref, clinic_id) REFERENCES assay.draw (draw_key, patient_ref, clinic_id),
    -- A failed well never shows a number or a zero; a measured one always has all of them.
    CHECK ((status = 'measured') = (biological_age IS NOT NULL)),
    CHECK ((status = 'measured') = (age_gap IS NOT NULL AND gap_percentile IS NOT NULL
                                    AND interval_low IS NOT NULL AND interval_high IS NOT NULL)),
    CHECK (low_confidence = (cardinality(low_confidence_reasons) > 0))
);
CREATE INDEX result_by_patient ON results.result (patient_ref, model_version);

-- The exact source objects each result was computed from.
CREATE TABLE results.result_input (
    result_id   text NOT NULL REFERENCES results.result,
    role        text NOT NULL CHECK (role IN ('delivery', 'reference_baseline')),
    bucket      text NOT NULL,
    key         text NOT NULL,
    version_id  text NOT NULL,
    PRIMARY KEY (result_id, bucket, key, version_id),
    FOREIGN KEY (bucket, key, version_id) REFERENCES assay.source_object (bucket, key, version_id)
);

-- A result with no record of its inputs is impossible: checked when the transaction commits,
-- so a result and its inputs are written together or not at all.
CREATE FUNCTION results.require_inputs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM results.result_input i
                 WHERE i.result_id = NEW.result_id AND i.role = 'delivery') THEN
    RAISE EXCEPTION 'result % has no record of its inputs', NEW.result_id;
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER result_has_inputs AFTER INSERT ON results.result
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION results.require_inputs();

-- Added, never changed: no application user is granted UPDATE or DELETE, and these triggers
-- stop everyone else, the database owner included. Rebuild recreates the schema from scratch
-- and reproduces the same rows; it never edits one.
CREATE FUNCTION results.refuse_changes() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'results are never changed: add a new model version instead';
END $$;
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['model', 'plate_offset', 'result', 'result_input'] LOOP
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON results.%I
                    FOR EACH ROW EXECUTE FUNCTION results.refuse_changes()', t || '_never_changes', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON results.%I
                    FOR EACH STATEMENT EXECUTE FUNCTION results.refuse_changes()', t || '_never_truncated', t);
  END LOOP;
END $$;

GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA results TO helios_model;
GRANT SELECT ON ALL TABLES IN SCHEMA results TO helios_api;
GRANT USAGE ON TYPE results.status TO helios_model, helios_api;
