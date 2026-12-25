# Mini-Snowflake

[![Tests](https://img.shields.io/badge/tests-96%20passed-brightgreen)](#verify)
[![Coverage](https://img.shields.io/badge/coverage-99%25-brightgreen)](#verify)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](.python-version)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18-4169E1?logo=postgresql&logoColor=white)](docker-compose.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> A Snowflake-style **64-bit ID generator** in Python/FastAPI, built to show how
> distributed ID generation works — including the failure modes real systems hit
> (clock rollback, restarts, and stale workers).

IDs are generated locally with **zero database round-trips**; PostgreSQL is used
only for persistence and a worker-coordination demonstration.

```text
[ 41-bit timestamp since epoch ][ 10-bit worker ID ][ 12-bit sequence ]
ID = (timestamp_ms << 22) | (worker_id << 12) | sequence
```

**Jump to:** [Why this exists](#why-this-project-exists) ·
[Architecture](#architecture) · [Quickstart](#quickstart) ·
[Endpoints](#endpoints) · [Verify](#verify) ·
[Limitations](#features-and-honest-limitations) ·
[Documentation](#documentation)

## Why this project exists

- **Database auto-increment** serializes allocations through one DB primary and
  becomes a write bottleneck and single point of failure.
- **UUIDv4** needs no coordinator but is not time-sortable, so inserting it into
  a clustered B-tree primary key scatters writes and wastes 16 bytes instead of 8.
- **Snowflake** packs time, worker, and a per-ms sequence into a signed 64-bit
  integer: ~4,096 IDs/ms/worker, roughly sortable by creation time, with the
  creation timestamp embedded in the ID itself.

## Architecture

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

[Open this diagram in Mermaid Live →](https://mermaid.live/edit#pako:jVZtc-I2EP4rGt-XZIrB5uUCTCfTJFxyzKVXGrj2w7mTkS0JNMgSJ8mXMEn-e9eSAQMZWj5geXf1aF-eXfklyBShwTAIwzCRlltBh-h3Lnk4leqJCbykKCnaUdxFVzpbcEszW2iayExJxufDRCIk8FoVdogInpcahOyC5gCTYrN7_QtrjlNBjduCQJkt51oVkgxREnyI0jhuR0nglSvNc6zXN0oo7dQxbQ866YF6Rp_tzoTFrMcGBybXShOqd0adfkpYf2MkuKQ73aCLO-lWx5S0tzjnYl0qx9JS3UAFDw2WJjRUc9ZAZm0szcOCw3IrLgFcMplQT9kCa4vuHzzmjeBU2rPvSeBXqIWyQgt4zKixXpYE_5wn0tubIp1rvFqgq8kYNn2ezSboiuAV-AJFiaL0AuHVqoXObrGxYHMOm_3O8ke4hmJxJdHseid9gFJRA2h-8WuqW5ctTjZ4sDS1deuFk7cWoSVJvKmx2O4s4ATIsGnNqaQa28pGUKi8aeHsRwE-vGpQPsG_E--5OCrDGo3RlMu5oFZJ789vQhePGc4WFBlqLSi3J1YHKe0MNf1RQOZCk6kVJWBsDMS7d8QUUHJcBjxZEwwMz9DPdrXZrOBEinIITmxP-IkFJ9jWcagkRyW5UZqWhYRHvRaQDgoFMZYIniIlxfr_FOWOSsDadtzdXpB2oSkmkITmvcqWm8O6cSuOWnEbpdz6rGklRNlVZb-2P3Z7KN_G5Au4eXMl3E-S9dHcckFnPIeU4nzlhA6ZmbXM0C8IXMohf8o0NV0JnHntgs8X4RMuSflN8mc49j8SB4xxmYMnly7T9Qx68jRX6z0P750Utv2t9JJq97pzsGIaNJLjmns6HK810Jj2kVGZQRYfsYDGpOSkk5O7kjDKWJho0z_vUdzfuJhzsCh9NiiKotjNxg6sOnvuztyo-36WBJvOII9Vr6Cz6_Hd-OsMTb400MYnq5ZUnjtvn1yAjz4N6Kx6hQ6dfNkzqLais1r-PUwSnB-HVk2cMLysRoAX-7UTj8ZHoqp5juRA0COZr5AXQ0uHTRib2-5todH0axKgZn0zLLyZWpUJxaIycHWtmYSXrzCBR66bNpeRVGh0jTKoZRK87vvpHam2TT_df7qZods_HtC3yehq9qk099U5jACsuSyZguBSgmRuEgzY2bK-zW_MBPBqRBnC1URmXIgh3FQd3GMNYzXUYlhdONVr-MSJXQzjZm_13MjcxfOBRWzA2AFkOUUqvOhjl3bSHV6XdAaDE3g0Y4T1jvCAeRVgN4vJoLcFzKJ-l2WnHOyxzpGDMCBxhXfR7_SiXcAsTVm7ewqPsZSmB3hATb3eRHzRG_R3Dl4Q0jntYJXBGmRV1cZo3KiosalS3QjI1XBcc_muayoKubTV5Z4BLvq6uOotF8R2lNi1oOXFvYmKxRdtfJoXtSq2aZ9FdaSbGiUOoN6jxGmoHRsOsN5lwymsyd37QO_S4BgoaAQ51TnmJBi-BO5DEb5Fyw_H4K0R4MKqKVw9wdDqgr79Cw)

Dependencies point one way: HTTP and persistence adapters import `app/core/`;
the core never imports FastAPI or SQLAlchemy and works with the standard
library alone.

## Quickstart

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). `.python-version`
pins 3.12; always use `uv run` (bare `python3` on this machine is 3.15).

```bash
uv sync                              # create .venv from uv.lock
docker compose up -d postgres        # local PostgreSQL on 127.0.0.1:5432
uv run alembic upgrade head          # apply migrations 0001-0003
uv run uvicorn app.main:app --reload # API at http://127.0.0.1:8000 (/docs)
```

Configuration is via `MINI_SNOWFLAKE_*` environment variables (see
`.env.example`): `WORKER_ID`, `EPOCH_MS`, `MAX_ROLLBACK_MS`, `STATE_PATH`,
`DATABASE_URL`. Settings are validated at startup; `database_url` is stored as
`SecretStr` so credentials never appear in `repr()`.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness check |
| GET | `/id` | Generate one ID |
| POST | `/ids?n=1000` | Generate `n` IDs (`1..100000`) |
| GET | `/id/{id}/decode` | Decode bit fields + UTC `created_at` |
| GET | `/stats` | Generator config and counters |
| POST | `/records/generate` | Generate an ID, insert `generated_records` (201) |
| POST | `/leases/acquire` | Lease a worker ID exclusively (201 / 409) |
| POST | `/leases/renew` | Renew a lease with `?owner_token=...` (200 / 409) |
| POST | `/leases/release` | Release a lease with `?owner_token=...` (204 / 409) |

## Core generator

```python
from pathlib import Path
from app.core.generator import SnowflakeGenerator
from app.core.state import FileTimestampStore

generator = SnowflakeGenerator(
    worker_id=1,
    epoch_ms=1_700_000_000_000,
    state_store=FileTimestampStore(Path("data/state.txt")),
)
id_ = generator.generate()
decoded = generator.decode(id_)
# decoded.timestamp_ms, decoded.created_at (UTC), decoded.worker_id, decoded.sequence
```

- **Thread safety:** one `threading.Lock` makes `(last_timestamp, sequence)`
  atomic within a process; `@lru_cache` ensures one generator per process.
- **Clock rollback (`max_rollback_ms=5`):** ≤5 ms waits for the clock to catch
  up; >5 ms raises `ClockRollbackError` → HTTP 503. Never emits an older timestamp.
- **Restart safety:** `FileTimestampStore` persists the high-water **absolute
  Unix ms** via `fsync` + atomic `os.replace` *before* in-memory state advances.
  On restart, generation waits until the clock is strictly beyond it.
- **Worker leases & fencing (`app/leases.py`):** PostgreSQL leases give
  exclusive ownership of a 10-bit worker ID with an owner token and 30 s expiry;
  a monotonic `fencing_token` recorded on `generated_records` and checked under
  row lock rejects stale owners with 409.

## Verify

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q --cov=app --cov-report=term-missing
uv run python -m benchmarks.benchmark
```

Tests use injected fake clocks — no real `sleep` durations or flaky timing.
Scale tests cover 1,000,000 IDs from one generator, 100,000 IDs from 10 workers,
and 32,000 IDs from 16 threads. Set `MINI_SNOWFLAKE_DATABASE_URL` to run the
PostgreSQL integration tests; they skip when no database is reachable (currently
**96 passed** with PostgreSQL, **88 passed / 8 skipped** without).

## Features and honest limitations

| Implemented | Not implemented / limitation |
|---|---|
| 41/10/12-bit encode + decode with exact UTC ms | Not globally time-sortable under inter-host clock skew |
| Thread-safe generation, batch API, injectable clock | 4,096 IDs/ms/worker ceiling (~4.1M/s) |
| Bounded clock-rollback wait / fail-closed >5 ms | Persistent large clock errors stop ID generation |
| Atomic local high-water restart state | Local disk only: no multi-host recovery or inter-process file lock |
| PostgreSQL leases + fencing-token enforcement | Demo only: no auto-renewal loop, ZooKeeper/etcd, or cross-service auth |
| `BIGINT PK` uniqueness backstop, Alembic migrations | `created_at` is UTC-naive `TIMESTAMP` per the project brief |
| Pydantic schemas, OpenAPI error contracts, 99% coverage | No CI, auth, CORS, TLS, or rate limiting — local learning service only |
| Benchmark CLI with p50/p95/p99/max | HTTP benchmark is in-process ASGI, no TCP/Uvicorn/network |

## Documentation

- [Documentation index](docs/README.md) · [Changelog](CHANGELOG.md)
- [Architecture and problem statement](docs/architecture.md)
- [Snowflake bit layout, encoding, and decoding](docs/snowflake-algorithm.md)
- [Clock rollback, restart safety, leases, and fencing](docs/clock-handling.md)
- [API reference](docs/api-reference.md)
- [Design decisions, test methodology, benchmark results, security posture](docs/design-decisions.md)
- [Proposed FastAPI structure (reference only)](docs/structure.md)
- Engineering standard: [personal-engineering-playbook](https://github.com/souravvoid/personal-engineering-playbook)
