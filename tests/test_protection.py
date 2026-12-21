"""Identifying details stay behind the wall: out of logs, unreadable without an audited read."""
import csv
import os
import subprocess
import sys
import uuid

import psycopg
import pytest

from helios import config, db, vault
from helios.secret import Secret

PLANTED = ["555-0142", "Marguerite Okonjo", "mother had early-onset Parkinson's", "555-0177"]


def one_patient():
    with open(config.DATA / "clinic-orders" / "orders.csv", newline="") as f:
        row = next(r for r in csv.DictReader(f) if r["patient_ref"] == "PT-1003")
    return [row["legal_name"], row["date_of_birth"]]


# Required test 3
def test_no_identifying_details_reach_stdout_stderr_or_log_files(tmp_path):
    env = {**os.environ, "HELIOS_LAND_GAP": "0", "HELIOS_QUIET_SECONDS": "2", "HELIOS_LOG_DIR": str(tmp_path)}
    run = subprocess.run([sys.executable, "-m", "helios", "pipeline"], cwd=config.ROOT, env=env,
                         capture_output=True, text=True, timeout=600)
    assert run.returncode == 0, run.stderr[-2000:]
    assert "LAB-01/D1: landed" in run.stdout          # the pipeline really ran
    logs = "".join(p.read_text() for p in tmp_path.glob("*.log"))
    assert "delivery D1" in logs
    for text in PLANTED + one_patient():
        assert text not in run.stdout and text not in run.stderr and text not in logs, text


def test_a_secret_never_prints_its_value():
    s = Secret("call 555-0142")
    assert "555-0142" not in f"{s} {s!r} {[s]} {dict(note=s)} {ValueError(s)}"


def test_the_model_and_api_users_cannot_reach_identity_data(clinic, conn):
    for user in ("model", "api"):
        with db.connect(user) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT * FROM identity.detail")


def test_not_even_ingest_can_read_identity_tables_directly(clinic, conn):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("SELECT * FROM identity.detail")


def test_identifying_details_are_encrypted_at_rest(clinic, conn):
    from helios import clinic_ingest, storage_setup
    clinic_ingest.sync(storage_setup.s3("pipeline"), conn)
    with db.connect("admin") as admin:   # even the database administrator sees ciphertext
        stored = b"".join(r[0] for r in admin.execute("SELECT ciphertext FROM identity.detail"))
    assert len(stored) > 0
    for text in PLANTED + one_patient():
        assert text.encode() not in stored


def test_every_read_is_recorded_and_the_record_cannot_be_changed(clinic, conn):
    from helios import clinic_ingest, storage_setup
    clinic_ingest.sync(storage_setup.s3("pipeline"), conn)
    why = f"clinic asked to confirm ({uuid.uuid4()})"
    name = vault.read(conn, "PT-1003", "order", "legal_name", actor="j.an@helios", purpose=why)[""]
    assert name.reveal() == one_patient()[0]
    with db.connect("admin") as admin:
        (who, patient, login, field), = admin.execute(
            "SELECT actor, patient_ref, db_user, field FROM audit.access_log WHERE purpose = %s", (why,)).fetchall()
        assert (who, patient, login, field) == ("j.an@helios", "PT-1003", "helios_ingest", "legal_name")
        for change in ("UPDATE audit.access_log SET purpose = 'nothing'", "DELETE FROM audit.access_log",
                       "TRUNCATE audit.access_log"):
            with pytest.raises(psycopg.errors.RaiseException):
                admin.execute(change)


def test_a_rebuild_keeps_the_audit_log(clinic, conn):
    from helios import clinic_ingest, storage_setup
    clinic_ingest.sync(storage_setup.s3("pipeline"), conn)
    why = f"before a rebuild ({uuid.uuid4()})"
    vault.read(conn, "PT-1003", "order", "email", actor="j.an@helios", purpose=why)
    db.rebuild()
    with db.connect("admin") as admin:
        assert admin.execute("SELECT count(*) FROM audit.access_log WHERE purpose = %s", (why,)).fetchone()[0] == 1


def test_no_application_user_can_read_the_audit_log(conn):
    for user in ("ingest", "model", "api"):
        for table in ("access_log", "file_read"):
            with db.connect(user) as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"SELECT * FROM audit.{table}")


def test_every_raw_clinic_file_read_is_recorded_and_nothing_is_read_twice(clinic, conn):
    """The raw clinic files hold names, birth dates and notes, so reading one is a read of
    identifying details too: recorded before the read, and done once per file version."""
    from helios import clinic_ingest, storage_setup
    with db.connect("admin") as admin:
        before = admin.execute("SELECT coalesce(max(id), 0) FROM audit.file_read").fetchone()[0]
    s3 = storage_setup.s3("pipeline")
    clinic_ingest.sync(s3, conn)
    clinic_ingest.sync(s3, conn)                      # nothing new: nothing read again
    with db.connect("admin") as admin:
        rows = admin.execute("SELECT actor, db_user, key, purpose FROM audit.file_read WHERE id > %s",
                             (before,)).fetchall()
        assert sorted(r[2] for r in rows) == ["observations.ndjson", "orders.csv", "questionnaire.csv"]
        assert all(r[0] == "clinic_ingest" and r[1] == "helios_ingest" and r[3] for r in rows)
        for change in ("UPDATE audit.file_read SET purpose = 'nothing'", "DELETE FROM audit.file_read",
                       "TRUNCATE audit.file_read"):
            with pytest.raises(psycopg.errors.RaiseException):
                admin.execute(change)
