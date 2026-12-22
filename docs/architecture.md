# Architecture

## Problem

A distributed service needs unique, time-sortable IDs without paying for a
database round-trip on every insert.

**Why not database auto-increment?** `SERIAL`/`BIGSERIAL` or MySQL
`AUTO_INCREMENT` centralizes ID allocation in one database primary node. Every
write that needs an ID must reach that node, its sequence lock serializes
allocations, and it becomes a write bottleneck and a single point of failure
for ID generation. Sharding auto-increment across databases requires
offsets/step sizes that must be coordinated manually.

**Why not UUIDv4?** A random 128-bit UUID needs no coordinator, but its bits
carry no time or worker information. It is not time-sortable, so inserting it
as a clustered primary key (e.g. PostgreSQL B-tree) scatters writes across the
index and hurts cache locality and insert throughput; it also uses 16 bytes
instead of 8. (UUIDv7 fixes the ordering issue but is a different design;
this project implements the Snowflake bit layout explicitly to learn it.)

A Snowflake-style generator assigns each active process a unique 10-bit worker
ID and builds a 63-bit integer from the current millisecond, that worker ID,
and a per-millisecond sequence counter. Generation is local and CPU-only; the
database only stores records.

## Layers and module ownership

```text
HTTP / ASGI adapter          app/main.py, app/schemas.py, app/config.py
  ├── Depends(get_generator) -> one process-wide SnowflakeGenerator
  └── Depends(get_session)   -> one request-scoped SQLAlchemy Session

Core ID generation (stdlib only)  app/core/generator.py, app/core/state.py
  ├── SnowflakeGenerator.generate() / decode() / stats()
  └── FileTimestampStore (optional local high-water timestamp)

Persistence (demo only)      app/db.py, app/models.py, migrations/, docker-compose.yml
  └── generated_records table in PostgreSQL

Tests                        tests/ (unit, API, integration, scale)
Benchmarks                   benchmarks/benchmark.py
```

The dependency arrow is one-way: `app/main.py` and `app/db.py` import from
`app/core/`, never the reverse. `app/core/` imports only the Python standard
library, so the generator can be used from a CLI, queue worker, or test without
FastAPI or SQLAlchemy installed. PostgreSQL never participates in generating an
ID.

## Request flow

1. `POST /ids?n=1000` → FastAPI validates `n` (`1..100000`) with `Query`.
2. `Depends(get_generator)` returns the `@lru_cache`-ed singleton created from
   `MINI_SNOWFLAKE_*` settings (`app/config.py`).
3. The route calls `generator.generate()` `n` times. The generator's
   `threading.Lock` serializes timestamp/sequence updates inside this process.
4. Pydantic serializes the list of integers into `IdsResponse`.
5. For `POST /records/generate`, the same generator produces one ID, and
   `Depends(get_session)` supplies a SQLAlchemy `Session` that inserts one
   `GeneratedRecord` and commits. If the primary key conflicts, the session
   closes (rolling back) and the API returns `409`.

## Concurrency and locking

`threading.Lock` in `SnowflakeGenerator.generate()` makes the compound state
`(last_timestamp_ms, sequence)` atomic across threads sharing one generator
instance in one process. `@lru_cache` on `get_generator()` is what makes that
instance shared across requests — `Depends` alone caches only per request.

A process-local lock **does not** coordinate separate processes or hosts. If two
processes run with the same `worker_id`, their locks are independent and
duplicate IDs are possible. Uniqueness across processes depends entirely on
assigning unique worker IDs; see [clock-handling.md](clock-handling.md) for
lease and fencing concerns.

## Worker ID assignment

The 10-bit worker ID allows 1024 distinct values (`0..1023`). This project
takes `worker_id` from `MINI_SNOWFLAKE_WORKER_ID` (default `0`) and does **not**
allocate it automatically. In a real deployment, a coordinator (a database
lease table, ZooKeeper/etcd, or a cloud control plane) must assign and renew
unique worker IDs, and downstream storage must fence stale owners. Those are
deployment concerns outside this learning project.

## PostgreSQL integration

`docker-compose.yml` starts PostgreSQL 18 on port 5432; `uv run alembic upgrade
head` applies revision `0001` to create:

```text
generated_records
  id         BIGINT PRIMARY KEY      -- Snowflake ID, autoincrement=False
  created_at TIMESTAMP               -- UTC naive, derived from decode(id_).created_at
  worker_id  INTEGER                 -- 10-bit worker ID
```

`BIGINT` is signed 64-bit and fits our 63-bit IDs; the primary-key B-tree index
enforces uniqueness as a database-level backstop and makes lookups by ID fast.
`created_at` is derived from the ID's own timestamp via `decode()` so the row
and the ID agree even if the host clock changes later. PostgreSQL is a
demonstration store, not a dependency of ID generation.

## Known limitations and future improvements

See [design-decisions.md](design-decisions.md#known-limitations) for the full
list. In short: local-disk restart state is single-host, worker ID assignment
is manual, clock rollback beyond 5 ms fails closed, and no multi-host
coordination, fencing, or high-availability story is implemented.
