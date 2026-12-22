# Design decisions, testing, and benchmarks

## Why this design

The problem and the auto-increment vs UUIDv4 comparison are in
[architecture.md](architecture.md). The bit math is in
[snowflake-algorithm.md](snowflake-algorithm.md), and clock/restart behavior in
[clock-handling.md](clock-handling.md). This file records the trade-offs, how
the implementation is verified, and measured results.

## Key decisions

| Decision | Rationale | Trade-off |
|---|---|---|
| `app/core/` is standard library only | Generation must work without FastAPI, SQLAlchemy, or PostgreSQL; easier to reason about and test | Duplicate config plumbing between core constructor and `app/config.py` |
| Custom epoch `1_700_000_000_000` (2023-11-14) | Smaller relative timestamps fit 41 bits until ~2093 instead of ~2039 | Every service decoding IDs must agree on the epoch |
| 41 / 10 / 12 bit split | Matches Twitter Snowflake: ~69.7 years, 1024 workers, 4096 IDs/ms/worker | Fixed allocation; changing bit widths later breaks ID compatibility |
| `threading.Lock` inside generator + `@lru_cache` DI singleton | Makes `(last_timestamp, sequence)` atomic across threads in one process; prevents accidental generator-per-request | Does not coordinate processes or hosts |
| `time.time_ns() // 1_000_000` | Integer nanoseconds avoid float rounding in `int(time.time() * 1000)` | Assumes wall clock is monotonic enough; rollback policy handles the rest |
| Sleep 1 ms on sequence exhaustion | Avoids burning CPU spinning; simple and predictable | A 4096 IDs/ms/worker ceiling; occasional ~1 ms latency tail |
| Rollback `<= 5 ms` waits, `> 5 ms` raises | Absorbs small NTP/scheduling jitter; fails closed on large jumps | Requests can fail with `503` during serious clock errors |
| Persist absolute Unix ms via `fsync` + `os.replace` | Atomic same-directory rename prevents partial state; absolute time survives epoch changes | One `fsync` per millisecond when state is enabled; local disk only |
| Save high-water state only when timestamp advances | Avoids writing on every ID (100 same-ms IDs → 1 write) | If the process crashes mid-millisecond, no newer timestamp to persist — safe because all emitted IDs used the persisted timestamp or later |
| `BIGINT PRIMARY KEY, autoincrement=False` | Fits 63-bit IDs; DB enforces uniqueness as a backstop; no sequence bypass | Extra B-tree maintenance on every insert; gaps from failed commits are expected |
| `created_at TIMESTAMP` derived from `decode(id_)` | Row timestamp matches the ID's embedded time even if the clock changes later | `TIMESTAMP WITHOUT TIME ZONE` holds UTC-naive values; callers must know they are UTC |
| No Redis/Kafka/Kubernetes/dashboards | Avoids infrastructure the algorithm does not need | No built-in cross-host worker ID allocation or fencing |
| `TestClient` for HTTP benchmark | Self-contained, zero extra services | Measures ASGI stack in-process, not TCP/Uvicorn/network |
| Eager settings validation in `lifespan` + `SecretStr` DSN | Bad config fails at startup with JSON, never leaks DB password in `repr()` | Settings must remain valid at process start |
| Generic logged 500s; 409 only for psycopg `23505` | Avoids exposing state paths/internal text and misclassifying other integrity errors | Operators need server logs for diagnosis; API clients get less detail |
| Per-route `responses` in OpenAPI | `/docs` matches the documented 400/409/500/503 error contract | Error models must be kept in sync with handlers |

## Test methodology

Run everything with:

```bash
MINI_SNOWFLAKE_DATABASE_URL="postgresql+psycopg://mini:mini@localhost:5432/mini_snowflake" \
  uv run pytest -q --cov=app --cov-report=term-missing
```

- **Deterministic time:** injectable `clock` and `sleep` let tests simulate
  3 ms rollbacks, 100 ms rollbacks, sequence exhaustion at 4096, restart
  advance, and 1,000,000 IDs without any `time.sleep` or timing assumptions.
  `ThreadSafeFakeClock` protects shared fake time with its own lock in
  concurrent tests.
- **Scale:** 1,000,000 IDs from one generator (2.04 s), 100,000 IDs from 10
  independent workers (0.39 s), 32,000 IDs from 16 threads sharing one
  generator (0.27 s) — all verified unique.
- **Assertions:** the 1M test also asserts the exact fake-clock tick count
  `(999_999 // 4096)`, catching waits that are skipped or too long. No
  assertion was weakened to make a failing test pass; failures led to code or
  harness fixes (future-epoch input, FastAPI dependency override signature,
  `sessionmaker` usage).
- **PostgreSQL:** `tests/test_db_integration.py` truncates `generated_records`
  per test and verifies persisted rows, raw duplicate `INSERT` →
  `IntegrityError`, duplicate-ID endpoint → `409`, and full BIGINT range. These
  4 tests skip if no database is reachable at `MINI_SNOWFLAKE_DATABASE_URL`.
