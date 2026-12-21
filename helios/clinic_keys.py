"""Each clinic's secret API key. Only hashes reach the database.

Locally, keys are issued once for the clinics in clinics.csv and kept in .state/clinic-keys.json
(gitignored, like the S3 keys). In production a clinic onboarding step would issue them, and
requests would authenticate with OAuth client credentials or mutual TLS.
"""
import csv
import hashlib
import json
import secrets

from helios import config

_FILE = config.STATE / "clinic-keys.json"


def keys():
    """{clinic_id: key}, issuing keys on first use."""
    if not _FILE.exists():
        with open(config.DATA / "clinic-orders" / "clinics.csv", newline="") as f:
            clinics = sorted(row["clinic_id"] for row in csv.DictReader(f))
        config.STATE.mkdir(exist_ok=True)
        _FILE.write_text(json.dumps({c: "hck_" + secrets.token_urlsafe(24) for c in clinics}, indent=2))
    return json.loads(_FILE.read_text())


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def install(conn):
    """Store each key's hash, as the database owner (the API's own user can't read this table)."""
    for clinic, key in keys().items():
        conn.execute("INSERT INTO api.clinic_key VALUES (%s, %s)", (digest(key), clinic))
