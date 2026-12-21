"""Command line: python -m helios <command>

  demo      everything, from empty storage to a running API (what docker compose up runs)
  pipeline  set up, land the fixture data and ingest it, then stop
  status    every delivery and why any failed: where a person looks first
  rebuild   drop every derived table and rebuild it from the buckets
  setup     buckets, keys and database schema only
  train V   train model version V (e.g. age-v1) into models/V.json; refuses to overwrite one
  backfill V  give every draw a result from model version V, timed; never touches other versions
  check     show what each database user can and cannot reach
"""
import argparse
import logging
import os
import subprocess
import sys
from datetime import timedelta

from helios import config, db, landing, model, pipeline, storage_setup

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


def status():
    with db.connect("ingest") as conn:
        for d in landing.deliveries(conn):
            print(f"{d.lab_id}/{d.delivery_id}: {d.state}" + (f"  ({d.reason})" if d.reason else ""))
        unmatched = conn.execute("SELECT count(*) FROM assay.unmatched_intake").fetchone()[0]
        print(f"questionnaires waiting for an order: {unmatched}")
    with db.connect("model") as conn:
        for version, n, low in conn.execute("""SELECT model_version, count(*), count(*) FILTER (WHERE low_confidence)
                                                FROM results.result GROUP BY 1 ORDER BY 1"""):
            print(f"{version}: {n} results, {low} low confidence")


def start_landing_fixture(gap):
    """Start Helios's land.py, unchanged, in the background: it plays the lab, the clinics and
    the research team. The pipeline picks deliveries up while it is still writing."""
    key = storage_setup.credentials()["fixture"]
    return subprocess.Popen([sys.executable, str(config.DATA / "land.py"), "--endpoint", config.S3_ENDPOINT,
                             "--access-key", key["id"], "--secret-key", key["secret"], "--gap", str(gap)],
                            stdout=subprocess.DEVNULL)


def run_pipeline():
    setup()
    storage_setup.empty_buckets()
    check()
    lab = start_landing_fixture(gap=float(os.environ.get("HELIOS_LAND_GAP", "0.2")))
    quiet = timedelta(seconds=float(os.environ.get("HELIOS_QUIET_SECONDS", "20")))
    log.info("land.py is writing; watching the buckets (an incomplete delivery fails after %s of quiet)", quiet)

    def settled(states):
        return lab.poll() is not None and states and "waiting" not in states

    pipeline.watch(quiet=quiet, every=2, stop=settled)
    pipeline.backfill("age-v2")
    status()


def rebuild():
    db.rebuild()
    with db.connect("ingest") as conn:
        pipeline.sweep_once(conn)
    for version in model.VERSIONS:   # frozen files and pinned inputs: the same results as before
        pipeline.backfill(version)
    status()


def train(version):
    """Train from the research cohort, read with the research key, which reaches nothing else."""
    with db.connect("model") as conn:
        llod = dict(conn.execute("SELECT analyte_name, pgml_llod FROM assay.analyte").fetchall())
    if not llod:
        raise SystemExit("no panel stored yet: run the pipeline first")
    model.train(version, storage_setup.s3("research"), llod)


def demo():
    run_pipeline()


def main():
    pipeline.setup_logging()
    parser = argparse.ArgumentParser(prog="python -m helios")
    parser.add_argument("command", choices=["demo", "pipeline", "status", "rebuild", "setup", "check", "train",
                                            "backfill"])
    parser.add_argument("version", nargs="?")
    args = parser.parse_args()
    if args.command in ("train", "backfill"):
        version = args.version or parser.error(f"{args.command} needs a model version, e.g. age-v2")
        return train(version) if args.command == "train" else pipeline.backfill(version)
    {"demo": demo, "pipeline": run_pipeline, "status": status, "rebuild": rebuild, "setup": setup, "check": check}[
        args.command]()


if __name__ == "__main__":
    main()
