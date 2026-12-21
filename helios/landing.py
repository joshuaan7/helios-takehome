"""The landing zone: notice deliveries in the lab's bucket and decide when each is complete.

A delivery is complete when its manifest and every file the manifest lists have arrived,
each with the size and SHA-256 the manifest declares. Only then is it handed to ingest, once,
pinned to the exact object versions that matched, so a later re-upload can't change what landed.
"""
import base64
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from helios import config

log = logging.getLogger(__name__)

BUCKET = config.BUCKETS["lab"]
QUIET_PERIOD = timedelta(hours=2)   # no new object for this long: an incomplete delivery has failed


class DeliveryRejected(Exception):
    """Raised by ingest for a malformed delivery. Its message is shown to a person, so ingest
    words it without any patient data: counts, column names and file names only."""


class DeliveryNotReady(Exception):
    """Raised by ingest when the delivery is fine but something it depends on hasn't arrived,
    such as the order for a patient. The delivery keeps waiting; the quiet period still applies."""


@dataclass(frozen=True)
class ObjectVersion:
    key: str
    version_id: str
    sha256: str      # hex
    bytes: int


@dataclass
class PinnedDelivery:
    """A complete delivery, fixed to the object versions that matched its manifest."""
    lab_id: str
    delivery_id: str
    manifest: dict
    objects: dict = field(default_factory=dict)   # filename -> ObjectVersion, manifest included

    def fingerprint(self):
        """One hash of every file's SHA-256: the same files always give the same fingerprint."""
        listing = "\n".join(f"{name}:{v.sha256}" for name, v in sorted(self.objects.items()))
        return hashlib.sha256(listing.encode()).hexdigest()

    def read(self, s3, filename):
        v = self.objects[filename]
        return s3.get_object(Bucket=BUCKET, Key=v.key, VersionId=v.version_id)["Body"].read()


def _versions(s3):
    """Every object version under the lab's folder, grouped by delivery, oldest first."""
    by_delivery = {}
    listing = 0
    for page in s3.get_paginator("list_object_versions").paginate(Bucket=BUCKET, Prefix=config.LAB_PREFIX):
        for v in page.get("Versions", []):
            parts = v["Key"].split("/")
            if len(parts) != 3:
                continue
            lab_id, delivery_id, filename = parts
            listing += 1
            by_delivery.setdefault((lab_id, delivery_id), []).append({**v, "filename": filename, "listing": listing})
    for versions in by_delivery.values():
        # S3 times are whole seconds, so two uploads can tie. S3 lists each key's versions
        # newest first, so on a tie the later listing position is the older version.
        versions.sort(key=lambda v: (v["LastModified"], -v["listing"]))
    return by_delivery


def _sha256_hex(s3, key, version_id):
    """The SHA-256 S3 stored at upload, converted from base64 to the manifest's hex."""
    attrs = s3.get_object_attributes(Bucket=BUCKET, Key=key, VersionId=version_id, ObjectAttributes=["Checksum"])
    b64 = attrs.get("Checksum", {}).get("ChecksumSHA256")
    return base64.b64decode(b64).hex() if b64 else None


def _pin(s3, lab_id, delivery_id, versions):
    """Return (PinnedDelivery, None, False) if the delivery is complete. Otherwise
    (None, reason, wrong): wrong is True when what arrived is wrong, not just late."""
    manifests = [v for v in versions if v["filename"] == "manifest.json"]
    if not manifests:
        return None, "no manifest yet", False
    # The newest manifest says what the delivery contains; among identical copies of it,
    # the first one is pinned, so a byte-identical re-upload changes nothing.
    newest = _sha256_hex(s3, manifests[-1]["Key"], manifests[-1]["VersionId"])
    m = next(v for v in manifests if _sha256_hex(s3, v["Key"], v["VersionId"]) == newest)
    manifest = json.loads(s3.get_object(Bucket=BUCKET, Key=m["Key"], VersionId=m["VersionId"])["Body"].read())
    pinned = PinnedDelivery(lab_id, delivery_id, manifest)
    pinned.objects["manifest.json"] = ObjectVersion(m["Key"], m["VersionId"], newest, m["Size"])
    for entry in manifest["files"]:
        for v in versions:   # oldest first: the earliest matching version is the one that landed
            if v["filename"] == entry["key"] and v["Size"] == entry["bytes"] \
                    and _sha256_hex(s3, v["Key"], v["VersionId"]) == entry["sha256"]:
                pinned.objects[entry["key"]] = ObjectVersion(v["Key"], v["VersionId"], entry["sha256"], v["Size"])
                break
        else:
            if any(v["filename"] == entry["key"] for v in versions):
                return None, (f"{entry['key']} arrived but does not match its manifest fingerprint "
                              f"(expected {entry['bytes']} bytes, SHA-256 {entry['sha256'][:12]}...)"), True
            return None, f"{entry['key']} declared in the manifest, not arrived", False
    return pinned, None, False


