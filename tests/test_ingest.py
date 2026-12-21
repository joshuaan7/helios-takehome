"""Ingest: a delivery lands whole or not at all, and landing it again changes nothing."""
import hashlib
import json
from datetime import timedelta

from helios import config, db, landing, pipeline, storage_setup
from tests.test_landing import later

DELIVERY_TABLES = ["delivery", "source_object", "plate", "draw", "sample", "measurement"]


# Columns that record when something happened to us, not what the data says.
WHEN = {"delivery": "changed_at", "unmatched_intake": "first_seen_at", "clinic_source": "loaded_at"}


def snapshot(conn):
    """A fingerprint of everything ingest writes: change one value and it changes."""
    out = {}
    for table in DELIVERY_TABLES + ["patient", "unmatched_intake"]:
        cols = [c for (c,) in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'assay' "
            "AND table_name = %s ORDER BY ordinal_position", (table,)) if c != WHEN.get(table)]
        rows = conn.execute(f"SELECT {', '.join(cols)} FROM assay.{table} ORDER BY 1, 2, 3").fetchall()
        out[table] = (len(rows), hashlib.sha256(repr(rows).encode()).hexdigest())
    with db.connect("admin") as admin:   # ingest itself can't read the audit log, by design
        out["access_log"] = admin.execute("SELECT count(*) FROM audit.access_log").fetchone()[0]
    return out


def rows_for(conn, delivery_id):
    return {t: conn.execute(f"SELECT count(*) FROM assay.{t} WHERE delivery_id = %s", (delivery_id,)).fetchone()[0]
            for t in ("source_object", "plate", "sample")} | {
        "measurement": conn.execute("""SELECT count(*) FROM assay.measurement m JOIN assay.sample s USING (sample_key)
                                       WHERE s.delivery_id = %s""", (delivery_id,)).fetchone()[0]}


# Required test 1
def test_reprocessing_a_delivery_changes_nothing(clinic, lab, conn):
    lab("D1")
    pipeline.sweep_once(conn)
    before = snapshot(conn)
    assert before["measurement"][0] == 184_000

    lab("D1")                                          # the lab delivers D1 again (at-least-once)
    pipeline.sweep_once(conn)
    pipeline.ingest_again(conn, "LAB-01", "D1")        # and ingest is run on it again directly
    assert snapshot(conn) == before


# Required test 2
def test_the_truncated_delivery_leaves_zero_rows(clinic, lab, conn):
    lab("D3")                                          # samples.csv never arrives
    pipeline.sweep_once(conn, now=later(landing.QUIET_PERIOD + timedelta(minutes=1)))
    (d3,) = landing.deliveries(conn)
    assert d3.state == "failed" and "samples.csv" in d3.reason and "not arrived" in d3.reason
    assert rows_for(conn, "D3") == {"source_object": 0, "plate": 0, "sample": 0, "measurement": 0}


def test_only_one_sweep_runs_at_a_time(clinic, lab, conn):
    """Two sweeps racing on one delivery can't load it twice (its keys stop the second copy), but
    the loser used to take that error for a crash and mark the landed delivery failed. A sweep
    that finds another one running skips its turn."""
    lab("D1")
    with db.connect("ingest") as other:
        other.execute("SELECT pg_advisory_lock(%s)", (pipeline.SWEEP_LOCK,))   # another sweep is mid-run
        assert pipeline.sweep_once(conn) is False
        assert landing.deliveries(conn) == []
        other.execute("SELECT pg_advisory_unlock(%s)", (pipeline.SWEEP_LOCK,))
    assert pipeline.sweep_once(conn) is True
    (d1,) = landing.deliveries(conn)
    assert d1.state == "landed"


def test_a_malformed_delivery_fails_whole_and_leaves_zero_rows(clinic, lab, conn):
    """Its fingerprints match, so it lands, but results.csv is missing a column: ingest rejects
    it after writing part of it, and the rollback takes everything with it."""
    folder = config.DATA / "deliveries" / "D1"
    lines = (folder / "results.csv").read_bytes().split(b"\n")
    bad = b"\n".join(line.rsplit(b",", 1)[0] for line in lines if line)  + b"\n"
    manifest = json.loads((folder / "manifest.json").read_bytes())
    for f in manifest["files"]:
        if f["key"] == "results.csv":
            f["bytes"], f["sha256"] = len(bad), hashlib.sha256(bad).hexdigest()
    s3 = storage_setup.s3("lab")
    for name, body in (("analytes.csv", (folder / "analytes.csv").read_bytes()), ("results.csv", bad),
                       ("samples.csv", (folder / "samples.csv").read_bytes()),
                       ("manifest.json", json.dumps(manifest).encode())):
        s3.put_object(Bucket=config.BUCKETS["lab"], Key=f"LAB-01/D1/{name}", Body=body, ChecksumAlgorithm="SHA256")

    pipeline.sweep_once(conn)
    (d1,) = landing.deliveries(conn)
    assert d1.state == "failed" and "columns" in d1.reason
    assert rows_for(conn, "D1") == {"source_object": 0, "plate": 0, "sample": 0, "measurement": 0}
    assert conn.execute("SELECT count(*) FROM assay.analyte").fetchone()[0] == 0   # rolled back too


def test_every_derived_table_rebuilds_from_the_bucket_with_the_same_results(clinic, lab, conn):
    lab("D1")
    lab("D2")
    pipeline.sweep_once(conn)
    before = snapshot(conn)
    db.rebuild()                       # drop every derived table
    pipeline.sweep_once(conn)          # and rebuild them from the bucket
    after = snapshot(conn)
    before.pop("access_log"), after.pop("access_log")   # the rebuild's own reads are logged, as they should be
    assert after == before


def test_a_draw_records_the_clinic_file_versions_its_age_came_from(clinic, lab, conn):
    s3 = storage_setup.s3("fixture")
    orders = (config.DATA / "clinic-orders" / "orders.csv").read_bytes()
    for _ in range(5):                                 # the clinic re-sends its orders file
        newest = s3.put_object(Bucket=config.BUCKETS["orders"], Key="orders.csv", Body=orders,
                               ChecksumAlgorithm="SHA256")["VersionId"]
        pipeline.sweep_once(conn)                      # each version is loaded in turn
    lab("D1")
    pipeline.sweep_once(conn)
    recorded = {s["orders.csv"] for (s,) in conn.execute("SELECT age_sources FROM assay.draw")}
    assert recorded == {newest}                        # the version the vault holds, not a random one
