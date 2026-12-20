"""Command line: python -m helios <command>

  demo    everything, from empty storage to a running API (what docker compose up runs)
  setup   buckets, keys and database schema only
  check   show what each database user can and cannot reach
"""
import argparse
import logging

from helios import db, storage_setup

log = logging.getLogger("helios")


def setup():
    db.wait_until_up()
    storage_setup.setup()
    db.rebuild()
    log.info("storage and schema ready")


def check():
    """Prove the identity wall: the model and API users are refused the identity schema."""
    for user in ("ingest", "model", "api"):
        with db.connect(user) as conn:
            allowed = conn.execute("SELECT has_schema_privilege('identity', 'USAGE')").fetchone()[0]
        log.info("%-6s identity schema: %s", user, "allowed" if allowed else "PERMISSION DENIED")


def demo():
    setup()
    storage_setup.empty_buckets()
    check()
    log.info("scaffold done; later steps add landing, ingest, model and API here")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="python -m helios")
    parser.add_argument("command", choices=["demo", "setup", "check"])
    {"demo": demo, "setup": setup, "check": check}[parser.parse_args().command]()


if __name__ == "__main__":
    main()
