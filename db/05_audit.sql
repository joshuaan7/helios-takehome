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

-- Every read of a raw clinic file (orders, questionnaire, EHR), which hold names, birth dates and
-- notes for many patients at once. Recorded before the file is read, one row per file version
-- read: who, which object, when, why. Append-only, like access_log. In AWS, CloudTrail S3 data
-- events would also record each GetObject; the purpose still needs a record of our own.
CREATE TABLE IF NOT EXISTS audit.file_read (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor       text NOT NULL,
    db_user     text NOT NULL DEFAULT session_user,
    purpose     text NOT NULL CHECK (length(purpose) > 0),
    bucket      text NOT NULL,
    key         text NOT NULL,
    version_id  text NOT NULL
);
CREATE OR REPLACE TRIGGER file_read_is_append_only BEFORE UPDATE OR DELETE ON audit.file_read
  FOR EACH ROW EXECUTE FUNCTION audit.refuse_edits();
CREATE OR REPLACE TRIGGER file_read_cannot_be_truncated BEFORE TRUNCATE ON audit.file_read
  FOR EACH STATEMENT EXECUTE FUNCTION audit.refuse_edits();

CREATE OR REPLACE FUNCTION audit.record_file_read(p_actor text, p_purpose text, p_bucket text, p_key text,
                                                  p_version text)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = audit, pg_temp AS $$
  INSERT INTO audit.file_read (actor, purpose, bucket, key, version_id, db_user)
  VALUES (p_actor, p_purpose, p_bucket, p_key, p_version, session_user);
$$;
REVOKE ALL ON FUNCTION audit.record_file_read(text, text, text, text, text) FROM PUBLIC;
GRANT USAGE ON SCHEMA audit TO helios_ingest;   -- to call the function; it still can't read either table
GRANT EXECUTE ON FUNCTION audit.record_file_read(text, text, text, text, text) TO helios_ingest;
