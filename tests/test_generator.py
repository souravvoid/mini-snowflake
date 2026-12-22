"""Deterministic unit tests for the core Snowflake generator."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.core.generator import (
    DEFAULT_EPOCH_MS,
    MAX_SEQUENCE,
    MAX_TIMESTAMP,
    MAX_WORKER_ID,
    TIMESTAMP_SHIFT,
    WORKER_ID_SHIFT,
    ClockRollbackError,
    InvalidEpochError,
    InvalidTimestampError,
    InvalidWorkerIdError,
    SnowflakeGenerator,
)


class FakeClock:
    """Controllable clock; sleep advances time by whole milliseconds."""

    def __init__(self, now_ms: int) -> None:
        self.now_ms = now_ms

    def time_ms(self) -> int:
        return self.now_ms

    def sleep(self, seconds: float) -> None:
        self.now_ms += max(1, round(seconds * 1000))


def make_generator(worker_id: int = 1, now_ms: int = DEFAULT_EPOCH_MS + 1000):
    clock = FakeClock(now_ms)
    generator = SnowflakeGenerator(
        worker_id,
        epoch_ms=DEFAULT_EPOCH_MS,
        clock=clock.time_ms,
        sleep=clock.sleep,
    )
    return generator, clock


def unpack(id_: int) -> tuple[int, int, int]:
    """Return (relative_timestamp_ms, worker_id, sequence)."""
    return (
        id_ >> TIMESTAMP_SHIFT,
        (id_ >> WORKER_ID_SHIFT) & MAX_WORKER_ID,
        id_ & MAX_SEQUENCE,
    )


def test_generate_returns_positive_63_bit_int() -> None:
    generator = SnowflakeGenerator(worker_id=7)

    id_ = generator.generate()

    assert 0 < id_ < (1 << 63)
    timestamp, worker_id, _ = unpack(id_)
    assert timestamp > 0
    assert worker_id == 7


def test_bit_layout_exact_values() -> None:
    generator, _ = make_generator(worker_id=42, now_ms=DEFAULT_EPOCH_MS + 1000)

    first = generator.generate()
    second = generator.generate()

    assert first == (1000 << TIMESTAMP_SHIFT) | (42 << WORKER_ID_SHIFT) | 0
    assert second == (1000 << TIMESTAMP_SHIFT) | (42 << WORKER_ID_SHIFT) | 1
    assert unpack(first) == (1000, 42, 0)


def test_sequence_exhaustion_waits_for_next_millisecond() -> None:
    generator, clock = make_generator(now_ms=DEFAULT_EPOCH_MS + 1000)

    ids = [generator.generate() for _ in range(MAX_SEQUENCE + 2)]

    assert clock.now_ms == DEFAULT_EPOCH_MS + 1001
    assert [unpack(id_)[2] for id_ in ids[: MAX_SEQUENCE + 1]] == list(range(4096))
    assert unpack(ids[-1]) == (1001, 1, 0)
    assert len(set(ids)) == len(ids)


def test_timestamp_advance_resets_sequence() -> None:
    generator, clock = make_generator()

    first, second = generator.generate(), generator.generate()
    clock.now_ms += 1
    third = generator.generate()

    assert unpack(first) == (1000, 1, 0)
    assert unpack(second) == (1000, 1, 1)
    assert unpack(third) == (1001, 1, 0)
    assert third > second


@pytest.mark.parametrize("bad_worker_id", [-1, MAX_WORKER_ID + 1, 1.5, "1", True])
def test_worker_id_validation(bad_worker_id: object) -> None:
    with pytest.raises(InvalidWorkerIdError):
        SnowflakeGenerator(bad_worker_id)  # type: ignore[arg-type]


@pytest.mark.parametrize("worker_id", [0, MAX_WORKER_ID])
def test_worker_id_boundaries(worker_id: int) -> None:
    generator, _ = make_generator(worker_id=worker_id)
    assert unpack(generator.generate())[1] == worker_id


@pytest.mark.parametrize("epoch_ms", [-1, True, 1.5])
def test_epoch_validation(epoch_ms: object) -> None:
    with pytest.raises(InvalidEpochError):
        SnowflakeGenerator(1, epoch_ms=epoch_ms)  # type: ignore[arg-type]


def test_future_epoch_rejected() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    with pytest.raises(InvalidEpochError):
        SnowflakeGenerator(1, epoch_ms=clock.now_ms + 1, clock=clock.time_ms)


def test_clock_before_epoch_raises() -> None:
    generator, clock = make_generator()
    clock.now_ms = DEFAULT_EPOCH_MS - 1

    with pytest.raises(InvalidTimestampError):
        generator.generate()


def test_clock_rollback_raises_and_does_not_emit_older_timestamp() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    generator = SnowflakeGenerator(
        1,
        epoch_ms=DEFAULT_EPOCH_MS,
        clock=clock.time_ms,
        sleep=clock.sleep,
        max_rollback_ms=0,
    )

    before = generator.generate()
    clock.now_ms -= 1
    with pytest.raises(ClockRollbackError):
        generator.generate()
    clock.now_ms += 2
    after = generator.generate()

    assert unpack(after) == (1001, 1, 0)
    assert after > before


def test_timestamp_exceeding_41_bits_raises() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + MAX_TIMESTAMP + 1)
    generator = SnowflakeGenerator(
        1, epoch_ms=DEFAULT_EPOCH_MS, clock=clock.time_ms, sleep=clock.sleep
    )

    with pytest.raises(InvalidTimestampError):
        generator.generate()


def test_concurrent_threads_sharing_generator_produce_unique_ids() -> None:
    class ThreadSafeClock:
        def __init__(self, now_ms: int) -> None:
            self.now_ms = now_ms
            self._lock = threading.Lock()

        def time_ms(self) -> int:
            with self._lock:
                return self.now_ms

        def sleep(self, seconds: float) -> None:
            with self._lock:
                self.now_ms += max(1, round(seconds * 1000))

    clock = ThreadSafeClock(DEFAULT_EPOCH_MS + 1000)
    generator = SnowflakeGenerator(worker_id=3, clock=clock.time_ms, sleep=clock.sleep)

    def worker(_: int) -> list[int]:
        return [generator.generate() for _ in range(2000)]

    with ThreadPoolExecutor(max_workers=16) as pool:
        batches = list(pool.map(worker, range(16)))

    ids = [id_ for batch in batches for id_ in batch]
    assert len(ids) == 32_000
    assert len(set(ids)) == 32_000
    assert all(unpack(id_)[1] == 3 for id_ in ids)
