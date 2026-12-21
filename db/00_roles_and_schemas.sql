-- Who can reach what. Each schema is a room; each database user gets keys to some rooms only.
--
--   identity  encrypted names, emails, dates of birth, free text; the audit log
--   assay     deliveries, samples, draws, measurements (no identifying details)
--   results   biological ages; rows are added, never changed
--   api       clinic key hashes, readable only through api.clinic()
--
-- helios_model and helios_api have no key to identity at all: a query there fails with
-- "permission denied", however the code is written.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'helios_ingest') THEN
    CREATE ROLE helios_ingest LOGIN PASSWORD 'ingest-local';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'helios_model') THEN
    CREATE ROLE helios_model LOGIN PASSWORD 'model-local';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'helios_api') THEN
    CREATE ROLE helios_api LOGIN PASSWORD 'api-local';
  END IF;
END $$;

DROP SCHEMA IF EXISTS identity, assay, results, api CASCADE;
CREATE SCHEMA identity;
CREATE SCHEMA assay;
CREATE SCHEMA results;
CREATE SCHEMA api;       -- which clinic a request is; see 50_api.sql

REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA identity, assay, results, api FROM PUBLIC;

GRANT USAGE ON SCHEMA identity TO helios_ingest;
GRANT USAGE ON SCHEMA assay TO helios_ingest, helios_model, helios_api;
GRANT USAGE ON SCHEMA results TO helios_model, helios_api;
