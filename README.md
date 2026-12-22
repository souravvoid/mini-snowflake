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
app/            FastAPI application (entrypoint: app.main:app)
app/core/       Snowflake generator (pure stdlib, no HTTP/DB imports)
tests/          pytest suite
pyproject.toml  project metadata, dependencies, Ruff and pytest config
uv.lock         locked dependency resolution (commit this)
.env.example    placeholder for local environment settings
```

Because `[tool.uv] package = false`, this is not an installable package: `pytest`
adds the repository root to `pythonpath`, so imports use `from app.main import app`.
`.env` is gitignored; copy `.env.example` when local settings are needed.

## Run

```bash
uv run uvicorn app.main:app --reload
```

The initial `GET /health` endpoint confirms that the FastAPI application starts.

## Check

```bash
uv run pytest -v
uv run pytest tests/test_health.py -v
uv run pytest --cov=app --cov-report=term-missing
uv run ruff check .
uv run ruff format --check .
```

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

PostgreSQL, HTTP endpoints, and benchmarks are not implemented yet.
