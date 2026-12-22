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

The Snowflake generator, PostgreSQL integration, and benchmarks are intentionally
not part of this foundation phase.
