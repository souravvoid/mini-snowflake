"""Snowflake-style 64-bit ID generator, independent of HTTP and database layers."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.core.state import TimestampStore

TIMESTAMP_BITS = 41
WORKER_ID_BITS = 10
SEQUENCE_BITS = 12

MAX_WORKER_ID = (1 << WORKER_ID_BITS) - 1
MAX_SEQUENCE = (1 << SEQUENCE_BITS) - 1
MAX_TIMESTAMP = (1 << TIMESTAMP_BITS) - 1

SEQUENCE_SHIFT = 0
WORKER_ID_SHIFT = SEQUENCE_BITS
TIMESTAMP_SHIFT = WORKER_ID_SHIFT + WORKER_ID_BITS  # 22

DEFAULT_EPOCH_MS = 1_700_000_000_000  # 2023-11-14T22:13:20Z
DEFAULT_MAX_ROLLBACK_MS = 5
MAX_ID = (1 << 63) - 1
UNIX_EPOCH_UTC = datetime(1970, 1, 1, tzinfo=UTC)


class SnowflakeError(Exception):
    """Base exception for Snowflake generator failures."""


class InvalidWorkerIdError(SnowflakeError):
    """Raised when worker_id is not an integer in 0..1023."""


class InvalidEpochError(SnowflakeError):
    """Raised when epoch_ms is negative or in the future."""


class InvalidTimestampError(SnowflakeError):
    """Raised when the clock yields a timestamp outside the 41-bit range."""


class ClockRollbackError(SnowflakeError):
    """Raised when the clock moves backwards relative to the last generated ID."""


class InvalidIdError(SnowflakeError):
    """Raised when an ID passed to decode() is not a non-negative 63-bit integer."""


@dataclass(frozen=True, slots=True)
class DecodedID:
    """Bit fields recovered from a Snowflake ID."""

    timestamp_ms: int
    created_at: datetime
    worker_id: int
    sequence: int


@dataclass(frozen=True, slots=True)
class GeneratorStats:
    """Point-in-time snapshot of one generator's configuration and state."""

    worker_id: int
    epoch_ms: int
    max_rollback_ms: int
    last_timestamp_ms: int | None
    sequence: int
    generated_count: int
    stateful: bool


def decode(id_: int, *, epoch_ms: int = DEFAULT_EPOCH_MS) -> DecodedID:
    """Extract timestamp, worker ID, and sequence from a Snowflake ID."""
    if isinstance(id_, bool) or not isinstance(id_, int):
        raise InvalidIdError("id_ must be an int")
    if not 0 <= id_ <= MAX_ID:
        raise InvalidIdError(f"id_ must be between 0 and {MAX_ID}")

    timestamp_ms = id_ >> TIMESTAMP_SHIFT
    worker_id = (id_ >> WORKER_ID_SHIFT) & MAX_WORKER_ID
    sequence = id_ & MAX_SEQUENCE
    created_at = UNIX_EPOCH_UTC + timedelta(milliseconds=epoch_ms + timestamp_ms)
    return DecodedID(
        timestamp_ms=timestamp_ms,
        created_at=created_at,
        worker_id=worker_id,
        sequence=sequence,
    )


def _system_time_ms() -> int:
    """Return current Unix time in milliseconds using integer nanoseconds."""
    return time.time_ns() // 1_000_000


