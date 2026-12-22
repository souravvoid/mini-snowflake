"""Snowflake-style 64-bit ID generator, independent of HTTP and database layers."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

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

        self.worker_id = worker_id
        self.epoch_ms = epoch_ms
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._last_timestamp_ms = -1
        self._sequence = 0

    def _current_time_ms(self) -> int:
        """Return milliseconds elapsed since the configured epoch."""
        return self._clock() - self.epoch_ms

    def _wait_next_millis(self, last_timestamp_ms: int) -> int:
        """Wait until the clock advances strictly past last_timestamp_ms."""
        timestamp_ms = self._current_time_ms()
        while timestamp_ms <= last_timestamp_ms:
            self._sleep(0.001)
            timestamp_ms = self._current_time_ms()
        return timestamp_ms

    def generate(self) -> int:
        """Return the next unique, positive, time-sortable 63-bit integer ID."""
        with self._lock:
            timestamp_ms = self._current_time_ms()
            if timestamp_ms < 0:
                raise InvalidTimestampError(
                    "clock returned a timestamp before the epoch"
                )
            if timestamp_ms > MAX_TIMESTAMP:
                raise InvalidTimestampError(
                    "timestamp exceeds 41-bit range; adjust epoch_ms"
                )
            if timestamp_ms < self._last_timestamp_ms:
                raise ClockRollbackError(
                    f"clock moved backwards by "
                    f"{self._last_timestamp_ms - timestamp_ms} ms"
                )

            if timestamp_ms == self._last_timestamp_ms:
                self._sequence = (self._sequence + 1) & MAX_SEQUENCE
                if self._sequence == 0:
                    timestamp_ms = self._wait_next_millis(self._last_timestamp_ms)
            else:
                self._sequence = 0

            self._last_timestamp_ms = timestamp_ms
            return (
                (timestamp_ms << TIMESTAMP_SHIFT)
                | (self.worker_id << WORKER_ID_SHIFT)
                | self._sequence
            )
