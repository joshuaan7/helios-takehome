"""Command line: python -m helios <command>

  demo      everything, from empty storage to a running API (what docker compose up runs)
  pipeline  set up, land the fixture data and ingest it, then stop
  status    every delivery and why any failed: where a person looks first
  rebuild   drop every derived table and rebuild it from the buckets
  setup     buckets, keys and database schema only
  train V   train model version V (e.g. age-v1) into models/V.json; refuses to overwrite one
  backfill V  give every draw a result from model version V, timed; never touches other versions
  serve     the clinic API on port 8000 (keys in .state/clinic-keys.json)
  payloads  fetch PT-1014's and PT-1026's age-v1 reports through the API into docs/payloads/
  check     show what each database user can and cannot reach
"""
import argparse
import logging
import os
import subprocess
import sys
import threading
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


def serve():
    import uvicorn
    from helios import clinic_keys
    log.info("clinic API on http://localhost:8000; each clinic's X-Clinic-Key is in .state/clinic-keys.json "
             "(%s)", ", ".join(sorted(clinic_keys.keys())))
    uvicorn.run("helios.api:app", host="0.0.0.0", port=8000, log_level="warning")


def payloads():
    """The README's two reports, fetched through the API exactly as each patient's clinic would."""
    import json
    from fastapi.testclient import TestClient
    from helios import api, clinic_keys
    client, keys = TestClient(api.app), clinic_keys.keys()
    out = config.ROOT / "docs" / "payloads"
    out.mkdir(parents=True, exist_ok=True)
    for patient in ("PT-1014", "PT-1026"):
        for clinic, key in keys.items():   # only the patient's own clinic gets anything but a 404
            r = client.get(f"/patients/{patient}/report", headers={"X-Clinic-Key": key})
            if r.status_code == 200:
                (out / f"{patient}.report.age-v1.json").write_text(json.dumps(r.json(), indent=2) + "\n",
                                                                   encoding="utf-8", newline="\n")
                result = client.get(f"/results/{r.json()['current']['result_id']}", headers={"X-Clinic-Key": key})
                (out / f"{patient}.result.age-v1.json").write_text(json.dumps(result.json(), indent=2) + "\n",
                                                                   encoding="utf-8", newline="\n")
                log.info("%s: report and current result from clinic %s", patient, clinic)


def demo():
    """Everything, then serve, while the sweep keeps running: a delivery that lands later, or
    D3's missing file if it ever turns up, is still picked up with nobody involved."""
    run_pipeline()
    quiet = timedelta(seconds=float(os.environ.get("HELIOS_QUIET_SECONDS", "20")))
    threading.Thread(target=pipeline.watch, kwargs={"quiet": quiet, "every": 5}, daemon=True).start()
    serve()


def main():
    pipeline.setup_logging()
    parser = argparse.ArgumentParser(prog="python -m helios")
    parser.add_argument("command", choices=["demo", "pipeline", "status", "rebuild", "setup", "check", "train",
                                            "backfill", "serve", "payloads"])
    parser.add_argument("version", nargs="?")
    args = parser.parse_args()
    if args.command in ("train", "backfill"):
        version = args.version or parser.error(f"{args.command} needs a model version, e.g. age-v2")
        return train(version) if args.command == "train" else pipeline.backfill(version)
    {"demo": demo, "pipeline": run_pipeline, "status": status, "rebuild": rebuild, "setup": setup, "check": check,
     "serve": serve, "payloads": payloads}[
        args.command]()


if __name__ == "__main__":
    main()
