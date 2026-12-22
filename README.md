# Mini-Snowflake

A learning project for a time-sortable, Snowflake-style distributed ID generator.
The generator will remain independent of the HTTP API and database integrations.

## Requirements

- Python 3.12 or newer (`.python-version` pins 3.12 for `uv`)
- [uv](https://docs.astral.sh/uv/)

`uv` manages the virtual environment and records resolved dependencies in
`uv.lock`. The system `python3` may be a different version; always use `uv run`
so commands execute inside `.venv` with Python 3.12.

## Setup

```bash
uv sync
uv sync --check   # verify environment matches uv.lock
```

Runtime dependencies have distinct roles:

- FastAPI and Uvicorn provide the REST interface and ASGI server.
- Pydantic and pydantic-settings validate API data and environment configuration.
- SQLAlchemy, Alembic, and psycopg support the later PostgreSQL demonstration.

Development dependencies provide pytest, pytest-cov, HTTPX, and Ruff for
testing, coverage, API test requests, and linting/formatting.

## Project structure

```text
app/main.py     FastAPI routes, DI singletons, exception handlers
app/config.py   pydantic-settings environment configuration
app/schemas.py  Pydantic response models
app/db.py       SQLAlchemy engine and request-scoped sessions
app/models.py   GeneratedRecord ORM model
app/core/       Snowflake generator + local state (pure stdlib, no HTTP/DB imports)
migrations/     Alembic migration history (alembic.ini at root)
docker-compose.yml  local PostgreSQL 18 for development
benchmarks/     throughput and latency measurements
docs/           architecture, algorithm, clock handling, API, design decisions
tests/          pytest suite
pyproject.toml  project metadata, dependencies, Ruff and pytest config
uv.lock         locked dependency resolution (commit this)
.env.example    documented optional environment variables
```

Because `[tool.uv] package = false`, this is not an installable package: `pytest`
adds the repository root to `pythonpath`, so imports use `from app.main import app`.
`.env` is gitignored; copy `.env.example` when local settings are needed.

## Run

```bash
docker compose up -d postgres   # local PostgreSQL on localhost:5432
uv run alembic upgrade head     # create generated_records
uv run uvicorn app.main:app --reload
```

`GET /health` confirms that the FastAPI application starts. PostgreSQL is only
used for the demonstration table `generated_records`; the generator never
imports SQLAlchemy and works without a database.

## Check

```bash
uv run pytest -v
uv run pytest tests/test_health.py -v
uv run pytest --cov=app --cov-report=term-missing
uv run ruff check .
uv run ruff format --check .
```

Tests inject fake clocks and never rely on real `sleep` durations. Scale tests in
`tests/test_scale.py` cover 1,000,000 IDs from one generator and 100,000 IDs
from ten independent workers. Set `MINI_SNOWFLAKE_DATABASE_URL` to run the
PostgreSQL integration tests; they skip when no database is reachable.

## Benchmark

```bash
uv run python -m benchmarks.benchmark
uv run python -m benchmarks.benchmark --core-ids 200000 --http-requests 1000
```

Core `generate()` and FastAPI `GET /id` are measured separately with
`time.perf_counter_ns()` and nearest-rank percentiles, with no state persistence
enabled. The HTTP path uses FastAPI's in-process `TestClient` (ASGI stack only;
no TCP, Uvicorn, or network), so those numbers are not end-to-end HTTP latency.

## Core generator

`app/core/generator.py` is independent of FastAPI and SQLAlchemy (standard library
only). Bit layout of the positive 63-bit ID:

```text
[ 41-bit timestamp since epoch ][ 10-bit worker ID ][ 12-bit sequence ]
                         timestamp << 22 | worker_id << 12 | sequence
```

```python
from app.core.generator import SnowflakeGenerator

generator = SnowflakeGenerator(worker_id=1, epoch_ms=1_700_000_000_000)
id_ = generator.generate()
decoded = generator.decode(id_)
# decoded.timestamp_ms, decoded.created_at (UTC), decoded.worker_id, decoded.sequence
```

`worker_id` must be unique among simultaneously active generators (0..1023).
`clock` and `sleep` are injectable for deterministic tests.

- **Clock rollback:** `max_rollback_ms=5` by default — rollbacks up to 5 ms wait for the clock to catch up; larger rollbacks raise `ClockRollbackError` (`0` = strict rejection). IDs are never generated from an older timestamp.
- **Restart safety:** pass `state_store=FileTimestampStore(Path(...))` to persist the high-water absolute Unix ms via `fsync` + atomic `os.replace`. On restart, generation waits until the clock is strictly beyond the persisted timestamp; state is saved only when the timestamp advances (at most once per ms). This is local-disk state for one worker on one host, not multi-host recovery, worker leases, or fencing.

## HTTP API

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Liveness check (`{"status": "ok"}`) |
| GET | `/id` | Generate one ID |
| POST | `/ids?n=1000` | Generate `n` IDs (`1 <= n <= 100000`) |
| GET | `/id/{id}/decode` | Decode an ID into bit fields and UTC `created_at` |
| GET | `/stats` | Snapshot of generator config and counters |
| POST | `/records/generate` | Generate an ID and insert a `generated_records` row (201) |

`app/main.py` exposes one process-wide generator via `@lru_cache` + `Depends`.
Environment variables use the `MINI_SNOWFLAKE_` prefix (see `.env.example`):
`WORKER_ID`, `EPOCH_MS`, `MAX_ROLLBACK_MS`, `STATE_PATH`, `DATABASE_URL`.
Errors: 422 for invalid request parameters, 400 for invalid IDs to decode,
409 if an ID already exists in `generated_records`, 503 for clock
rollback/overflow, 500 for corrupt persisted state.

`generated_records` has `id BIGINT PRIMARY KEY`, `created_at TIMESTAMP`, and
`worker_id INTEGER`. The primary-key B-tree index enforces uniqueness at the
database level as a backstop; `autoincrement=False` makes clear that IDs come
from Snowflake, not PostgreSQL. `tests/test_db_integration.py` skips if no
PostgreSQL is reachable at `MINI_SNOWFLAKE_DATABASE_URL`.

## Documentation

- [Architecture and problem statement](docs/architecture.md)
- [Snowflake bit layout, encoding, and decoding](docs/snowflake-algorithm.md)
- [Clock rollback and restart safety](docs/clock-handling.md)
- [API reference](docs/api-reference.md)
- [Design decisions, test methodology, benchmark results, and limitations](docs/design-decisions.md)
- Engineering standards: [personal-engineering-playbook](https://github.com/souravvoid/personal-engineering-playbook)

