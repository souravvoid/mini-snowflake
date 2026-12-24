# Snowflake algorithm

## Bit layout

Every ID is a positive 63-bit integer (top bit `0`, so it fits in a signed 64-bit
`BIGINT`):

```text
 bit:  62 ........................ 22 | 21 ...... 12 | 11 ........ 0
      [  41-bit timestamp (ms)      ][ 10-bit worker ][ 12-bit sequence ]
```

| Field | Bits | Range | Meaning |
|---|---|---|---|
| Timestamp | 41 | `0 .. 2^41 - 1` (`2,199,023,255,551` ms) | Milliseconds since `epoch_ms` |
| Worker ID | 10 | `0 .. 1023` | Unique ID of the generating process |
| Sequence | 12 | `0 .. 4095` | Counter for IDs in the same millisecond |

```mermaid
---
config:
  layout: dagre
  theme: base
  themeVariables:
    background: "#0b1120"
    primaryTextColor: "#f1f5f9"
    lineColor: "#94a3b8"
---
flowchart LR
    S["Sign bit 0<br/>bit 63"]
    T["Timestamp · 41 bits<br/>bits 62..22<br/>ms since epoch"]
    W["Worker ID · 10 bits<br/>bits 21..12<br/>0..1023"]
    Q["Sequence · 12 bits<br/>bits 11..0<br/>0..4095"]
    S --- T --- W --- Q
    style S fill:#334155,stroke:#94a3b8,color:#f8fafc
    style T fill:#064e3b,stroke:#34d399,color:#ecfdf5
    style W fill:#4c1d95,stroke:#c084fc,color:#f5f3ff
    style Q fill:#78350f,stroke:#fbbf24,color:#fffbeb
```

`DEFAULT_EPOCH_MS = 1_700_000_000_000` (2023-11-14T22:13:20Z). Subtracting a
recent epoch keeps the 41-bit field usable until roughly **2093-07-21**
(~69.7 years), instead of ~2039 if Unix epoch `0` were used directly.

## Encoding: shifts and OR

```python
ID = (timestamp_ms << 22) | (worker_id << 12) | sequence
```

`<< n` shifts bits left by `n` positions, which is multiplication by `2**n` but
expressed in the units the algorithm actually cares about (bits). Left-shifting
reserves the low bits for smaller fields:

- `timestamp_ms << 22` moves the timestamp above the 10 + 12 = 22 lower bits.
- `worker_id << 12` moves the worker ID above the 12 sequence bits.
- `sequence` stays in bits `0..11`.

`|` (bitwise OR) merges the three fields. Because their bit ranges do not
overlap, OR is equivalent to addition without carry; all three fields can be
recovered losslessly.

### Worked binary example

Take `timestamp_ms = 1000`, `worker_id = 42`, `sequence = 1`:

```text
timestamp 1000 = ...000 1111101000  (41 bits)
worker    42   = 0000101010         (10 bits)
sequence  1    = 000000000001       (12 bits)

63-bit ID = 00000000000000000000000000000001111101000 0000101010 000000000001
          = 4,194,476,033  (decimal)
```

Splitting `format(4_194_476_033, "063b")` back into 41 / 10 / 12 bits gives
`1000`, `42`, and `1`. Verified by `tests/test_decode.py`.

## Generation algorithm

`SnowflakeGenerator.generate()` holds `self._lock` for the whole sequence so
no two threads interleave reads and writes of `(last_timestamp_ms, sequence)`:

1. `timestamp_ms = self._clock() - self.epoch_ms` (`_current_time_ms()`).
   `_system_time_ms()` uses `time.time_ns() // 1_000_000` to avoid float
   rounding from `int(time.time() * 1000)`.
2. Validate: `0 <= timestamp_ms <= MAX_TIMESTAMP`; otherwise raise
   `InvalidTimestampError`.
3. If `_must_advance` (restart with persisted state), wait until
   `timestamp_ms > _last_timestamp_ms` (strictly), then clear the flag.
4. Else if `timestamp_ms < _last_timestamp_ms`, call `_handle_rollback()`
   (see [clock-handling.md](clock-handling.md)).
5. If `timestamp_ms == _last_timestamp_ms`:
   - `_sequence = (_sequence + 1) & MAX_SEQUENCE` where `MAX_SEQUENCE = 4095`.
     Masking wraps `4095 -> 0`.
   - If the sequence wrapped to `0`, call `_wait_next_millis(last_timestamp_ms)`
     and use the new millisecond with sequence `0`.
6. Else (new millisecond): reset `_sequence = 0`.
7. Set `_last_timestamp_ms = timestamp_ms`, increment `_generated_count`, save
   high-water state if a store is attached and the timestamp advanced, and
   return the OR-assembled ID.

This means a single worker can emit at most **4096 IDs per millisecond**
(~4.096 million IDs/second ceiling). Actual throughput is lower because of
real-clock waits, lock overhead, and per-call timing; see
[design-decisions.md](design-decisions.md#benchmark-results).

## Decoding: shifts and masks

Decoding inverts each shift:

```python
timestamp_ms = id_ >> 22  # no mask needed: highest field
worker_id = (id_ >> 12) & MAX_WORKER_ID  # & 1023 clears timestamp bits
sequence = id_ & MAX_SEQUENCE  # & 4095 keeps lowest 12 bits
```

For non-negative integers, `x & (2**n - 1)` is equivalent to `x % 2**n`: it
selects the lowest `n` bits. `timestamp_ms` needs no mask because it is the
highest field and `id_ < 2**63` guarantees at most 41 bits remain after the
right shift.

`decode()` rejects non-integers, `bool`, negatives, and `id_ >= 2**63` with
`InvalidIdError`. The UTC datetime is computed as
`datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=epoch_ms + timestamp_ms)`
— exact integer milliseconds, no float drift from `fromtimestamp(ms / 1000)`.

`SnowflakeGenerator.decode(id_)` uses the instance's `epoch_ms`; the module
function `decode(id_, *, epoch_ms=...)` lets callers specify an epoch explicitly.
The bit fields are epoch-independent, but `created_at` is only meaningful if
the decoding epoch matches the encoding epoch.
