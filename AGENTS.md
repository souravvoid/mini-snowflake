# AGENTS.md

## Toolchain
- Use `uv` (Python pinned to 3.12 in `.python-version`; `uv.lock` is the resolved source of truth).
- `pyproject.toml` sets `[tool.uv] package = false`: this repo is **not** an installable package. `pytest` sets `pythonpath = ["."]`, so imports resolve from the repo root (e.g. `from app.main import app`).
- System `python3` is 3.15; `.python-version` pins 3.12 for `uv`. Always run via `uv run` so commands use `.venv` (Python 3.12.15) and locked deps.

## Layout and architecture
- Real entrypoint is `app.main:app` (FastAPI: `/health`, `/id`, `POST /ids?n=1000`, `/id/{id}/decode`, `/stats`). `get_generator()` is `@lru_cache`-ed so one generator is shared per process. There is no `src/` package.
- `pydantic-settings` reads `MINI_SNOWFLAKE_*` env vars (documented in `.env.example`). `sqlalchemy`, `alembic`, and `psycopg[binary]` are pre-installed for a later PostgreSQL demo; there are no models, DB settings, or migrations yet.
- Per `README.md`, `app/core/generator.py` and `app/core/state.py` are stdlib-only and must stay independent of the HTTP/DB layers. Generator has injectable `clock`/`sleep`, `decode()`/`DecodedID`, `max_rollback_ms=5` (wait ≤5 ms, `ClockRollbackError` >5 ms), and optional `FileTimestampStore` for local high-water timestamp persistence.

## Commands
- Dev server: `uv run uvicorn app.main:app --reload`
- Single test / all tests: `uv run pytest tests/test_health.py -v` / `uv run pytest -v`
- Coverage: `uv run pytest --cov=app --cov-report=term-missing`
- Lint and format check: `uv run ruff check .` and `uv run ruff format --check .`
- Ruff config (`pyproject.toml`): line-length 88, rules `E,F,I,UP`, double quotes.
- API tests override `app.dependency_overrides[get_generator]` with a zero-argument callable; FastAPI inspects the override's signature as dependencies.
