"""Tests run against the real Postgres and S3 stand-in: docker compose up -d postgres s3."""
import pytest

from helios import config, db, pipeline, scoring, storage_setup


@pytest.fixture(scope="session", autouse=True)
def services():
    db.wait_until_up()
    storage_setup.setup()


@pytest.fixture
def fresh():
    """Empty buckets and an empty database for each test."""
    storage_setup.empty_buckets()
    db.rebuild()


@pytest.fixture
def lab(fresh):
    """The lab's own S3 key: it can only add files under its folder."""
    s3 = storage_setup.s3("lab")

    def upload(delivery, only=None, skip=(), tamper=()):
        """Upload a delivery from data/ the way the lab does, one object at a time.
        Returns {filename: version_id}."""
        folder = config.DATA / "deliveries" / delivery
        versions = {}
        for path in sorted(folder.iterdir()):
            if (only and path.name not in only) or path.name in skip:
                continue
            body = path.read_bytes()
            if path.name in tamper:
                body = body.replace(b"1", b"2", 1)
            r = s3.put_object(Bucket=config.BUCKETS["lab"], Key=f"{config.LAB_PREFIX}{delivery}/{path.name}",
                              Body=body, ChecksumAlgorithm="SHA256")
            versions[path.name] = r["VersionId"]
        return versions

    return upload


@pytest.fixture
def conn(fresh):
    with db.connect("ingest") as c:
        yield c


@pytest.fixture
def clinic(fresh):
    """Upload the clinic files the way land.py does (orders, questionnaire, EHR)."""
    s3 = storage_setup.s3("fixture")
    for folder, bucket in (("clinic-orders", "orders"), ("intake", "intake"), ("ehr", "ehr")):
        for path in sorted((config.DATA / folder).iterdir()):
            s3.put_object(Bucket=config.BUCKETS[bucket], Key=path.name, Body=path.read_bytes(),
                          ChecksumAlgorithm="SHA256")


@pytest.fixture(scope="module")
def scored():
    """D1 and D2 landed and scored by age-v1, once for the whole module."""
    storage_setup.empty_buckets()
    db.rebuild()
    s3 = storage_setup.s3("fixture")
    for folder, bucket in (("clinic-orders", "orders"), ("intake", "intake"), ("ehr", "ehr")):
        for path in sorted((config.DATA / folder).iterdir()):
            s3.put_object(Bucket=config.BUCKETS[bucket], Key=path.name, Body=path.read_bytes(),
                          ChecksumAlgorithm="SHA256")
    for delivery in ("D1", "D2"):
        for path in sorted((config.DATA / "deliveries" / delivery).iterdir()):
            s3.put_object(Bucket=config.BUCKETS["lab"], Key=f"{config.LAB_PREFIX}{delivery}/{path.name}",
                          Body=path.read_bytes(), ChecksumAlgorithm="SHA256")
    with db.connect("ingest") as conn:
        pipeline.sweep_once(conn)
    with db.connect("model") as conn:
        scoring.score(conn, "age-v1")
        yield conn