- **Result:** **87 passed**, 1 harmless `StarletteDeprecationWarning`
  (`httpx` vs `httpx2` in `TestClient`), **100% coverage** of `app/` (345
  statements), ~7.9 s total with PostgreSQL running (83 passed, 4 skipped
  without a database).

## Benchmark results

`uv run python -m benchmarks.benchmark` on this machine (measured, not
estimated):

```text
Environment:
  Python:        3.12.15 (CPython)
  OS:            Linux 7.3.9-300.fc45.x86_64 (x86_64)
  CPU:           12th Gen Intel(R) Core(TM) i5-1235U, cores: 12
  Config:        worker_id=0, epoch_ms=1700000000000, max_rollback_ms=5, state_store=None
  Core IDs:      1,000,000
  HTTP requests: 5,000 (in-process TestClient, no network)

Core SnowflakeGenerator.generate() (no persistence)
  Total IDs:       1,000,000 | Elapsed: 0.642 s | IDs/sec: 1,557,360
  Average: 0.0006 ms | p50: 0.0005 ms | p95: 0.0008 ms | p99: 0.0014 ms | Max: 0.1864 ms

FastAPI GET /id via in-process TestClient
  Total IDs:       5,000 | Elapsed: 8.648 s | IDs/sec: 578
  Average: 1.7193 ms | p50: 1.5396 ms | p95: 3.1404 ms | p99: 4.8087 ms | Max: 34.3080 ms
```

Interpretation:
- Percentiles use nearest-rank over `time.perf_counter_ns()` samples; latency
  includes the timer calls themselves.
- The core max (`0.1864 ms`) is `_wait_next_millis` after 4096 IDs in one
  millisecond. Throughput is ~1.56M IDs/s, below the 4.096M/s mathematical
  ceiling, because real 1 ms waits and lock/timer overhead dominate.
- HTTP is ~1,500× slower per ID due to FastAPI DI, routing, Pydantic
  validation/serialization, and `TestClient` overhead — not the bit algorithm.
  A harness mistake was caught and fixed: using `TestClient` without a context
  manager created a new AnyIO portal per request (~3.5 ms/req vs ~1.46 ms/req
  with `with TestClient(app)`).
- Numbers are host-specific; re-run on your own machine before quoting them.

## Known limitations

- **Local-disk restart state only:** `FileTimestampStore` protects one worker
  restarting on one host; no file locking between processes, no multi-host
  recovery, no durability across disk loss.
- **Manual worker ID assignment:** no lease allocator; two active generators
  with the same `worker_id` can collide.
- **No leases, stale-worker detection, or fencing tokens** in downstream
  storage.
- **Per-worker monotonicity only:** clock skew between hosts means IDs are not
  perfectly globally time-sortable.
- **Rollback > 5 ms fails closed** (`503`); persistent large clock errors stop
  ID generation.
- **Finite horizon:** 41-bit timestamp from `DEFAULT_EPOCH_MS` overflows around
  2093-07-21; `InvalidTimestampError` is raised rather than wrapping.
- **Per-worker throughput ceiling:** 4096 IDs/ms (~4.096M/s).
- **HTTP benchmark excludes TCP/Uvicorn/network**; it is an in-process ASGI
  measurement.
- **Not secured for untrusted networks:** there is no authentication,
  authorization, CORS restriction, TLS, or rate limiting. `docker-compose.yml`
  and `Settings` use local development credentials (`mini`/`mini`). Treat this
  as a local learning service only.

### Security posture (what is actually implemented)

Following the `personal-engineering-playbook` security baseline, the repo has:
server-side input validation (`Query`, Pydantic, `decode()`), `SecretStr` DB DSN,
generic logged 500 responses with no stack traces or internal paths in replies,
parameterized ORM queries, a database uniqueness constraint, gitignored `.env`,
and locked dependencies (`uv.lock`). No vulnerability scanner or auth mechanism
is configured, and no production security claim is made. Note also that
`created_at` uses UTC-naive `TIMESTAMP WITHOUT TIME ZONE` because the project
brief specifies `created_at TIMESTAMP`, diverging from the playbook's default
of timezone-aware timestamps.

## Future improvements

1. Database-backed worker ID lease table with renewal, expiration, and a
   fencing token column on `generated_records`.
2. Replace local-file high-water state with transactional database state (or
   etcd) for multi-host safety.
3. Add a real end-to-end HTTP benchmark over TCP/Uvicorn using `httpx` to
   complement the in-process ASGI measurement.
4. Simulate multiple worker processes in tests to demonstrate lease handoff
   and fencing rejection of stale owners.
5. Structured metrics/logging (rollback count, wait count, IDs/sec) and an
   epoch-migration playbook for long-lived deployments.
6. Compare empirically with UUIDv4/UUIDv7 insert performance on PostgreSQL.