def _record(conn, lab_id, delivery_id, state, reason, last_object_at, now, rejected_files=None, waiting_on=None):
    conn.execute("""
        INSERT INTO assay.delivery (lab_id, delivery_id, state, reason, last_object_at, rejected_files,
                                    waiting_on, changed_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (lab_id, delivery_id) DO UPDATE
        SET state = EXCLUDED.state, reason = EXCLUDED.reason, last_object_at = EXCLUDED.last_object_at,
            rejected_files = coalesce(EXCLUDED.rejected_files, assay.delivery.rejected_files),
            waiting_on = EXCLUDED.waiting_on, changed_at = EXCLUDED.changed_at
    """, (lab_id, delivery_id, state, reason, last_object_at, rejected_files, waiting_on, now))


@dataclass
class DeliveryStatus:
    """What a person sees about one delivery."""
    lab_id: str
    delivery_id: str
    state: str          # waiting, landed or failed
    reason: str | None  # why it is waiting or failed
    objects: dict       # filename -> ObjectVersion it landed from (empty unless landed)


def deliveries(conn):
    rows = conn.execute("""
        SELECT lab_id, delivery_id, state, reason FROM assay.delivery ORDER BY lab_id, delivery_id
    """).fetchall()
    out = []
    for lab_id, delivery_id, state, reason in rows:
        objects = {key.rsplit("/", 1)[1]: ObjectVersion(key, version_id, sha256, size)
                   for key, version_id, sha256, size in conn.execute("""
                       SELECT key, version_id, sha256, bytes FROM assay.source_object
                       WHERE lab_id = %s AND delivery_id = %s
                   """, (lab_id, delivery_id))}
        out.append(DeliveryStatus(lab_id, delivery_id, state, reason, objects))
    return out


def sweep(s3, conn, now, on_complete, quiet=QUIET_PERIOD, depends_on=lambda conn: ""):
    """Look at the lab's bucket once. Hand each newly complete delivery to on_complete(pinned, conn).
    depends_on(conn) fingerprints what ingest may be waiting for (the clinic files): a delivery
    ingest found not ready is tried again only when its files or that fingerprint change."""
    known = {(r[0], r[1]): r[2:] for r in conn.execute(
        "SELECT lab_id, delivery_id, state, reason, rejected_files, waiting_on FROM assay.delivery")}
    for (lab_id, delivery_id), versions in _versions(s3).items():
        state, old_reason, rejected_files, waiting_on = known.get((lab_id, delivery_id), (None,) * 4)
        if state == "landed":
            _note_later_uploads(s3, conn, lab_id, delivery_id, versions, old_reason, now)
            continue
        last_object_at = max(v["LastModified"] for v in versions)
        pinned, reason, wrong = _pin(s3, lab_id, delivery_id, versions)
        if pinned and pinned.fingerprint() == rejected_files:
            continue   # ingest already rejected exactly these files; a person has to act
        if pinned:
            tried_with = hashlib.sha256(f"{pinned.fingerprint()}|{depends_on(conn)}".encode()).hexdigest()
            if tried_with == waiting_on:
                # Ingest said not ready, and nothing it waits on has arrived since: don't ingest
                # again, only fail it once the quiet period has passed.
                if state == "waiting" and now - last_object_at > quiet:
                    with conn.transaction():
                        _record(conn, lab_id, delivery_id, "failed", old_reason, last_object_at, now,
                                waiting_on=waiting_on)
                continue
            try:
                _land(conn, pinned, last_object_at, now, on_complete)
                log.info("delivery %s/%s landed", lab_id, delivery_id)
            except DeliveryNotReady as e:
                with conn.transaction():
                    state = "failed" if now - last_object_at > quiet else "waiting"
                    _record(conn, lab_id, delivery_id, state, f"not ready: {e}", last_object_at, now,
                            waiting_on=tried_with)
            except Exception as e:
                # Rolled back, so nothing half-landed. Only our own rejection messages are
                # shown: any other error's message could quote a row of the data.
                why = f"ingest rejected it: {e}" if isinstance(e, DeliveryRejected) \
                    else f"ingest crashed with {type(e).__name__}; see the pipeline logs"
                with conn.transaction():
                    _record(conn, lab_id, delivery_id, "failed", why, last_object_at, now, pinned.fingerprint())
                log.warning("delivery %s/%s failed: %s", lab_id, delivery_id, why)
            continue
        with conn.transaction():
            if wrong or now - last_object_at > quiet:
                # Silent for too long: a person needs to look. Not retried; if the missing
                # file turns up later, the next sweep finds the delivery complete and lands it.
                _record(conn, lab_id, delivery_id, "failed", reason, last_object_at, now)
            else:
                _record(conn, lab_id, delivery_id, "waiting", reason, last_object_at, now)


