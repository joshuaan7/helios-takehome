"""Settings, from the environment. Defaults suit running on the host against `docker compose up postgres s3`."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
STATE = ROOT / ".state"          # local secrets and keys; gitignored

S3_ENDPOINT = os.environ.get("HELIOS_S3_ENDPOINT", "http://localhost:5000")
REGION = "us-east-1"

PG_HOST = os.environ.get("HELIOS_PG_HOST", "localhost")
PG_PORT = int(os.environ.get("HELIOS_PG_PORT", "5432"))
PG_DB = "helios"

# One database user per job. Local passwords only: production pulls them from a secrets manager.
PG_USERS = {
    "admin": ("postgres", "postgres"),          # migrations only
    "ingest": ("helios_ingest", "ingest-local"),  # writes deliveries and identity
    "model": ("helios_model", "model-local"),     # model and scoring: no identity access
    "api": ("helios_api", "api-local"),           # clinic reads: row-level security applies
}

BUCKETS = {
    "lab": "helios-lab-dropbox",
    "orders": "helios-clinic-orders",
    "intake": "helios-intake",
    "ehr": "helios-ehr",
    "research": "helios-research",
}
LAB_PREFIX = "LAB-01/"
