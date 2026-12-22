"""Tests for restart-safe high-water timestamp state."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.generator import DEFAULT_EPOCH_MS, SnowflakeGenerator
from app.core.state import FileTimestampStore, InvalidStateError, TimestampStore


class FakeClock:
    def __init__(self, now_ms: int) -> None:
        self.now_ms = now_ms

    def time_ms(self) -> int:
        return self.now_ms

    def sleep(self, seconds: float) -> None:
        self.now_ms += max(1, round(seconds * 1000))


class MemoryStore:
    def __init__(self) -> None:
        self.value: int | None = None
        self.save_calls = 0

    def load(self) -> int | None:
        return self.value

    def save(self, timestamp_ms: int) -> None:
        self.value = timestamp_ms
        self.save_calls += 1


def make_generator(
    clock: FakeClock,
    store: TimestampStore,
    epoch_ms: int = DEFAULT_EPOCH_MS,
) -> SnowflakeGenerator:
    return SnowflakeGenerator(
        1,
        epoch_ms=epoch_ms,
        clock=clock.time_ms,
        sleep=clock.sleep,
        state_store=store,
    )


def test_restart_waits_until_clock_strictly_beyond_persisted_timestamp(
    tmp_path: Path,
) -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    store = FileTimestampStore(tmp_path / "high_water.txt")
    first_generator = make_generator(clock, store)

    before = first_generator.generate()
    assert store.load() == DEFAULT_EPOCH_MS + 1000

    restarted = make_generator(clock, store)
    after = restarted.generate()

    assert clock.now_ms == DEFAULT_EPOCH_MS + 1001
    assert restarted.decode(after).timestamp_ms == 1001
    assert restarted.decode(after).sequence == 0
    assert store.load() == DEFAULT_EPOCH_MS + 1001
    assert after > before
    assert len({before, after}) == 2


def test_restart_respects_absolute_high_water_across_epochs(tmp_path: Path) -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    store = FileTimestampStore(tmp_path / "high_water.txt")
    first_generator = make_generator(clock, store)
    before = first_generator.generate()

    earlier_epoch = DEFAULT_EPOCH_MS - 5000
    restarted = make_generator(clock, store, epoch_ms=earlier_epoch)
    after = restarted.generate()

    # Persisted absolute ms was epoch+1000; the new generator must exceed it.
    before_time = first_generator.decode(before).created_at
    after_time = restarted.decode(after).created_at
    assert after_time > before_time
    assert after > before


def test_state_is_saved_only_when_timestamp_advances() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    store = MemoryStore()
    generator = make_generator(clock, store)

    ids = [generator.generate() for _ in range(100)]
    assert store.save_calls == 1
    assert store.value == DEFAULT_EPOCH_MS + 1000

    clock.now_ms += 1
    generator.generate()
    assert store.save_calls == 2
    assert len(set(ids)) == 100


def test_corrupt_state_prevents_generation(tmp_path: Path) -> None:
    path = tmp_path / "high_water.txt"
    path.write_text("corrupt", encoding="utf-8")

    with pytest.raises(InvalidStateError):
        make_generator(FakeClock(DEFAULT_EPOCH_MS + 1000), FileTimestampStore(path))
