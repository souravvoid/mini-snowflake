"""Tests for Snowflake ID decoding."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.core.generator import (
    DEFAULT_EPOCH_MS,
    MAX_ID,
    MAX_SEQUENCE,
    MAX_TIMESTAMP,
    MAX_WORKER_ID,
    TIMESTAMP_SHIFT,
    WORKER_ID_SHIFT,
    DecodedID,
    InvalidIdError,
    SnowflakeGenerator,
    decode,
)


class FakeClock:
    def __init__(self, now_ms: int) -> None:
        self.now_ms = now_ms

    def time_ms(self) -> int:
        return self.now_ms

    def sleep(self, seconds: float) -> None:
        self.now_ms += max(1, round(seconds * 1000))


def test_decode_round_trip_exact_fields() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    generator = SnowflakeGenerator(
        42, epoch_ms=DEFAULT_EPOCH_MS, clock=clock.time_ms, sleep=clock.sleep
    )

    first = generator.generate()
    second = generator.generate()

    assert generator.decode(first) == DecodedID(
        timestamp_ms=1000,
        created_at=datetime(2023, 11, 14, 22, 13, 21, tzinfo=UTC),
        worker_id=42,
        sequence=0,
    )
    assert generator.decode(second).sequence == 1


def test_decode_millisecond_precision_without_float_drift() -> None:
    id_ = (123 << TIMESTAMP_SHIFT) | (7 << WORKER_ID_SHIFT) | 5

    decoded = decode(id_)

    assert decoded.timestamp_ms == 123
    assert decoded.created_at.microsecond == 123_000
    assert decoded.created_at.tzinfo == UTC


def test_decode_custom_epoch() -> None:
    custom_epoch_ms = 1_600_000_000_000  # 2020-09-13T12:26:40Z
    clock = FakeClock(custom_epoch_ms + 2500)
    generator = SnowflakeGenerator(
        9, epoch_ms=custom_epoch_ms, clock=clock.time_ms, sleep=clock.sleep
    )

    decoded = generator.decode(generator.generate())

    assert decoded.timestamp_ms == 2500
    assert decoded.created_at == datetime(2020, 9, 13, 12, 26, 42, 500_000, tzinfo=UTC)
    # A wrong epoch yields the same bit fields but a different wall-clock time.
    other = decode(generator.generate(), epoch_ms=DEFAULT_EPOCH_MS)
    assert other.created_at != decoded.created_at


def test_decode_max_bit_boundaries() -> None:
    id_ = (
        (MAX_TIMESTAMP << TIMESTAMP_SHIFT)
        | (MAX_WORKER_ID << WORKER_ID_SHIFT)
        | MAX_SEQUENCE
    )

    decoded = decode(id_, epoch_ms=0)

    assert decoded.timestamp_ms == MAX_TIMESTAMP
    assert decoded.worker_id == MAX_WORKER_ID
    assert decoded.sequence == MAX_SEQUENCE


def test_decode_zero_id() -> None:
    decoded = decode(0, epoch_ms=DEFAULT_EPOCH_MS)

    assert decoded == DecodedID(
        timestamp_ms=0,
        created_at=datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC),
        worker_id=0,
        sequence=0,
    )


@pytest.mark.parametrize("bad_id", [-1, MAX_ID + 1, 1 << 64, True, 1.5, "123"])
def test_decode_rejects_invalid_ids(bad_id: object) -> None:
    with pytest.raises(InvalidIdError):
        decode(bad_id)  # type: ignore[arg-type]
