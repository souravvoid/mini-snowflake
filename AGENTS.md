# AGENTS.md

## Toolchain
- Use `uv` (Python pinned to 3.12 in `.python-version`; `uv.lock` is the resolved source of truth).
- `pyproject.toml` sets `[tool.uv] package = false`: this repo is **not** an installable package. `pytest` sets `pythonpath = ["."]`, so imports resolve from the repo root (e.g. `from app.main import app`).
- System `python3` is 3.15; `.python-version` pins 3.12 for `uv`. Always run via `uv run` so commands use `.venv` (Python 3.12.15) and locked deps.

## Layout and architecture
- `docs/` holds canonical design docs (architecture, snowflake algorithm, clock handling, API reference, design decisions/benchmark results); keep them in sync with code.
- Follow the `personal-engineering-playbook` skill (https://github.com/souravvoid/personal-engineering-playbook) for engineering/review standards, adapted to this learning project's explicit scope: local-only, no auth/CORS/rate limiting, and `TIMESTAMP WITHOUT TIME ZONE` per the brief.
- Real entrypoint is `app.main:app` (FastAPI: `/health`, `/id`, `POST /ids?n=1000`, `/id/{id}/decode`, `/stats`). `get_generator()` is `@lru_cache`-ed so one generator is shared per process. There is no `src/` package.
- `pydantic-settings` (`app/config.py:get_settings`, `@lru_cache`) reads `MINI_SNOWFLAKE_*` env vars from `.env.example`, validates them in FastAPI's `lifespan`, and stores `database_url` as `SecretStr` (use `.get_secret_value()`). 500 responses are generic and logged; 409 only for psycopg `23505`. `docker-compose.yml` provides Postgres 18 on 5432; `alembic.ini` + `migrations/` hold revision `0001` creating `generated_records` (`id BIGINT PK`, `created_at TIMESTAMP`, `worker_id INTEGER`). `app/db.py` has cached engine + request-scoped session; `app/models.py` has `GeneratedRecord`; `POST /records/generate` inserts one row (409 on duplicate PK).
- Per `README.md`, `app/core/generator.py` and `app/core/state.py` are stdlib-only and must stay independent of the HTTP/DB layers. Generator has injectable `clock`/`sleep`, `decode()`/`DecodedID`, `max_rollback_ms=5` (wait ≤5 ms, `ClockRollbackError` >5 ms), and optional `FileTimestampStore` for local high-water timestamp persistence.

## Commands
- Dev server: `uv run uvicorn app.main:app --reload`
- Single test / all tests: `uv run pytest tests/test_health.py -v` / `uv run pytest -v`
- Coverage: `uv run pytest --cov=app --cov-report=term-missing`
- Benchmark: `uv run python -m benchmarks.benchmark` (use `-m` so `app` imports resolve from repo root)
- Lint and format check: `uv run ruff check .` and `uv run ruff format --check .`
- Ruff config (`pyproject.toml`): line-length 88, rules `E,F,I,UP`, double quotes.
- API tests override `app.dependency_overrides[get_generator]` with a zero-argument callable; FastAPI inspects the override's signature as dependencies.
- Integration tests (`tests/test_db_integration.py`) skip if PostgreSQL is unreachable; set `MINI_SNOWFLAKE_DATABASE_URL` to run them (and clear `get_settings`/`get_engine`/`get_sessionmaker` caches when switching DB URLs).
- Tests use injected fake clocks and must not add real `time.sleep` durations; `tests/test_scale.py` covers 1M IDs / 10 workers deterministically.
