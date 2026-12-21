-- What the landing zone knows about each delivery, and exactly which object versions it used.

CREATE TABLE assay.delivery (
    lab_id          text NOT NULL,
    delivery_id     text NOT NULL,
    state           text NOT NULL CHECK (state IN ('waiting', 'landed', 'failed')),
    reason          text,                 -- why it is waiting or failed, for a person to read
    last_object_at  timestamptz NOT NULL, -- newest object seen; drives the quiet period
    rejected_files  text,                 -- fingerprint of the files ingest rejected; never retried
    waiting_on      text,                 -- the files and clinic files ingest last found not ready with;
                                          -- tried again only when one of them changes
    changed_at      timestamptz NOT NULL,
    PRIMARY KEY (lab_id, delivery_id)
);

-- The exact object versions a landed delivery was read from. Every result traces back to these.
CREATE TABLE assay.source_object (
    lab_id       text NOT NULL,
    delivery_id  text NOT NULL,
    bucket       text NOT NULL,
    key          text NOT NULL,
    version_id   text NOT NULL,
    sha256       text NOT NULL,   -- hex, as in the manifest
    bytes        bigint NOT NULL,
    PRIMARY KEY (lab_id, delivery_id, key),
    UNIQUE (bucket, key, version_id),
    FOREIGN KEY (lab_id, delivery_id) REFERENCES assay.delivery
);

GRANT SELECT, INSERT, UPDATE ON assay.delivery TO helios_ingest;
GRANT SELECT, INSERT ON assay.source_object TO helios_ingest;
GRANT SELECT ON assay.delivery, assay.source_object TO helios_model, helios_api;
