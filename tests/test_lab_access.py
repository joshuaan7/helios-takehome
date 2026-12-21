"""The lab writes into our storage. It can add files to its own folder and do nothing else."""
import pytest
from botocore.exceptions import ClientError

from helios import config, storage_setup

DROPBOX = config.BUCKETS["lab"]


def denied(call):
    with pytest.raises(ClientError) as e:
        call()
    return e.value.response["Error"]["Code"] == "AccessDenied"


def test_the_lab_can_only_add_files_to_its_own_folder(fresh):
    lab = storage_setup.s3("lab")
    lab.put_object(Bucket=DROPBOX, Key="LAB-01/D9/manifest.json", Body=b"{}")   # allowed

    assert denied(lambda: lab.get_object(Bucket=DROPBOX, Key="LAB-01/D9/manifest.json"))
    assert denied(lambda: lab.list_objects_v2(Bucket=DROPBOX))
    assert denied(lambda: lab.delete_object(Bucket=DROPBOX, Key="LAB-01/D9/manifest.json"))
    assert denied(lambda: lab.put_object(Bucket=DROPBOX, Key="LAB-02/D9/manifest.json", Body=b"{}"))
    assert denied(lambda: lab.get_object(Bucket=config.BUCKETS["orders"], Key="orders.csv"))


def test_an_overwrite_by_the_lab_keeps_the_original(fresh):
    lab, pipeline = storage_setup.s3("lab"), storage_setup.s3("pipeline")
    first = lab.put_object(Bucket=DROPBOX, Key="LAB-01/D9/results.csv", Body=b"original")["VersionId"]
    lab.put_object(Bucket=DROPBOX, Key="LAB-01/D9/results.csv", Body=b"overwritten")
    kept = pipeline.get_object(Bucket=DROPBOX, Key="LAB-01/D9/results.csv", VersionId=first)["Body"].read()
    assert kept == b"original"


def test_the_pipeline_can_read_but_not_change_raw_objects(fresh):
    lab, pipeline = storage_setup.s3("lab"), storage_setup.s3("pipeline")
    lab.put_object(Bucket=DROPBOX, Key="LAB-01/D9/results.csv", Body=b"raw")
    assert pipeline.get_object(Bucket=DROPBOX, Key="LAB-01/D9/results.csv")["Body"].read() == b"raw"
    assert denied(lambda: pipeline.put_object(Bucket=DROPBOX, Key="LAB-01/D9/results.csv", Body=b"x"))
    assert denied(lambda: pipeline.delete_object(Bucket=DROPBOX, Key="LAB-01/D9/results.csv"))
