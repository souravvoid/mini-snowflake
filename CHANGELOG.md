# Changelog

All notable changes to Mini-Snowflake are recorded here.

## Unreleased — Portfolio polish and documentation
- Added Mermaid architecture diagram (`docs/architecture.mmd`, embedded in README and `docs/architecture.md`) and bit-layout diagram in `docs/snowflake-algorithm.md`.
- Added the "Why this project exists" narrative, status badges, README quickstart, endpoint table, verify commands, and an honest feature/limitation table.
- Added `docs/README.md` documentation index and maintenance rules, plus `docs/structure.md` proposed FastAPI layout reference.
- Added `CHANGELOG.md` and MIT `LICENSE`; corrected architecture limitations wording.

## 2034acf — Worker ID leases and fencing
- Migrations `0002` (`worker_leases`, `generated_records.fencing_token`) and `0003` (`worker_fencing`).
- `app/leases.py`: `WorkerLeaseStore` acquire/renew/release with row locks, 30 s expiry, monotonic fencing tokens, `assert_fencing_allowed`.
- Endpoints `/leases/acquire`, `/leases/renew`, `/leases/release`; `/records/generate` records and enforces the fencing token (409 on stale owner).

## 9a60b29 — Full-repo review fixes
- **High:** persist high-water state before committing in-memory state (prevents restart duplicates on transient save failure).
- **Medium:** bounded, rollback-tolerant restart wait; empty `MINI_SNOWFLAKE_STATE_PATH` treated as unset; Postgres compose bound to loopback.
- **Low:** scoped config validation to lifespan startup, suppressed temp cleanup errors, corrected `InvalidIdError` docstring.

## 2205a69 / 51d2a56 — FastAPI hardening
- Eager settings validation in `lifespan`, `SecretStr` DSN, generic logged 500s, `409` scoped to psycopg `23505`, OpenAPI error responses, shared test fixture cache clearing.

## 9a60b29 → earlier — Core feature phases
- Core Snowflake generator (41/10/12 bits, thread lock, injectable clock/sleep), `decode()`, configurable rollback, `FileTimestampStore`, FastAPI endpoints, PostgreSQL persistence, deterministic test suite, benchmark CLI, six design documents.