class SnowflakeGenerator:
    """Generate time-sortable 64-bit IDs for one unique worker ID.

    Thread-safe within a single process via a lock; process boundaries and
    worker ID allocation are external deployment concerns.
    """

    def __init__(
        self,
        worker_id: int,
        *,
        epoch_ms: int = DEFAULT_EPOCH_MS,
        clock: Callable[[], int] = _system_time_ms,
        sleep: Callable[[float], None] = time.sleep,
        max_rollback_ms: int = DEFAULT_MAX_ROLLBACK_MS,
        state_store: TimestampStore | None = None,
    ) -> None:
        if isinstance(worker_id, bool) or not isinstance(worker_id, int):
            raise InvalidWorkerIdError("worker_id must be an int")
        if not 0 <= worker_id <= MAX_WORKER_ID:
            raise InvalidWorkerIdError(
                f"worker_id must be between 0 and {MAX_WORKER_ID}, got {worker_id}"
            )
        if isinstance(epoch_ms, bool) or not isinstance(epoch_ms, int) or epoch_ms < 0:
            raise InvalidEpochError("epoch_ms must be a non-negative int")
        if epoch_ms > clock():
            raise InvalidEpochError("epoch_ms cannot be in the future")
        if (
            isinstance(max_rollback_ms, bool)
            or not isinstance(max_rollback_ms, int)
            or max_rollback_ms < 0
        ):
            raise ValueError("max_rollback_ms must be a non-negative int")

        self.worker_id = worker_id
        self.epoch_ms = epoch_ms
        self.max_rollback_ms = max_rollback_ms
        self._clock = clock
        self._sleep = sleep
        self._state_store = state_store
        self._lock = threading.Lock()
        self._last_timestamp_ms = -1
        self._sequence = 0
        self._generated_count = 0
        self._must_advance = False

        if state_store is not None:
            persisted_unix_ms = state_store.load()
            if persisted_unix_ms is not None:
                self._last_timestamp_ms = persisted_unix_ms - epoch_ms
                self._must_advance = True

    def _current_time_ms(self) -> int:
        """Return milliseconds elapsed since the configured epoch."""
        return self._clock() - self.epoch_ms

    def _validate_timestamp(self, timestamp_ms: int) -> int:
        """Reject relative timestamps outside the 41-bit range."""
        if timestamp_ms < 0:
            raise InvalidTimestampError("clock returned a timestamp before the epoch")
        if timestamp_ms > MAX_TIMESTAMP:
            raise InvalidTimestampError(
                "timestamp exceeds 41-bit range; adjust epoch_ms"
            )
        return timestamp_ms

    def _wait_next_millis(self, last_timestamp_ms: int) -> int:
        """Wait until the clock advances strictly past last_timestamp_ms."""
        timestamp_ms = self._current_time_ms()
        while timestamp_ms <= last_timestamp_ms:
            self._sleep(0.001)
            timestamp_ms = self._current_time_ms()
        return timestamp_ms

    def _handle_rollback(self, timestamp_ms: int) -> int:
        """Wait for small rollbacks to catch up; reject larger ones."""
        rollback_ms = self._last_timestamp_ms - timestamp_ms
        if rollback_ms > self.max_rollback_ms:
            raise ClockRollbackError(
                f"clock moved backwards by {rollback_ms} ms "
                f"(max tolerated: {self.max_rollback_ms} ms)"
            )
        while timestamp_ms < self._last_timestamp_ms:
            self._sleep(0.001)
            timestamp_ms = self._current_time_ms()
            rollback_ms = self._last_timestamp_ms - timestamp_ms
            if rollback_ms > self.max_rollback_ms:
                raise ClockRollbackError(
                    f"clock moved backwards by {rollback_ms} ms "
                    f"(max tolerated: {self.max_rollback_ms} ms)"
                )
        return timestamp_ms

    def _wait_restart_advance(self) -> int:
        """Wait for the clock to strictly pass persisted state, bounded by tolerance."""
        rollback_ms = self._last_timestamp_ms - self._current_time_ms()
        if rollback_ms > self.max_rollback_ms:
            raise ClockRollbackError(
                f"clock moved backwards by {rollback_ms} ms "
                f"(max tolerated: {self.max_rollback_ms} ms)"
            )
        while self._current_time_ms() <= self._last_timestamp_ms:
            self._sleep(0.001)
            rollback_ms = self._last_timestamp_ms - self._current_time_ms()
            if rollback_ms > self.max_rollback_ms:
                raise ClockRollbackError(
                    f"clock moved backwards by {rollback_ms} ms "
                    f"(max tolerated: {self.max_rollback_ms} ms)"
                )
        return self._validate_timestamp(self._current_time_ms())

    def generate(self) -> int:
        """Return the next unique, positive, time-sortable 63-bit integer ID."""
        with self._lock:
            timestamp_ms = self._validate_timestamp(self._current_time_ms())

            if self._must_advance:
                timestamp_ms = self._wait_restart_advance()
            elif timestamp_ms < self._last_timestamp_ms:
                timestamp_ms = self._validate_timestamp(
                    self._handle_rollback(timestamp_ms)
                )

            candidate_sequence = (
                (self._sequence + 1) & MAX_SEQUENCE
                if timestamp_ms == self._last_timestamp_ms
                else 0
            )
            if timestamp_ms == self._last_timestamp_ms and candidate_sequence == 0:
                timestamp_ms = self._validate_timestamp(
                    self._wait_next_millis(self._last_timestamp_ms)
                )
                candidate_sequence = 0

            # Persist high-water state before committing in-memory state and emitting
            # an ID: a failed save must never leave memory ahead of disk.
            if self._state_store is not None and timestamp_ms > self._last_timestamp_ms:
                self._state_store.save(self.epoch_ms + timestamp_ms)

            self._must_advance = False
            self._last_timestamp_ms = timestamp_ms
            self._sequence = candidate_sequence
            self._generated_count += 1
            return (
                (timestamp_ms << TIMESTAMP_SHIFT)
                | (self.worker_id << WORKER_ID_SHIFT)
                | candidate_sequence
            )

    def decode(self, id_: int) -> DecodedID:
        """Decode an ID using this generator's configured epoch."""
        return decode(id_, epoch_ms=self.epoch_ms)

    def stats(self) -> GeneratorStats:
        """Return a consistent snapshot of this generator's state."""
        with self._lock:
            return GeneratorStats(
                worker_id=self.worker_id,
                epoch_ms=self.epoch_ms,
                max_rollback_ms=self.max_rollback_ms,
                last_timestamp_ms=(
                    self._last_timestamp_ms if self._last_timestamp_ms >= 0 else None
                ),
                sequence=self._sequence,
                generated_count=self._generated_count,
                stateful=self._state_store is not None,
            )
