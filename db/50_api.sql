-- What the API's database user can see: one clinic's patients, decided by the database.
--
-- Each request hands the database its clinic's secret key (set_config('helios.clinic_key')).
-- api.clinic() turns the key into a clinic using hashes the API user can't read, and row-level
-- security on every patient-scoped table compares against it. So any query, including one from
-- an endpoint that forgot to filter by clinic, sees one clinic's rows; with no key, none; and
-- code can't claim another clinic without that clinic's secret.

CREATE TABLE api.clinic_key (
    key_sha256  text PRIMARY KEY,
    clinic_id   text NOT NULL
);

CREATE FUNCTION api.clinic() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = api, pg_temp AS $$
  SELECT clinic_id FROM api.clinic_key
  WHERE key_sha256 = encode(sha256(convert_to(coalesce(current_setting('helios.clinic_key', true), ''), 'UTF8')), 'hex')
$$;
REVOKE ALL ON FUNCTION api.clinic() FROM PUBLIC;
GRANT USAGE ON SCHEMA api TO helios_api;
GRANT EXECUTE ON FUNCTION api.clinic() TO helios_api;

-- The API reads only what a report and a result's provenance need. Not measurements, not the
-- unmatched-questionnaire list, not clinic file loads, and never the identity schema.
REVOKE ALL ON ALL TABLES IN SCHEMA assay, results FROM helios_api;
GRANT SELECT ON assay.patient, assay.draw, assay.sample, assay.plate, assay.delivery, assay.source_object
  TO helios_api;
GRANT SELECT ON results.model, results.plate_offset, results.result, results.result_input TO helios_api;

-- Row-level security. Pipeline users see every row (they work across clinics, and have no API
-- surface); the API sees its clinic's. "(SELECT api.clinic())" runs once per query, not per row.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['assay.patient', 'assay.draw', 'assay.sample', 'results.result', 'results.result_input']
  LOOP
    EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY pipeline ON %s TO helios_ingest, helios_model USING (true)', t);
  END LOOP;
END $$;
CREATE POLICY one_clinic ON assay.patient TO helios_api USING (clinic_id = (SELECT api.clinic()));
CREATE POLICY one_clinic ON assay.draw TO helios_api USING (clinic_id = (SELECT api.clinic()));
CREATE POLICY one_clinic ON results.result TO helios_api USING (clinic_id = (SELECT api.clinic()));
-- Samples and inputs carry no clinic of their own: visible through a draw or result that is.
-- Reference and empty wells belong to no patient, so any clinic may see them.
CREATE POLICY one_clinic ON assay.sample TO helios_api
  USING (draw_key IS NULL OR draw_key IN (SELECT draw_key FROM assay.draw));
CREATE POLICY one_clinic ON results.result_input TO helios_api
  USING (result_id IN (SELECT result_id FROM results.result));
