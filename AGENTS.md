# AGENTS.md — Mini-Snowflake

## Toolchain (verify, don't guess)
- `uv` only (never pip/requirements.txt). `.python-version` pins 3.12; system `python3` is 3.15 — always `uv run`.
- `[tool.uv] package = false`; pytest `pythonpath = ["."]`; imports are `from app...` (no `src/`).
- Ruff: line-length 88, `E,F,I,UP`, double quotes. Verify with `uv run ruff check . && uv run ruff format --check .`.
- DB tests: `MINI_SNOWFLAKE_DATABASE_URL` must point at a reachable PostgreSQL. On this host, Docker daemon is down and system Postgres on 5432 rejects `mini` (ident auth); a private local cluster runs on `127.0.0.1:5433` (`mini`/`mini`/`mini_snowflake`) under `/tmp/opencode/pgdata` — start with `pg_ctl -D /tmp/opencode/pgdata -o "-p 5433 -k /tmp/opencode/pgsock -c listen_addresses=127.0.0.1" start`. Without a reachable DB, 4 integration tests skip: report them as skipped, never passed.
- Benchmark: `uv run python -m benchmarks.benchmark` (use `-m` so `app` imports resolve).

## Architecture (one-way dependency: adapters -> core)
- `app/core/generator.py`, `app/core/state.py`: stdlib-only, independent of FastAPI/SQLAlchemy. Injectable `clock`/`sleep`, `generate()`/`decode()`/`stats()`, `max_rollback_ms=5`, optional `FileTimestampStore` (atomic `fsync` + `os.replace` of absolute Unix ms).
- `app/main.py`, `app/schemas.py`, `app/config.py`: FastAPI adapter; `get_settings()`/`get_generator()` are `@lru_cache` process-wide singletons; sync `def` routes run in threadpool; `get_session()` is request-scoped. `MINI_SNOWFLAKE_*` env validated at startup in `lifespan`; `database_url` is `SecretStr`; 500s are generic + logged, 409 only for psycopg `23505`.
- `app/db.py`, `app/models.py`, `migrations/` (alembic.ini), `docker-compose.yml`: `generated_records` (`BIGINT PK`, `TIMESTAMP`, `INTEGER`), `POST /records/generate`.
- `tests/conftest.py`: autouse `reset_app_state` disposes engine + clears settings/generator/engine/sessionmaker caches. `tests/test_api.py` overrides `get_generator` with a zero-arg callable (FastAPI inspects override signatures).
- `docs/`: canonical design docs; `AGENTS.md` stays short. Engineering standard: `personal-engineering-playbook` skill (https://github.com/souravvoid/personal-engineering-playbook), adapted to declared local-only scope.
- Explicit scope: no CI, no auth/CORS/rate limiting/TLS, no Kafka/Redis/K8s, no production security claim. `created_at` is UTC-naive `TIMESTAMP` per brief.

## Execution contract for future sessions (do not jitter)
1. **Audience = recruiter / GitHub portfolio.** Every change must be explainable in a system-design interview and demonstrable from README/docs; no speculative abstractions or untested claims.
2. **Sequenced work, one gate at a time:**
   - Gate 1: Fix all `python-reviewer` findings in order HIGH → MEDIUM → LOW, each with a regression test that fails before the fix (RED) and passes after (GREEN). Specifically: state-save ordering (`save()` before in-memory commit / fail closed on failure), restart-path rollback tolerance + bounded wait, `STATE_PATH=""` validator, `ValidationError` handler scoping, `os.unlink` cleanup suppression, `InvalidIdError` docstring, `127.0.0.1` binding in docker-compose.
   - Gate 2: Worker-ID lease + fencing demo: Alembic migration adding a `worker_leases` table (worker_id PK, owner_token, expires_at) and a `fencing_token BIGINT` column on `generated_records`; DB-backed `WorkerLeaseStore` acquiring/renewing/releasing a lease with unique worker_id enforcement; monotonic fencing token assigned at generation time and checked on insert (reject stale owners with 409); endpoints/tests simulating two workers and a stale-owner insert. Keep `app/core/` stdlib-only — leases/fencing live in an adapter module.
   - Gate 3: Portfolio polish: README architecture diagram + quickstart + honest feature/limitation table, docs updated for lease/fencing, verified benchmark numbers, clean `git status`, meaningful commit per gate, push to `origin/master` only when asked.
3. **Verification gate before declaring any step done:** `uv run ruff check . && uv run ruff format --check .` and `pytest` with a real PostgreSQL URL (report passed/skipped honestly), plus live smoke test for any new endpoint. Never weaken an assertion to get green.
4. **Token efficiency:** read config + relevant files once; batch independent tool calls; no repeated full-file dumps, no long tutorials in chat, no re-explaining established phases. Write precise diffs, state exact commands and results, then stop and wait for the next gate.

## Current open state
- Commit `2205a69` on `master`, pushed to `souravvoid/mini-snowflake` (public). All review findings are **unfixed** as of this file; Gate 1 is next.
