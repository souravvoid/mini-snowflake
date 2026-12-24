# Clock handling and restart safety

Two failure modes can break timestamp-based IDs: the wall clock moving
backwards, and a process restart losing in-memory state. Neither is solved by
a process-local lock.

## Clock rollback policy

`max_rollback_ms` defaults to `5` (`DEFAULT_MAX_ROLLBACK_MS`); `0` gives strict
rejection.

| Backwards jump | Behavior |
|---|---|
| `0 < delta <= max_rollback_ms` (default 1–5 ms) | Wait in 1 ms steps via `self._sleep(0.001)` until the clock reaches `_last_timestamp_ms`, then continue with the normal same-millisecond sequence increment. Never emit an ID with an older timestamp. |
| `delta > max_rollback_ms` (e.g. 100 ms) | Raise `ClockRollbackError` immediately (fail closed); no ID is emitted. |
| `0` tolerance (`max_rollback_ms=0`) | Any backwards jump raises `ClockRollbackError`. |

`_handle_rollback()` re-checks the tolerance on **every** iteration of the wait
loop: if the clock slips further while waiting, it raises instead of looping
indefinitely. `_validate_timestamp()` also rejects negative relative
timestamps (clock before epoch) and values exceeding the 41-bit maximum, and
is re-applied after every wait.

Small NTP corrections and VM scheduling jitter are usually a few milliseconds,
so waiting is safer than failing requests; a large jump usually indicates a
real time error where generating IDs would risk duplicates or broken
ordering. The API maps `ClockRollbackError` and `InvalidTimestampError` to
`503 Service Unavailable`.

### Deterministic testing

`clock` (returns Unix ms as `int`) and `sleep` are constructor parameters.
Tests substitute a `FakeClock` whose `sleep` advances fake time by exactly
1 ms, so 3 ms and 100 ms rollbacks, sequence exhaustion, and restart waits
are tested without real `time.sleep` or timing flakiness.

## Restart safety with persisted high-water state

Pass `state_store=FileTimestampStore(Path(...))` (or set
`MINI_SNOWFLAKE_STATE_PATH`) to protect against a process restarting with the
same `worker_id` while its system clock is still at or before the last used
timestamp. Without persisted state, a restart resets `_last_timestamp_ms` to
`-1` and can reuse the same `(timestamp, worker_id, sequence)` tuple.

`FileTimestampStore` stores a single integer: the **absolute Unix ms** of the
high-water timestamp.

- **Safe updates:** write to a `NamedTemporaryFile` in the same directory,
  `flush()` + `os.fsync()`, then `os.replace(tmp, path)` (atomic rename on the
  same filesystem). A `finally` block removes the temp file if anything fails,
  so readers never see a partial file and failed writes leave no `.tmp` debris.
- **Fail closed:** `load()` raises `InvalidStateError` on corrupt, empty,
  non-integer, or negative state rather than silently resetting to `0` (which
  would permit duplicate IDs). The API maps this to `500`.
- **Absolute time:** storing Unix ms rather than the relative 41-bit value
  means changing `epoch_ms` on restart still respects the original high-water
  instant (`persisted_unix_ms - epoch_ms`).
- **Strict advance on restart:** if state is loaded, `_must_advance = True`.
  The first `generate()` waits until `_current_time_ms() > _last_timestamp_ms`
  (strictly) before emitting anything, with sequence `0`.
- **Write frequency:** state is saved only when `timestamp_ms >
  previous_timestamp_ms`, i.e. at most once per millisecond, not once per ID.

### Limitations of file-based persistence

This is local-disk state for **one worker on one host**. It does not:
- coordinate two processes on the same host sharing a `worker_id` (no file
  locking is implemented),
- survive loss, restoration, or cloning of the local disk,
- provide multi-host recovery or consensus.

It is **not** a complete multi-host production recovery solution.

## Separate distributed deployment concerns

The 10-bit worker ID space has only 1024 slots. Running multiple active hosts
safely requires infrastructure deliberately absent from this learning project:

1. **Worker ID allocation:** a coordinator (DB lease table, etcd/ZooKeeper, or
   control plane) assigns a unique worker ID to each active generator. Never
   share a worker ID across simultaneously active generators.
2. **Lease expiration:** each worker renews its assignment; if it stops
   renewing, the coordinator may reclaim the ID for another worker.
3. **Stale workers:** a long GC pause or VM suspend can let an old process
   resume *after* its lease expired, still emitting IDs with a worker ID now
   owned by someone else. Local restart state cannot detect this.
4. **Fencing tokens:** downstream storage must validate a monotonically
   increasing owner/generation token so writes from stale owners are rejected
   (e.g. reject a `generated_records` insert whose fencing token is older than
   the last committed token for that worker).

### Fencing and distributed operation (demonstrated in `app/leases.py`)

The project now demonstrates the allocation and fencing pieces in PostgreSQL
without adding external infrastructure:

1. `worker_leases` (PK `worker_id`) + `SELECT ... FOR UPDATE` give exclusive
   ownership of a worker ID with a random `owner_token` and 30-second expiry.
   Two callers racing for the same ID serialize; the loser gets `409`.
2. When a lease expires, a new owner acquires it with `fencing_token + 1`.
3. `worker_fencing` stores the committed high-water `(fencing_token, owner_token)`
   per worker. Every `POST /records/generate` locks that row and rejects a stale
   owner or lower token with `409` before inserting.

This closes the stale-owner hole for PostgreSQL-backed writes: a paused process
that resumes with an old `owner_token` can no longer insert into
`generated_records`. It is still a **demonstration** — no automatic lease
renewal loop, no ZooKeeper/etcd consensus, no multi-database fencing contract,
and no cross-service authorization on `/leases/*`.

Even with these controls, IDs are monotonic **per worker**, not globally:
clock skew between hosts means a later ID from worker A can be smaller than an
earlier ID from worker B. Do not claim perfect global ordering.
