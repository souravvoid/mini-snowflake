"""Tests for the FastAPI HTTP adapter."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.generator import DEFAULT_EPOCH_MS, SnowflakeError, SnowflakeGenerator
from app.main import app, get_generator, get_settings

client = TestClient(app)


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

    def load(self) -> int | None:
        return self.value

    def save(self, timestamp_ms: int) -> None:
        self.value = timestamp_ms


def make_generator(
    worker_id: int = 1,
    clock: FakeClock | None = None,
    max_rollback_ms: int = 5,
    store: MemoryStore | None = None,
) -> SnowflakeGenerator:
    fake_clock = clock or FakeClock(DEFAULT_EPOCH_MS + 1000)
    return SnowflakeGenerator(
        worker_id,
        epoch_ms=DEFAULT_EPOCH_MS,
        clock=fake_clock.time_ms,
        sleep=fake_clock.sleep,
        max_rollback_ms=max_rollback_ms,
        state_store=store,
    )


@pytest.fixture(autouse=True)
def reset_app_state():
    get_settings.cache_clear()
    get_generator.cache_clear()
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()
    get_settings.cache_clear()
    get_generator.cache_clear()


def test_health() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_get_id_shares_one_generator_instance() -> None:
    assert get_generator() is get_generator()

    first = client.get("/id")
    second = client.get("/id")
    stats = client.get("/stats")

    assert first.status_code == 200
    assert second.status_code == 200
    id_1, id_2 = first.json()["id"], second.json()["id"]
    assert 0 < id_1 < id_2 < (1 << 63)
    assert stats.json()["generated_count"] == 2


def test_post_ids_default_and_explicit_count() -> None:
    app.dependency_overrides[get_generator] = lambda: make_generator()

    response = client.post("/ids?n=3")
    default_response = client.post("/ids")

    assert response.status_code == 200
    assert response.json()["count"] == 3
    assert len(set(response.json()["ids"])) == 3
    assert default_response.json()["count"] == 1000
    assert len(set(default_response.json()["ids"])) == 1000


@pytest.mark.parametrize("bad_n", [0, -1, 100_001, "abc"])
def test_post_ids_validation(bad_n: object) -> None:
    response = client.post("/ids", params={"n": bad_n})

    assert response.status_code == 422


def test_decode_endpoint() -> None:
    generator = make_generator(worker_id=42)
    app.dependency_overrides[get_generator] = lambda: generator
    id_ = generator.generate()

    response = client.get(f"/id/{id_}/decode")

    assert response.status_code == 200
    assert response.json() == {
        "id": id_,
        "timestamp_ms": 1000,
        "created_at": "2023-11-14T22:13:21Z",
        "worker_id": 42,
        "sequence": 0,
    }


@pytest.mark.parametrize("bad_id", [-1, 1 << 63])
def test_decode_endpoint_invalid_id(bad_id: int) -> None:
    response = client.get(f"/id/{bad_id}/decode")

    assert response.status_code == 400
    assert "detail" in response.json()


def test_decode_endpoint_non_integer_id() -> None:
    assert client.get("/id/not-an-int/decode").status_code == 422


def test_stats_endpoint() -> None:
    store = MemoryStore()
    generator = make_generator(worker_id=7, store=store)
    app.dependency_overrides[get_generator] = lambda: generator

    initial = client.get("/stats").json()
    generator.generate()
    generator.generate()
    after = client.get("/stats").json()

    assert initial["last_timestamp_ms"] is None
    assert initial["generated_count"] == 0
    assert after == {
        "worker_id": 7,
        "epoch_ms": DEFAULT_EPOCH_MS,
        "max_rollback_ms": 5,
        "last_timestamp_ms": 1000,
        "sequence": 1,
        "generated_count": 2,
        "stateful": True,
    }


def test_clock_rollback_returns_503() -> None:
    clock = FakeClock(DEFAULT_EPOCH_MS + 1000)
    generator = make_generator(clock=clock, max_rollback_ms=0)
    generator.generate()
    clock.now_ms -= 1
    app.dependency_overrides[get_generator] = lambda: generator

    response = client.get("/id")

    assert response.status_code == 503
    assert "clock moved backwards" in response.json()["detail"]


def test_corrupt_state_returns_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_file = tmp_path / "state.txt"
    state_file.write_text("corrupt", encoding="utf-8")
    monkeypatch.setenv("MINI_SNOWFLAKE_STATE_PATH", str(state_file))

    response = client.get("/id")

    assert response.status_code == 500
    assert "timestamp state" in response.json()["detail"]


def test_unexpected_snowflake_error_returns_500() -> None:
    class BrokenGenerator:
        def generate(self) -> int:
            raise SnowflakeError("unexpected core failure")

    app.dependency_overrides[get_generator] = BrokenGenerator

    response = client.get("/id")

    assert response.status_code == 500
    assert response.json() == {"detail": "unexpected core failure"}


def test_settings_use_env_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINI_SNOWFLAKE_WORKER_ID", "17")
    monkeypatch.setenv("MINI_SNOWFLAKE_MAX_ROLLBACK_MS", "2")

    settings = get_settings()

    assert settings.worker_id == 17
    assert settings.max_rollback_ms == 2
