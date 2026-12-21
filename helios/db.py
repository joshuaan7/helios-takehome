"""Database connections, one per job, and rebuilding the schema."""
import time

import psycopg

from helios import config

SQL_DIR = config.ROOT / "db"


def connect(user="ingest", **kwargs):
    """Connect as one of config.PG_USERS. The user decides what the connection may touch.

    Autocommit, so each `with conn.transaction():` is its own real transaction (outside
    autocommit, psycopg nests them as savepoints inside one long transaction)."""
    name, password = config.PG_USERS[user]
    kwargs.setdefault("autocommit", True)
    return psycopg.connect(host=config.PG_HOST, port=config.PG_PORT, dbname=config.PG_DB,
                           user=name, password=password, **kwargs)


def wait_until_up(timeout=60):
    deadline = time.monotonic() + timeout
    while True:
        try:
            connect("admin").close()
            return
        except psycopg.OperationalError:
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def rebuild():
    """Drop and recreate every schema from db/*.sql, in file order. Derived data is rebuilt from the buckets."""
    from helios import clinic_keys
    with connect("admin", autocommit=True) as conn:
        for path in sorted(SQL_DIR.glob("*.sql")):
            conn.execute(path.read_text())
        clinic_keys.install(conn)
