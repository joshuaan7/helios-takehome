"""Buckets and who may touch them.

Each party gets its own S3 key with only the permissions its job needs. The policies are
real AWS IAM JSON, enforced by the local S3 stand-in, so they are what production would use.
"""
import json
import urllib.request

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from helios import config

_CREDS = config.STATE / "s3-credentials.json"


def _client(service, key=None):
    key = key or {"id": "unsigned", "secret": "unsigned"}
    return boto3.client(service, endpoint_url=config.S3_ENDPOINT, region_name=config.REGION,
                        aws_access_key_id=key["id"], aws_secret_access_key=key["secret"],
                        config=Config(signature_version="s3v4"))


def s3(role="pipeline"):
    """An S3 client acting as one of the parties in POLICIES."""
    return _client("s3", credentials()[role])


def _arn(bucket, path="*"):
    return [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/{path}"]


_READ = ["s3:GetObject", "s3:GetObjectVersion", "s3:GetObjectAttributes",
         "s3:GetObjectVersionAttributes", "s3:ListBucket", "s3:ListBucketVersions",
         "s3:GetBucketVersioning"]

POLICIES = {
    # The lab writes new objects under its own folder. It cannot read, list, delete or
    # overwrite history (versioning keeps every version), or touch any other folder or bucket.
    "lab": [{"Effect": "Allow", "Action": "s3:PutObject",
             "Resource": f"arn:aws:s3:::{config.BUCKETS['lab']}/{config.LAB_PREFIX}*"}],
    # Our pipeline reads every bucket and writes none of them: raw objects never change.
    "pipeline": [{"Effect": "Allow", "Action": _READ,
                  "Resource": sum((_arn(b) for b in config.BUCKETS.values()), [])}],
    # Model training sees the de-identified research cohort and nothing else.
    "research": [{"Effect": "Allow", "Action": _READ, "Resource": _arn(config.BUCKETS["research"])}],
    # Plays the lab, the clinics and the research team at once to run land.py, which also
    # creates the buckets. Never used by the pipeline.
    "fixture": [{"Effect": "Allow", "Action": "s3:*", "Resource": "*"}],
}
# Creates the other users and the buckets during setup, then is used only to empty buckets.
ADMIN = [{"Effect": "Allow", "Action": "*", "Resource": "*"}]


def credentials():
    return json.loads(_CREDS.read_text())


def _works(key):
    """Whether the S3 stand-in still knows this key. It keeps users in memory, so a restart
    forgets them. Asked through moto's own state endpoint: an S3 call here would spend one of
    the three unsigned calls setup needs, and would succeed whether or not the key exists."""
    state = json.loads(urllib.request.urlopen(f"{config.S3_ENDPOINT}/moto-api/data.json").read())
    return any(k["access_key_id"] == key["id"] for k in state.get("iam", {}).get("AccessKey", []))


def setup():
    """Create the admin user, one key per party, and the buckets. Safe to run again."""
    if _CREDS.exists() and _works(credentials()["admin"]):
        return credentials()
    # The S3 stand-in allows exactly three unsigned calls: enough to create one user with a key.
    iam = _client("iam")
    try:
        iam.create_user(UserName="admin")
    except ClientError as e:
        raise SystemExit("The S3 stand-in was set up by an earlier run whose keys are gone. "
                         "Restart it: docker compose restart s3") from e
    iam.put_user_policy(UserName="admin", PolicyName="policy",
                        PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": ADMIN}))
    k = iam.create_access_key(UserName="admin")["AccessKey"]
    keys = {"admin": {"id": k["AccessKeyId"], "secret": k["SecretAccessKey"]}}

    iam = _client("iam", keys["admin"])
    for role, statements in POLICIES.items():
        iam.create_user(UserName=role)
        iam.put_user_policy(UserName=role, PolicyName="policy",
                            PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": statements}))
        k = iam.create_access_key(UserName=role)["AccessKey"]
        keys[role] = {"id": k["AccessKeyId"], "secret": k["SecretAccessKey"]}

    s3 = _client("s3", keys["admin"])
    for bucket in config.BUCKETS.values():
        s3.create_bucket(Bucket=bucket)
        s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})

    config.STATE.mkdir(exist_ok=True)
    _CREDS.write_text(json.dumps(keys, indent=2))
    return keys


def empty_buckets():
    """Delete every object version, for a demo from scratch. Uses the admin key."""
    s3 = _client("s3", credentials()["admin"])
    for bucket in config.BUCKETS.values():
        for page in s3.get_paginator("list_object_versions").paginate(Bucket=bucket):
            for v in page.get("Versions", []) + page.get("DeleteMarkers", []):
                s3.delete_object(Bucket=bucket, Key=v["Key"], VersionId=v["VersionId"])
