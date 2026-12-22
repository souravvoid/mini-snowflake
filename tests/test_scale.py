"""Large-scale deterministic test scenarios."""

from __future__ import annotations

import threading

from app.core.generator import DEFAULT_EPOCH_MS, SnowflakeGenerator


class ThreadSafeFakeClock:
    """Deterministic clock shared across threads; sleep advances time by 1 ms."""

    def __init__(self, now_ms: int) -> None:
        self._now_ms = now_ms
        self._lock = threading.Lock()

    @property
    def now_ms(self) -> int:
        with self._lock:
            return self._now_ms

    @now_ms.setter
    def now_ms(self, value: int) -> None:
        with self._lock:
            self._now_ms = value

    def time_ms(self) -> int:
        return self.now_ms

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self._now_ms += max(1, round(seconds * 1000))


def test_one_million_generated_ids_have_no_duplicates() -> None:
    clock = ThreadSafeFakeClock(DEFAULT_EPOCH_MS + 1000)
    generator = SnowflakeGenerator(1, clock=clock.time_ms, sleep=clock.sleep)

    ids = {generator.generate() for _ in range(1_000_000)}

    assert len(ids) == 1_000_000
    assert min(ids) > 0
    assert max(ids) < (1 << 63)
    # Only fake-clock sleeps advance time: 4096 IDs per millisecond, no real waiting.
    expected_ticks = (1_000_000 - 1) // 4096
    assert clock.now_ms == DEFAULT_EPOCH_MS + 1000 + expected_ticks


def test_ten_independent_workers_have_no_duplicate_ids() -> None:
    clock = ThreadSafeFakeClock(DEFAULT_EPOCH_MS + 1000)
    generators = [
        SnowflakeGenerator(worker_id, clock=clock.time_ms, sleep=clock.sleep)
        for worker_id in range(10)
    ]

    batches = {
        worker_id: [generator.generate() for _ in range(10_000)]
        for worker_id, generator in enumerate(generators)
    }
    all_ids = [id_ for batch in batches.values() for id_ in batch]

    assert len(all_ids) == 100_000
    assert len(set(all_ids)) == 100_000
    for worker_id, batch in batches.items():
        assert all(
            generators[worker_id].decode(id_).worker_id == worker_id for id_ in batch
        )
