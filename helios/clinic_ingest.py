"""Clinic files: orders, questionnaires, EHR observations.

Identifying values (names, emails, dates of birth, free text) are wrapped in Secret the
moment they're parsed and go only to the vault, encrypted. The assay side gets a patient
reference, a clinic and sex at birth, nothing more.

Minimum necessary: questionnaire lifestyle answers and EHR readings other than age are not
used by anything, so they are not stored. The raw files stay in their buckets untouched.
"""
import csv
import io
import json
import logging

from botocore.exceptions import ClientError

from helios import config, vault
from helios.secret import Secret

log = logging.getLogger(__name__)

ORDERS = (config.BUCKETS["orders"], "orders.csv")
QUESTIONNAIRE = (config.BUCKETS["intake"], "questionnaire.csv")
EHR = (config.BUCKETS["ehr"], "observations.ndjson")
EHR_AGE = "30525-0"   # LOINC: Age


def _newest_version(s3, bucket, key):
    """The newest version id, or None if the object hasn't arrived. Reads no content."""
    try:
        return s3.head_object(Bucket=bucket, Key=key)["VersionId"]
    except ClientError:
        return None


def _read(s3, conn, bucket, key, version_id):
    """Read one version of a raw clinic file. These files hold identifying details for many
    patients, so the read is recorded (who, which object, when, why) before it happens."""
    with conn.transaction():
        conn.execute("SELECT audit.record_file_read(%s, %s, %s, %s, %s)",
                     ("clinic_ingest", "load a new clinic file version into the vault and registry",
                      bucket, key, version_id))
    return s3.get_object(Bucket=bucket, Key=key, VersionId=version_id)["Body"].read()


def _loaded(conn, bucket, key, version_id):
    return conn.execute("SELECT 1 FROM assay.clinic_source WHERE bucket = %s AND key = %s AND version_id = %s",
                        (bucket, key, version_id)).fetchone() is not None


def sync(s3, conn):
    """Load any clinic file whose newest version hasn't been loaded. Orders first: a patient
    exists only once a clinic has ordered for them. Safe to run again: nothing changes."""
    for bucket, key in (ORDERS, QUESTIONNAIRE, EHR):
        version_id = _newest_version(s3, bucket, key)
        if version_id is None or _loaded(conn, bucket, key, version_id):
            continue   # nothing new: nothing is read
        if (bucket, key) != ORDERS and not _loaded_any(conn, *ORDERS):
            continue   # wait for orders
        body = _read(s3, conn, bucket, key, version_id)
        with conn.transaction():
            {ORDERS: _orders, QUESTIONNAIRE: _questionnaire, EHR: _ehr}[(bucket, key)](conn, body, bucket, key, version_id)
            conn.execute("INSERT INTO assay.clinic_source (bucket, key, version_id) VALUES (%s, %s, %s)",
                         (bucket, key, version_id))
        log.info("loaded %s/%s", bucket, key)


def loaded_versions(conn):
    """{key: version_id} of the clinic files the vault now holds: the newest version loaded of
    each, since loading a newer version overwrites what the older one stored."""
    return dict(conn.execute("""
        SELECT DISTINCT ON (key) key, version_id FROM assay.clinic_source ORDER BY key, loaded_at DESC
    """).fetchall())


def fingerprint(conn):
    """Changes whenever a clinic file version is loaded: what a delivery waiting on an order waits for."""
    return ",".join(f"{k}:{v}" for k, v in sorted(loaded_versions(conn).items()))


def _loaded_any(conn, bucket, key):
    return conn.execute("SELECT 1 FROM assay.clinic_source WHERE bucket = %s AND key = %s",
                        (bucket, key)).fetchone() is not None


def _rows(body):
    return csv.DictReader(io.StringIO(body.decode("utf-8")))


def _orders(conn, body, *_):
    for row in _rows(body):
        ref, clinic = row["patient_ref"], row["clinic_id"]
        existing = conn.execute("SELECT clinic_id FROM assay.patient WHERE patient_ref = %s", (ref,)).fetchone()
        if existing and existing[0] != clinic:
            # ADR 0002: a patient belongs to one clinic; a move is a new patient reference.
            raise ValueError(f"{ref} is already registered to another clinic")
        conn.execute("INSERT INTO assay.patient VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                     (ref, clinic, row["sex_at_birth"]))
        for field in ("legal_name", "email", "date_of_birth"):
            vault.store(conn, ref, "order", field, Secret(row[field]))


def _patients(conn):
    return dict(conn.execute("SELECT patient_ref, clinic_id FROM assay.patient").fetchall())


def _questionnaire(conn, body, bucket, key, version_id):
    patients, unmatched = _patients(conn), 0
    for row in _rows(body):
        ref = row["patient_ref"]
        if ref not in patients:
            # No clinic ordered for this person: keep nothing about them, list only the reference.
            conn.execute("INSERT INTO assay.unmatched_intake (patient_ref, bucket, key, version_id) "
                         "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING", (ref, bucket, key, version_id))
            unmatched += 1
            continue
        vault.store(conn, ref, "questionnaire", "date_of_birth", Secret(row["date_of_birth"]))
        for field in ("self_reported_conditions", "current_medications"):
            if row[field]:
                vault.store(conn, ref, "questionnaire", field, Secret(row[field]))
    if unmatched:
        log.info("%d questionnaire rows have no order; listed in assay.unmatched_intake", unmatched)


def _ehr(conn, body, *_):
    patients, skipped = _patients(conn), 0
    for line in body.decode("utf-8").splitlines():
        if not line.strip():
            continue
        obs = json.loads(line)
        ref = obs["patient_ref"]
        # A clinic's EHR may only add to its own patients.
        if patients.get(ref) != obs["source_system"].removeprefix("ehr-").upper():
            skipped += 1
            continue
        when = obs["effective_date"]
        if obs["code"] == EHR_AGE:
            vault.store(conn, ref, "ehr", "age_years", Secret(str(obs["value"])), item=when)
        if obs.get("note"):
            vault.store(conn, ref, "ehr", "note", Secret(obs["note"]), item=f"{when}|{obs['code']}")
    if skipped:
        log.info("%d EHR observations skipped: no order, or sent by another clinic", skipped)
