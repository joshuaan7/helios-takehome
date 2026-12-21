# The identity store is a schema behind one module, standing in for a dedicated PHI store

The industry pattern is a dedicated store for identifying details (AWS HealthLake, Google Cloud Healthcare API, or a data privacy vault), reached only through its permission-checked, logged API, while the rest of the system holds opaque patient references. The build can't use a cloud account, so the identity store is a Postgres schema in the same database, reached only through one module with three functions (`store`, `read`, `age_at_draw` in `vault.py`). The model, scoring and API run as a database user with no permission on that schema, identifying values are encrypted with per-patient keys from a local stand-in for AWS KMS, and every `reveal` is written to an insert-only audit log with who, what, when and why.

## Considered options

- **A separate database.** A starker wall (the model's user can't even connect), but registering a patient would span two databases with no single transaction, so a crash could leave a patient half-registered.
- **A separate local HTTP service, mirroring HealthLake.** The same guarantee with more moving parts in a four-hour build.

## Consequences

In production the module's insides become HealthLake calls (FHIR Patient resources) and nothing outside it changes, because nothing outside it touches identity data. CloudTrail would log who and when; the purpose ("why") the brief asks for still needs our own audit record.
