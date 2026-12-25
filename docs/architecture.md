# Architecture

```mermaid
---
title: Mini-Snowflake — Architecture
config:
  layout: dagre
  theme: base
  themeVariables:
    background: "#0b1120"
    primaryColor: "#1e293b"
    primaryTextColor: "#f1f5f9"
    primaryBorderColor: "#38bdf8"
    lineColor: "#94a3b8"
---
flowchart LR
    Client(["Client / curl / TestClient"])

    subgraph API["HTTP Adapter · app/ (FastAPI)"]
        direction TB
        Routes["Routes<br/>/id · /ids · /id/{id}/decode<br/>/stats · /records/generate<br/>/leases/acquire|renew|release"]
        DI["DI Singletons<br/>@lru_cache settings · generator<br/>request-scoped session"]
        Schemas["Pydantic v2<br/>response models · validation"]
    end

    subgraph Core["Core · app/core/ (stdlib only)"]
        direction TB
        Gen["SnowflakeGenerator<br/>threading.Lock · 41/10/12 bits<br/>rollback ≤5 ms · decode · stats"]
        Store["FileTimestampStore<br/>fsync + atomic os.replace<br/>high-water Unix ms"]
    end

    subgraph Coord["Coordination · app/leases.py"]
        Leases["WorkerLeaseStore<br/>acquire / renew / release<br/>assert_fencing_allowed"]
    end

    subgraph PG["PostgreSQL 18 · migrations 0001–0003"]
        Tables[("generated_records (BIGINT PK, fencing_token)<br/>worker_leases (worker_id PK)<br/>worker_fencing (high-water token)")]
    end

    Client --> Routes
    Routes --> DI
    Routes --> Schemas
    Routes --> Gen
    Routes --> Leases
    DI -. "settings / DSN" .-> Gen
    Gen -. "optional" .-> Store
    Gen -->|"ID only — no DB call"| Schemas
    Leases -->|"SELECT FOR UPDATE"| Tables
    Routes -->|"insert under fencing check"| Tables

    classDef adapter fill:#1e3a5f,stroke:#38bdf8,stroke-width:1.5px,color:#f0f9ff
    classDef core fill:#064e3b,stroke:#34d399,stroke-width:1.5px,color:#ecfdf5
    classDef coord fill:#4c1d95,stroke:#c084fc,stroke-width:1.5px,color:#f5f3ff
    classDef data fill:#78350f,stroke:#fbbf24,stroke-width:1.5px,color:#fffbeb
    classDef entry fill:#075985,stroke:#7dd3fc,stroke-width:1.5px,color:#f0f9ff

    class Routes,DI,Schemas adapter
    class Gen,Store core
    class Leases coord
    class Tables data
    class Client entry

    style API fill:#0f172a,stroke:#38bdf8,stroke-width:1px,color:#e2e8f0
    style Core fill:#0f172a,stroke:#34d399,stroke-width:1px,color:#e2e8f0
    style Coord fill:#0f172a,stroke:#c084fc,stroke-width:1px,color:#e2e8f0
    style PG fill:#0f172a,stroke:#fbbf24,stroke-width:1px,color:#e2e8f0
```

