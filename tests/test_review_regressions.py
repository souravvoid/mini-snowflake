"""Regression tests for full-repo review findings (Gate 1)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.generator import DEFAULT_EPOCH_MS, ClockRollbackError, SnowflakeGenerator
from app.main import app


class FakeClock:
    def __init__(self, now_ms: int) -> None:
        self.now_ms = now_ms

    def time_ms(self) -> int:
        return self.now_ms

    def sleep(self, seconds: float) -> None:
        self.now_ms += max(1, round(seconds * 1000))


class FlakyStore:
    """Persists one value; fails once on save()."""

    def __init__(self, fail_once: bool = False) -> None:
        self.value: int | None = None
        self.fail_once = fail_once
        self.saves = 0

    def load(self) -> int | None:
        return self.value

    def save(self, timestamp_ms: int) -> None:
        self.saves += 1
        if self.fail_once and self.saves == 1:
            self.fail_once = False
            raise OSError("simulated transient disk failure")
        self.value = timestamp_ms


def test_high_transient_state_save_failure_cannot_cause_restart_duplicates() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    store = FlakyStore(fail_once=True)
    generator = SnowflakeGenerator(
        1,
        epoch_ms=DEFAULT_EPOCH_MS,
        clock=clock.time_ms,
        sleep=clock.sleep,
        state_store=store,
    )

    with pytest.raises(OSError, match="transient disk failure"):
        generator.generate()
    assert store.value is None

    first_ids = [generator.generate() for _ in range(10)]
    restarted = SnowflakeGenerator(
        1,
        epoch_ms=DEFAULT_EPOCH_MS,
        clock=clock.time_ms,
        sleep=clock.sleep,
        state_store=store,
    )
    second_ids = [restarted.generate() for _ in range(10)]

    assert len(set(first_ids + second_ids)) == 20


def test_medium_restart_respects_max_rollback_tolerance() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    store = FlakyStore()
    first = SnowflakeGenerator(
        1,
        epoch_ms=DEFAULT_EPOCH_MS,
        clock=clock.time_ms,
        sleep=clock.sleep,
        state_store=store,
    )
    first.generate()

    clock.now_ms -= 100
    with pytest.raises(ClockRollbackError):
        SnowflakeGenerator(
            1,
            epoch_ms=DEFAULT_EPOCH_MS,
            clock=clock.time_ms,
            sleep=clock.sleep,
            state_store=store,
        ).generate()


def test_medium_empty_state_path_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINI_SNOWFLAKE_STATE_PATH", "")

    assert TestClient(app).get("/id").status_code == 200


def test_low_validation_error_handler_scoped_to_config() -> None:
    @app.get("/_probe_validation_error")
    def probe() -> dict[str, str]:
        from app.config import Settings

        Settings(worker_id=9999)
        return {"ok": "yes"}

    try:
        safe_client = TestClient(app, raise_server_exceptions=False)
        response = safe_client.get("/_probe_validation_error")
        assert response.status_code == 500
        assert response.json() == {"detail": "internal server error"}
    finally:
        app.router.routes[:] = [
            route
            for route in app.router.routes
            if getattr(route, "path", None) != "/_probe_validation_error"
        ]


def test_low_state_cleanup_suppresses_unlink_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.core.state as state_module

    monkeypatch.setattr(
        state_module.os,
        "unlink",
        lambda _: (_ for _ in ()).throw(OSError("cleanup failed")),
    )
    store = state_module.FileTimestampStore(tmp_path / "state.txt")
    monkeypatch.setattr(
        state_module.os,
        "replace",
        lambda _src, _dst: (_ for _ in ()).throw(OSError("original failure")),
    )

    with pytest.raises(OSError, match="original failure"):
        store.save(1000)
