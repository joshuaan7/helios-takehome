-- The audit log of every read of an identifying detail: who, what, when, why.
--
-- Not derived from anything, so a rebuild never drops it: this file only creates what is
-- missing. Rows are added, never changed or deleted. No application user can read it;
-- identity.read() is the only thing that writes to it.

CREATE SCHEMA IF NOT EXISTS audit;
REVOKE ALL ON SCHEMA audit FROM PUBLIC;

CREATE TABLE IF NOT EXISTS audit.access_log (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at           timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor        text NOT NULL,                       -- the person or job, as stated
    db_user      text NOT NULL DEFAULT session_user,  -- the login actually used, not stated
    purpose      text NOT NULL CHECK (length(purpose) > 0),
    patient_ref  text NOT NULL,
    source       text NOT NULL,
    field        text NOT NULL
);

CREATE OR REPLACE FUNCTION audit.refuse_edits() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'the access log cannot be changed or deleted';
END $$;
CREATE OR REPLACE TRIGGER access_log_is_append_only BEFORE UPDATE OR DELETE ON audit.access_log
  FOR EACH ROW EXECUTE FUNCTION audit.refuse_edits();
CREATE OR REPLACE TRIGGER access_log_cannot_be_truncated BEFORE TRUNCATE ON audit.access_log
  FOR EACH STATEMENT EXECUTE FUNCTION audit.refuse_edits();
