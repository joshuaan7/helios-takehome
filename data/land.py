#!/usr/bin/env python3
"""
Lands the fixture data in S3 the way the lab actually does it.

    python land.py --endpoint http://localhost:9000 --gap 3

Objects go up one at a time, in random order, with a gap between them. Three
things happen that your landing zone has to survive:

  * D1 is written twice, byte-identical, about two minutes apart.
  * D2 finishes landing before D1 does.
  * D3 declares samples.csv in its manifest and never uploads it.

Use --gap 0 in tests, which also skips the two-minute pause. --seed changes the
shuffle; leave it alone if you want the ordering we used.
"""
import argparse, os, random, time, boto3
from botocore.config import Config

BUCKETS = {"deliveries": "helios-lab-dropbox",
           "clinic-orders": "helios-clinic-orders",
           "intake": "helios-intake",
           "ehr": "helios-ehr",
           "research": "helios-research"}
HERE = os.path.dirname(os.path.abspath(__file__))


def objects(root):
    out = []
    for dirpath, _, files in os.walk(os.path.join(HERE, root)):
        for fn in files:
            full = os.path.join(dirpath, fn)
            out.append((full, os.path.relpath(full, os.path.join(HERE, root))))
    return sorted(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://localhost:9000")
    ap.add_argument("--access-key", default="minioadmin")
    ap.add_argument("--secret-key", default="minioadmin")
    ap.add_argument("--gap", type=float, default=3.0, help="seconds between objects")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()

    s3 = boto3.client("s3", endpoint_url=a.endpoint,
                      aws_access_key_id=a.access_key, aws_secret_access_key=a.secret_key,
                      config=Config(signature_version="s3v4"))
    for b in BUCKETS.values():
        try:
            s3.create_bucket(Bucket=b)
        except Exception:
            pass
        s3.put_bucket_versioning(Bucket=b, VersioningConfiguration={"Status": "Enabled"})

    rng = random.Random(a.seed)

    def put(bucket, key, path):
        with open(path, "rb") as f:
            s3.put_object(Bucket=bucket, Key=key, Body=f.read(), ChecksumAlgorithm="SHA256")
        print(f"  s3://{bucket}/{key}")
        time.sleep(a.gap)

    for root in ("research", "clinic-orders", "intake", "ehr"):
        print(root)
        for full, rel in objects(root):
            put(BUCKETS[root], rel.replace(os.sep, "/"), full)

    d = BUCKETS["deliveries"]

    def keys_for(did):
        return [(f"LAB-01/{did}/{rel.replace(os.sep, '/')}", full)
                for full, rel in objects(f"deliveries/{did}")]

    d1, d2, d3 = keys_for("D1"), keys_for("D2"), keys_for("D3")
    rng.shuffle(d1); rng.shuffle(d2); rng.shuffle(d3)

    print("D1 starts, D2 overtakes it")
    put(d, d1[0][0], d1[0][1])
    for k, p in d2:
        put(d, k, p)
    for k, p in d1[1:]:
        put(d, k, p)

    print("D3, truncated: the manifest declares samples.csv and it never arrives")
    for k, p in d3:
        put(d, k, p)

    print("waiting, then writing D1 again, byte-identical")
    time.sleep(120 if a.gap else 0)
    for k, p in d1:
        put(d, k, p)

    print("done")


if __name__ == "__main__":
    main()