def _note_later_uploads(s3, conn, lab_id, delivery_id, versions, noted, now):
    """A landed delivery is final: nothing uploaded into it later is used, because its results are
    records. But a later file that differs from what landed (a lab correction, say) is reported
    on the delivery for a person to act on, never silently ignored. The listing's ETags make the
    check free; a mismatch is confirmed by SHA-256, since an ETag isn't always a content hash."""
    landed = {key: (version_id, sha) for key, version_id, sha in conn.execute(
        "SELECT key, version_id, sha256 FROM assay.source_object WHERE lab_id = %s AND delivery_id = %s",
        (lab_id, delivery_id))}
    etag = {v["Key"]: v["ETag"] for v in versions if landed.get(v["Key"], ("",))[0] == v["VersionId"]}
    changed = sorted({v["filename"] for v in versions
                      if v["Key"] not in landed
                      or (v["ETag"] != etag.get(v["Key"])
                          and _sha256_hex(s3, v["Key"], v["VersionId"]) != landed[v["Key"]][1])})
    reason = (f"landed; a later upload of {', '.join(changed)} differs from what landed and is not used: "
              "a person has to decide what it means") if changed else None
    if reason != noted:
        with conn.transaction():
            conn.execute("UPDATE assay.delivery SET reason = %s, changed_at = %s WHERE lab_id = %s AND delivery_id = %s",
                         (reason, now, lab_id, delivery_id))
        if reason:
            log.warning("delivery %s/%s: %s", lab_id, delivery_id, reason)


def _land(conn, pinned, last_object_at, now, on_complete):
    """Record the pinned versions and run ingest in one transaction: all of it or none of it."""
    with conn.transaction():
        _record(conn, pinned.lab_id, pinned.delivery_id, "landed", None, last_object_at, now)
        for v in pinned.objects.values():
            conn.execute("""
                INSERT INTO assay.source_object (lab_id, delivery_id, bucket, key, version_id, sha256, bytes)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (pinned.lab_id, pinned.delivery_id, BUCKET, v.key, v.version_id, v.sha256, v.bytes))
        on_complete(pinned, conn)


def watch(s3, conn, on_complete, quiet=QUIET_PERIOD, every=5, stop=lambda states: False):
    """Sweep forever, every few seconds: how deliveries are picked up with nobody involved.
    stop(states) ends the loop, given every delivery's state (used by the demo).

    Production would also subscribe to S3 event notifications for speed, and keep this
    sweep as the safety net, since notifications can be lost."""
    while True:
        sweep(s3, conn, datetime.now(timezone.utc), on_complete, quiet)
        if stop([d.state for d in deliveries(conn)]):
            return
        time.sleep(every)


def pinned(s3, conn, lab_id, delivery_id):
    """A landed delivery, pinned to the exact versions it landed from."""
    status = next(d for d in deliveries(conn) if (d.lab_id, d.delivery_id) == (lab_id, delivery_id))
    m = status.objects["manifest.json"]
    manifest = json.loads(s3.get_object(Bucket=BUCKET, Key=m.key, VersionId=m.version_id)["Body"].read())
    return PinnedDelivery(lab_id, delivery_id, manifest, dict(status.objects))
