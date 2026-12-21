"""The pipeline's moving parts in one place: clinic files first, then lab deliveries."""
import logging
import os
import time
from pathlib import Path
from datetime import datetime, timezone

from helios import clinic_ingest, config, db, ingest, landing, storage_setup

log = logging.getLogger(__name__)


def setup_logging():
    """Log to the console and to .state/logs/helios.log. Nothing identifying is ever logged:
    identifying values are Secrets, and failure reasons never quote data."""
    logs = Path(os.environ.get("HELIOS_LOG_DIR", config.STATE / "logs"))
    logs.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(logs / "helios.log")], force=True)


def sweep_once(conn, now=None, quiet=landing.QUIET_PERIOD):
    s3 = storage_setup.s3("pipeline")
    clinic_ingest.sync(s3, conn)
    landing.sweep(s3, conn, now or datetime.now(timezone.utc),
                  lambda pinned, c: ingest.ingest_delivery(s3, pinned, c), quiet)


def watch(quiet=landing.QUIET_PERIOD, every=5, stop=lambda states: False):
    """Pick deliveries up as they land, with nobody involved. Production would add S3 event
    notifications for speed and keep this sweep as the safety net."""
    with db.connect("ingest") as conn:
        while True:
            sweep_once(conn, quiet=quiet)
            if stop([d.state for d in landing.deliveries(conn)]):
                return
            time.sleep(every)


def ingest_again(conn, lab_id, delivery_id):
    """Run ingest on an already-landed delivery, from the exact versions it landed from."""
    s3 = storage_setup.s3("pipeline")
    with conn.transaction():
        ingest.ingest_delivery(s3, landing.pinned(s3, conn, lab_id, delivery_id), conn)
