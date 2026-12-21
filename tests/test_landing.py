"""The landing zone: deliveries are picked up when complete, exactly once, with nobody involved."""
from datetime import datetime, timedelta, timezone

from helios import landing, storage_setup



def later(period):
    """A clock reading `period` from now: the objects carry real upload times."""
    return datetime.now(timezone.utc) + period


def sweep(conn, now=None, on_complete=None):
    """One look at the bucket. Returns the ids of the deliveries handed to ingest."""
    handed = []

    def record(pinned, conn):
        handed.append(pinned.delivery_id)
        if on_complete:
            on_complete(pinned, conn)

    landing.sweep(storage_setup.s3("pipeline"), conn, now=now or datetime.now(timezone.utc), on_complete=record)
    return handed


def test_a_complete_delivery_is_handed_to_ingest_once(lab, conn):
    lab("D1")
    assert sweep(conn) == ["D1"]
    assert sweep(conn) == []


def test_a_byte_identical_reupload_changes_nothing_and_the_first_versions_are_recorded(lab, conn):
    first = lab("D1")
    lab("D1")                                   # the lab writes D1 again, byte-identical
    assert sweep(conn) == ["D1"]
    (d1,) = landing.deliveries(conn)
    assert d1.state == "landed"
    assert {name: v.version_id for name, v in d1.objects.items()} == first


def test_a_delivery_that_overtakes_another_lands_first(lab, conn):
    lab("D1", only={"manifest.json"})           # D1 starts...
    lab("D2")                                   # ...D2 overtakes it
    assert sweep(conn) == ["D2"]
    lab("D1", skip={"manifest.json"})
    assert sweep(conn) == ["D1"]


def test_an_incomplete_delivery_waits_then_fails_after_the_quiet_period(lab, conn):
    lab("D3")                                   # its manifest declares samples.csv, which never comes
    assert sweep(conn) == []
    (d3,) = landing.deliveries(conn)
    assert d3.state == "waiting"

    assert sweep(conn, now=later(landing.QUIET_PERIOD + timedelta(minutes=1))) == []
    (d3,) = landing.deliveries(conn)
    assert d3.state == "failed"
    assert "samples.csv" in d3.reason


def test_a_failed_delivery_lands_if_its_missing_file_turns_up(lab, conn):
    lab("D1", skip={"samples.csv"})
    sweep(conn, now=later(landing.QUIET_PERIOD + timedelta(minutes=1)))
    assert landing.deliveries(conn)[0].state == "failed"
    lab("D1", only={"samples.csv"})
    assert sweep(conn) == ["D1"]
    assert landing.deliveries(conn)[0].state == "landed"


def test_a_file_that_does_not_match_its_fingerprint_fails_the_delivery_at_once(lab, conn):
    lab("D1", tamper={"results.csv"})
    assert sweep(conn) == []
    (d1,) = landing.deliveries(conn)
    assert d1.state == "failed"
    assert "results.csv" in d1.reason and "fingerprint" in d1.reason


def test_a_delivery_ingest_rejects_fails_once_and_is_not_retried(lab, conn):
    def reject(pinned, conn):
        raise landing.DeliveryRejected("results.csv has 2006 columns, expected 2007")

    lab("D1")
    assert sweep(conn, on_complete=reject) == ["D1"]
    (d1,) = landing.deliveries(conn)
    assert d1.state == "failed"
    assert "2006 columns" in d1.reason
    assert d1.objects == {}                     # nothing half-landed
    assert sweep(conn, on_complete=reject) == []  # same files: not tried again


def test_a_delivery_waiting_on_an_order_is_retried_only_when_the_clinic_files_change(lab, conn):
    tries = []

    def not_ready(pinned, conn):
        tries.append(pinned.delivery_id)
        raise landing.DeliveryNotReady("1 samples name patients with no order yet")

    clinic_files = ["orders, version 1"]

    def look(now=None):
        landing.sweep(storage_setup.s3("pipeline"), conn, now or datetime.now(timezone.utc), not_ready,
                      depends_on=lambda conn: clinic_files[0])

    lab("D1")
    look()
    look()
    assert len(tries) == 1                      # nothing it waits on changed: not ingested again
    assert landing.deliveries(conn)[0].state == "waiting"

    look(now=later(landing.QUIET_PERIOD + timedelta(minutes=1)))
    assert len(tries) == 1
    assert landing.deliveries(conn)[0].state == "failed"   # still fails after the quiet period

    clinic_files[0] = "orders, version 2"       # a new orders file arrives
    look()
    assert len(tries) == 2                      # now it is worth trying again


def test_a_changed_file_after_landing_is_never_used_but_is_reported(lab, conn):
    first = lab("D1")
    assert sweep(conn) == ["D1"]

    lab("D1")                                   # a byte-identical copy: nothing to report
    assert sweep(conn) == []
    assert landing.deliveries(conn)[0].reason is None

    lab("D1", only={"results.csv"}, tamper={"results.csv"})   # the lab "corrects" a landed file
    assert sweep(conn) == []                    # never applied: results are records
    (d1,) = landing.deliveries(conn)
    assert d1.state == "landed"
    assert {name: v.version_id for name, v in d1.objects.items()} == first
    assert "results.csv" in d1.reason and "not used" in d1.reason
