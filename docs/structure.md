# Proposed FastAPI project structure (reference, not yet applied)

This document records the target layout for scaling Mini-Snowflake's HTTP
adapter while preserving the current verified behaviour. **No application code
has been moved** — use this as a refactor checklist when the project grows.

## Why consider it

Today `app/main.py` holds route bodies, dependency singletons, exception
handlers, and lifespan together (~280 lines). That is fine for a ~9-endpoint
learning project, but a conventional FastAPI layout scales better when a
reviewer opens the repo looking for clean separation of concerns:

- `main.py` becomes an app factory + lifespan + top-level handlers only.
- Route handlers stay thin and delegate multi-step operations to services.
- Request/response schemas are grouped by feature instead of one growing file.
- Adapter ownership is explicit at the folder level (`api/`, `infra/`, `core/`).

## Target layout

```text
mini-snowflake/
├── pyproject.toml, uv.lock, .python-version, .env.example, alembic.ini
├── docker-compose.yml
├── app/
│   ├── main.py                 # FastAPI factory, lifespan, exception handlers
│   ├── api/
│   │   ├── __init__.py
│   │   ├── deps.py             # get_settings, get_generator, get_session
│   │   └── routes/
│   │       ├── health.py       # GET /health
│   │       ├── ids.py          # GET /id, POST /ids, /id/{id}/decode, /stats
│   │       ├── records.py      # POST /records/generate
│   │       └── leases.py       # /leases/acquire|renew|release
│   ├── core/                   # stdlib ONLY — boundary unchanged
│   │   ├── generator.py
│   │   ├── state.py
│   │   └── errors.py           # SnowflakeError hierarchy
│   ├── infra/                  # adapters
│   │   ├── config.py           # pydantic-settings (from app/config.py)
│   │   ├── db.py               # engine, Base, session (from app/db.py)
│   │   ├── leases.py           # WorkerLeaseStore (from app/leases.py)
│   │   └── models.py           # ORM tables (from app/models.py)
│   ├── schemas/                # Pydantic models split by feature
│   │   ├── ids.py
│   │   ├── records.py
│   │   ├── leases.py
│   │   └── errors.py           # ErrorResponse
│   └── services/
│       └── record_service.py   # generate ID + fencing check + insert
├── migrations/versions/        # 0001–0003 unchanged
├── tests/                      # conftest.py + test_api/, test_core/, test_integration/
├── benchmarks/
└── docs/                       # this index, Mermaid sources
```

## Mapping from current files

| Current | Proposed |
|---|---|
| `app/main.py` (routes + DI + handlers) | `app/main.py` (factory/handlers) + `app/api/deps.py` + `app/api/routes/*.py` |
| `app/config.py` | `app/infra/config.py` |
| `app/db.py`, `app/models.py` | `app/infra/db.py`, `app/infra/models.py` |
| `app/leases.py` | `app/infra/leases.py` |
| `app/schemas.py` | `app/schemas/{ids,records,leases,errors}.py` |
| `app/core/generator.py`, `app/core/state.py` | unchanged (optionally extract `errors.py`) |
| `create_record()` body | `app/services/record_service.py` |
| `tests/test_*.py` | optionally grouped into `tests/api/`, `tests/core/`, `tests/integration/` |

## Invariants to preserve during any refactor

1. `app/core/` imports only the Python standard library.
2. `get_settings()`, `get_generator()`, `get_engine()`, and `get_sessionmaker()`
   remain `@lru_cache(maxsize=1)` process-wide singletons; `Depends` alone is
   per-request.
3. `lifespan` validates settings eagerly and disposes the pooled engine on shutdown.
4. Error mapping stays unchanged: 400 invalid ID, 409 duplicate/stale lease,
   503 clock, 500 generic + logged.
5. `tests/conftest.py` clears all four caches and disposes the engine between tests.
6. `pyproject.toml` `[tool.pytest.ini_options] pythonpath = ["."]` is unchanged.

## Honest trade-off

Do **not** apply this just to look "enterprise". Ten small files add import
indirection, and the current flat `app/` is easier to trace in a 15-minute
interview. Apply it only when the project needs more endpoints or collaborators.
