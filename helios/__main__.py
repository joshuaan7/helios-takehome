"""Command line: python -m helios <command>

  demo    everything, from empty storage to a running API (what docker compose up runs)
  setup   buckets, keys and database schema only
  check   show what each database user can and cannot reach
"""
import argparse
import logging
import os
import subprocess
import sys
from datetime import timedelta

from helios import config, db, landing, storage_setup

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


def start_landing_fixture(gap):
    """Start Helios's land.py, unchanged, in the background: it plays the lab, the clinics and
    the research team. The pipeline picks deliveries up while it is still writing."""
    key = storage_setup.credentials()["fixture"]
    return subprocess.Popen([sys.executable, str(config.DATA / "land.py"), "--endpoint", config.S3_ENDPOINT,
                             "--access-key", key["id"], "--secret-key", key["secret"], "--gap", str(gap)],
                            stdout=subprocess.DEVNULL)


def ingest_placeholder(pinned, conn):
    log.info("would ingest %s (step 2)", pinned.delivery_id)


def demo():
    setup()
    storage_setup.empty_buckets()
    check()
    lab = start_landing_fixture(gap=float(os.environ.get("HELIOS_LAND_GAP", "0.2")))
    quiet = timedelta(seconds=int(os.environ.get("HELIOS_QUIET_SECONDS", "20")))
    log.info("land.py is writing; watching the lab's bucket (an incomplete delivery fails after %s of quiet)", quiet)

    def settled(states):
        return lab.poll() is not None and states and "waiting" not in states

    with db.connect("ingest") as conn:
        landing.watch(storage_setup.s3("pipeline"), conn, ingest_placeholder, quiet=quiet, every=2, stop=settled)
        for d in landing.deliveries(conn):
            log.info("delivery %s: %s%s", d.delivery_id, d.state, f" ({d.reason})" if d.reason else "")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="python -m helios")
    parser.add_argument("command", choices=["demo", "setup", "check"])
    {"demo": demo, "setup": setup, "check": check}[parser.parse_args().command]()


if __name__ == "__main__":
    main()