Source: [docs/architecture.mmd](architecture.mmd) · [Open in Mermaid Live](https://mermaid.live/edit#pako:jVZtc-I2EP4rGt-XZIrB5uUCTCfTJFxyzKVXGrj2w7mTkS0JNMgSJ8mXMEn-e9eSAQMZWj5geXf1aF-eXfklyBShwTAIwzCRlltBh-h3Lnk4leqJCbykKCnaUdxFVzpbcEszW2iayExJxufDRCIk8FoVdogInpcahOyC5gCTYrN7_QtrjlNBjduCQJkt51oVkgxREnyI0jhuR0nglSvNc6zXN0oo7dQxbQ866YF6Rp_tzoTFrMcGBybXShOqd0adfkpYf2MkuKQ73aCLO-lWx5S0tzjnYl0qx9JS3UAFDw2WJjRUc9ZAZm0szcOCw3IrLgFcMplQT9kCa4vuHzzmjeBU2rPvSeBXqIWyQgt4zKixXpYE_5wn0tubIp1rvFqgq8kYNn2ezSboiuAV-AJFiaL0AuHVqoXObrGxYHMOm_3O8ke4hmJxJdHseid9gFJRA2h-8WuqW5ctTjZ4sDS1deuFk7cWoSVJvKmx2O4s4ATIsGnNqaQa28pGUKi8aeHsRwE-vGpQPsG_E--5OCrDGo3RlMu5oFZJ789vQhePGc4WFBlqLSi3J1YHKe0MNf1RQOZCk6kVJWBsDMS7d8QUUHJcBjxZEwwMz9DPdrXZrOBEinIITmxP-IkFJ9jWcagkRyW5UZqWhYRHvRaQDgoFMZYIniIlxfr_FOWOSsDadtzdXpB2oSkmkITmvcqWm8O6cSuOWnEbpdz6rGklRNlVZb-2P3Z7KN_G5Au4eXMl3E-S9dHcckFnPIeU4nzlhA6ZmbXM0C8IXMohf8o0NV0JnHntgs8X4RMuSflN8mc49j8SB4xxmYMnly7T9Qx68jRX6z0P750Utv2t9JJq97pzsGIaNJLjmns6HK810Jj2kVGZQRYfsYDGpOSkk5O7kjDKWJho0z_vUdzfuJhzsCh9NiiKotjNxg6sOnvuztyo-36WBJvOII9Vr6Cz6_Hd-OsMTb400MYnq5ZUnjtvn1yAjz4N6Kx6hQ6dfNkzqLais1r-PUwSnB-HVk2cMLysRoAX-7UTj8ZHoqp5juRA0COZr5AXQ0uHTRib2-5todH0axKgZn0zLLyZWpUJxaIycHWtmYSXrzCBR66bNpeRVGh0jTKoZRK87vvpHam2TT_df7qZods_HtC3yehq9qk099U5jACsuSyZguBSgmRuEgzY2bK-zW_MBPBqRBnC1URmXIgh3FQd3GMNYzXUYlhdONVr-MSJXQzjZm_13MjcxfOBRWzA2AFkOUUqvOhjl3bSHV6XdAaDE3g0Y4T1jvCAeRVgN4vJoLcFzKJ-l2WnHOyxzpGDMCBxhXfR7_SiXcAsTVm7ewqPsZSmB3hATb3eRHzRG_R3Dl4Q0jntYJXBGmRV1cZo3KiosalS3QjI1XBcc_muayoKubTV5Z4BLvq6uOotF8R2lNi1oOXFvYmKxRdtfJoXtSq2aZ9FdaSbGiUOoN6jxGmoHRsOsN5lwymsyd37QO_S4BgoaAQ51TnmJBi-BO5DEb5Fyw_H4K0R4MKqKVw9wdDqgr79Cw)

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

Coordination adapter         app/leases.py
  └── WorkerLeaseStore: acquire/renew/release worker ID leases, assert_fencing_allowed

Persistence (demo only)      app/db.py, app/models.py, migrations/, docker-compose.yml
  └── generated_records, worker_leases, worker_fencing in PostgreSQL

Tests                        tests/ (unit, API, integration, scale, leases)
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

## Worker ID assignment and fencing

The 10-bit worker ID allows 1024 distinct values (`0..1023`). The app's own
generator takes `worker_id` from `MINI_SNOWFLAKE_WORKER_ID` (default `0`), and
`app/leases.py` demonstrates a PostgreSQL-backed coordinator:

- `worker_leases(worker_id PK, owner_token, expires_at, fencing_token)` grants
  exclusive ownership of a worker ID. `SELECT ... FOR UPDATE` serializes
  acquisition; `fencing_token` increments on each re-acquisition after expiry.
- `POST /leases/acquire` (201), `POST /leases/renew` (200), and
  `POST /leases/release` (204) enforce that only the current `owner_token` can
  renew or release. Conflicting acquisition returns `409`.
- `worker_fencing(worker_id PK, fencing_token, owner_token)` stores the
  high-water committed token per worker. `POST /records/generate` calls
  `assert_fencing_allowed()` inside the insert transaction (row-locked), so an
  insert from a stale owner or with a lower token is rejected with `409`
  (`StaleOwnerError`) and the transaction rolls back.
- Twitter's original Snowflake used ZooKeeper for worker-number assignment;
  this PostgreSQL lease/fencing table is a small, database-only analogue that
  demonstrates the same principle without adding infrastructure.

## PostgreSQL integration

`docker-compose.yml` starts PostgreSQL 18 on port 5432; `uv run alembic upgrade
head` applies revision `0001` to create:

```text
generated_records
  id             BIGINT PRIMARY KEY  -- Snowflake ID, autoincrement=False
  created_at     TIMESTAMP           -- UTC naive, derived from decode(id_).created_at
  worker_id      INTEGER             -- 10-bit worker ID
  fencing_token  BIGINT NOT NULL     -- active lease token, default 0 for unleased demo writes

worker_leases
  worker_id      SMALLINT PRIMARY KEY
  owner_token    TEXT NOT NULL
  expires_at     TIMESTAMPTZ NOT NULL
  fencing_token  BIGINT NOT NULL

worker_fencing
  worker_id      SMALLINT PRIMARY KEY
  fencing_token  BIGINT NOT NULL
  owner_token    TEXT NOT NULL
```

`BIGINT` is signed 64-bit and fits our 63-bit IDs; the primary-key B-tree index
enforces uniqueness as a database-level backstop and makes lookups by ID fast.
`created_at` is derived from the ID's own timestamp via `decode()` so the row
and the ID agree even if the host clock changes later. PostgreSQL is a
demonstration store, not a dependency of ID generation.

## Known limitations and future improvements

See [design-decisions.md](design-decisions.md#known-limitations) for the full
list. In short: local-disk restart state is single-host, worker ID assignment
still relies on an externally configured `MINI_SNOWFLAKE_WORKER_ID`, leases
have no automatic renewal loop, clock rollback beyond 5 ms fails closed, and
there is no cross-service fencing contract or high-availability deployment.
