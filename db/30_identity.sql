-- Identity: names, emails, dates of birth, free text. Encrypted before it arrives here.
--
-- No database user can read or write these tables directly, not even ingest. The only ways in
-- are the functions below, and identity.read writes the audit entry in the same step, so a
-- read without a record can't happen.

-- Each patient's own data key, wrapped (encrypted) by the key service. Deleting this row
-- leaves the patient's ciphertext unreadable everywhere, backups included: crypto-shredding.
CREATE TABLE identity.patient_key (
    patient_ref  text PRIMARY KEY,
    wrapped_key  bytea NOT NULL
);

CREATE TABLE identity.detail (
    patient_ref  text NOT NULL REFERENCES identity.patient_key ON DELETE CASCADE,
    source       text NOT NULL CHECK (source IN ('order', 'questionnaire', 'ehr')),
    field        text NOT NULL,
    item         text NOT NULL DEFAULT '',   -- tells repeated values apart, such as EHR notes
    ciphertext   bytea NOT NULL,
    PRIMARY KEY (patient_ref, source, field, item)
);

-- Returns the patient's wrapped key, storing the offered one if the patient has none yet.
CREATE FUNCTION identity.patient_key(p_ref text, p_offered bytea) RETURNS bytea
LANGUAGE sql SECURITY DEFINER SET search_path = identity, pg_temp AS $$
  INSERT INTO identity.patient_key VALUES (p_ref, p_offered) ON CONFLICT DO NOTHING;
  SELECT wrapped_key FROM identity.patient_key WHERE patient_ref = p_ref;
$$;

CREATE FUNCTION identity.store(p_ref text, p_source text, p_field text, p_item text, p_ciphertext bytea)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = identity, pg_temp AS $$
  INSERT INTO identity.detail VALUES (p_ref, p_source, p_field, p_item, p_ciphertext)
  ON CONFLICT (patient_ref, source, field, item) DO UPDATE SET ciphertext = EXCLUDED.ciphertext;
$$;

-- The one door out. Logs the read, then returns the encrypted values and the wrapped key.
CREATE FUNCTION identity.read(p_ref text, p_source text, p_field text, p_actor text, p_purpose text)
RETURNS TABLE (item text, wrapped_key bytea, ciphertext bytea)
LANGUAGE sql SECURITY DEFINER SET search_path = identity, pg_temp AS $$
  INSERT INTO audit.access_log (actor, purpose, patient_ref, source, field)
  VALUES (p_actor, p_purpose, p_ref, p_source, p_field);
  SELECT d.item, k.wrapped_key, d.ciphertext
  FROM identity.detail d JOIN identity.patient_key k USING (patient_ref)
  WHERE d.patient_ref = p_ref AND d.source = p_source AND d.field = p_field
  ORDER BY d.item;
$$;

REVOKE ALL ON ALL TABLES IN SCHEMA identity FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA identity FROM PUBLIC;
GRANT EXECUTE ON FUNCTION identity.patient_key(text, bytea), identity.store(text, text, text, text, bytea),
                          identity.read(text, text, text, text, text) TO helios_ingest;
