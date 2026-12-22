"""Tests for configurable clock rollback handling."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from app.core.generator import DEFAULT_EPOCH_MS, ClockRollbackError, SnowflakeGenerator


class FakeClock:
    def __init__(self, now_ms: int) -> None:
        self.now_ms = now_ms
        self.on_sleep: Callable[[], None] | None = None

    def time_ms(self) -> int:
        return self.now_ms

    def sleep(self, seconds: float) -> None:
        if self.on_sleep is not None:
            self.on_sleep()
        else:
            self.now_ms += max(1, round(seconds * 1000))


def make_generator(clock: FakeClock, max_rollback_ms: int = 5) -> SnowflakeGenerator:
    return SnowflakeGenerator(
        1,
        epoch_ms=DEFAULT_EPOCH_MS,
        clock=clock.time_ms,
        sleep=clock.sleep,
        max_rollback_ms=max_rollback_ms,
    )


@pytest.mark.parametrize("rollback_ms", [1, 5])
def test_small_rollback_waits_for_catch_up(rollback_ms: int) -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    generator = make_generator(clock)

    first = generator.generate()
    clock.now_ms -= rollback_ms
    second = generator.generate()

    assert clock.now_ms == DEFAULT_EPOCH_MS + 1000
    decoded = generator.decode(second)
    assert decoded.timestamp_ms == 1000
    assert decoded.sequence == generator.decode(first).sequence + 1
    assert second > first


def test_three_ms_rollback_waits_for_catch_up() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    generator = make_generator(clock)

    first = generator.generate()
    clock.now_ms -= 3
    second = generator.generate()

    assert clock.now_ms == DEFAULT_EPOCH_MS + 1000
    assert generator.decode(second).timestamp_ms == 1000
    assert generator.decode(second).sequence == generator.decode(first).sequence + 1


@pytest.mark.parametrize("rollback_ms", [6, 50])
def test_large_rollback_raises_and_recovers(rollback_ms: int) -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    generator = make_generator(clock)

    first = generator.generate()
    clock.now_ms -= rollback_ms
    with pytest.raises(ClockRollbackError):
        generator.generate()

    clock.now_ms = DEFAULT_EPOCH_MS + 1001
    recovered = generator.generate()
    assert generator.decode(recovered).timestamp_ms == 1001
    assert generator.decode(recovered).sequence == 0
    assert recovered > first


def test_one_hundred_ms_rollback_raises() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    generator = make_generator(clock)

    generator.generate()
    clock.now_ms -= 100

    with pytest.raises(ClockRollbackError, match="100 ms"):
        generator.generate()
    assert clock.now_ms == DEFAULT_EPOCH_MS + 900


def test_zero_tolerance_rejects_one_ms_rollback() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    generator = make_generator(clock, max_rollback_ms=0)

    generator.generate()
    clock.now_ms -= 1
    with pytest.raises(ClockRollbackError):
        generator.generate()


@pytest.mark.parametrize("bad_tolerance", [-1, True, 1.5])
def test_max_rollback_ms_validation(bad_tolerance: object) -> None:
    with pytest.raises(ValueError):
        SnowflakeGenerator(1, max_rollback_ms=bad_tolerance)  # type: ignore[arg-type]


def test_rollback_deepens_beyond_tolerance_while_waiting() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    generator = make_generator(clock)
    generator.generate()
    clock.now_ms -= 3  # within the 5 ms tolerance at entry
    clock.on_sleep = lambda: setattr(clock, "now_ms", DEFAULT_EPOCH_MS + 990)

    with pytest.raises(ClockRollbackError):
        generator.generate()
