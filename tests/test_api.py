"""Clinics see only their own patients, and can't tell another clinic's patient from no patient."""
import psycopg
import pytest
from fastapi.testclient import TestClient

from helios import api, clinic_keys, db


@pytest.fixture(scope="module")
def as_clinic(scored):
    keys = clinic_keys.keys()
    client = TestClient(api.app)

    def get(clinic, path):
        return client.get(path, headers={"X-Clinic-Key": keys[clinic]})
    return get


def clinic_of(patient_ref):
    with db.connect("model") as conn:
        return conn.execute("SELECT clinic_id FROM assay.draw WHERE patient_ref = %s LIMIT 1",
                            (patient_ref,)).fetchone()[0]


def other_than(clinic):
    return next(c for c in sorted(clinic_keys.keys()) if c != clinic)


# Required test 4
def test_a_clinic_cannot_read_another_clinics_patient(as_clinic):
    own, other = clinic_of("PT-1014"), other_than(clinic_of("PT-1014"))
    assert as_clinic(own, "/patients/PT-1014/report").status_code == 200

    theirs = as_clinic(other, "/patients/PT-1014/report")
    nobody = as_clinic(other, "/patients/PT-9999/report")
    assert theirs.status_code == nobody.status_code == 404
    assert theirs.content == nobody.content                     # not one byte tells them apart


def test_a_single_result_from_another_clinic_looks_like_no_result(as_clinic):
    own, other = clinic_of("PT-1014"), other_than(clinic_of("PT-1014"))
    result_id = as_clinic(own, "/patients/PT-1014/report").json()["current"]["result_id"]
    assert as_clinic(own, f"/results/{result_id}").status_code == 200

    theirs = as_clinic(other, f"/results/{result_id}")
    nobody = as_clinic(other, "/results/res_000000000000000000000000")
    assert (theirs.status_code, theirs.content) == (nobody.status_code, nobody.content)


def test_a_buggy_query_with_no_clinic_filter_still_sees_one_clinic(scored):
    """What a careless endpoint would run. The database filters it anyway."""
    clinic = clinic_of("PT-1014")
    with db.connect("api") as conn, conn.transaction():
        api.as_clinic(conn, clinic_keys.keys()[clinic])
        seen = {c for (c,) in conn.execute("SELECT clinic_id FROM results.result UNION "
                                           "SELECT clinic_id FROM assay.draw UNION "
                                           "SELECT clinic_id FROM assay.patient")}
        assert seen == {clinic}
    with db.connect("api") as conn:                              # no key at all: nothing
        assert conn.execute("SELECT count(*) FROM results.result").fetchone()[0] == 0
        conn.execute("SELECT set_config('helios.clinic_id', %s, false)", (clinic,))   # claiming an ID does nothing
        assert conn.execute("SELECT count(*) FROM assay.draw").fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM api.clinic_key")
