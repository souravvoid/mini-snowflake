"""Tests for the FastAPI HTTP adapter."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.core.generator import DEFAULT_EPOCH_MS, SnowflakeError, SnowflakeGenerator
from app.db import get_engine
from app.main import app, get_generator, get_settings, integrity_error_handler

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
    assert response.json() == {"detail": "internal server error"}


def test_unexpected_snowflake_error_returns_500() -> None:
    class BrokenGenerator:
        def generate(self) -> int:
            raise SnowflakeError("unexpected core failure")

    app.dependency_overrides[get_generator] = BrokenGenerator

    response = client.get("/id")

    assert response.status_code == 500
    assert response.json() == {"detail": "internal server error"}


def test_settings_use_env_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINI_SNOWFLAKE_WORKER_ID", "17")
    monkeypatch.setenv("MINI_SNOWFLAKE_MAX_ROLLBACK_MS", "2")

    settings = get_settings()

    assert settings.worker_id == 17
    assert settings.max_rollback_ms == 2


def test_invalid_config_returns_json_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MINI_SNOWFLAKE_WORKER_ID", "9999")

    response = client.get("/id")

    assert response.status_code == 500
    assert response.json() == {"detail": "invalid application configuration"}


def test_future_epoch_rejected_by_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    future_ms = time.time_ns() // 1_000_000 + 1000
    monkeypatch.setenv("MINI_SNOWFLAKE_EPOCH_MS", str(future_ms))

    response = client.get("/id")

    assert response.status_code == 500
    assert response.json() == {"detail": "invalid application configuration"}


def test_database_url_hidden_in_settings_repr() -> None:
    assert "mini:mini" not in repr(get_settings())


def test_non_unique_integrity_error_returns_500() -> None:
    exc = IntegrityError("INSERT INTO generated_records", {}, Exception("not-null"))

    response = asyncio.run(integrity_error_handler(None, exc))  # type: ignore[arg-type]

    assert response.status_code == 500
    assert response.body == b'{"detail":"internal server error"}'


def test_openapi_documents_error_responses() -> None:
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]

    assert "400" in paths["/id/{id}/decode"]["get"]["responses"]
    assert "409" in paths["/records/generate"]["post"]["responses"]
    assert "503" in paths["/id"]["get"]["responses"]
    assert "500" in paths["/id"]["get"]["responses"]


def test_lifespan_validates_settings_at_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MINI_SNOWFLAKE_WORKER_ID", "9999")

    with pytest.raises(ValidationError):
        with TestClient(app):
            pass


def test_lifespan_startup_and_shutdown() -> None:
    with TestClient(app) as lifespan_client:
        get_engine()  # populate the cache so lifespan shutdown disposes it
        assert lifespan_client.get("/health").status_code == 200


def test_unexpected_exception_returns_generic_json_500() -> None:
    class ExplodingGenerator:
        def generate(self) -> int:
            raise RuntimeError("sensitive internal detail")

    app.dependency_overrides[get_generator] = ExplodingGenerator
    safe_client = TestClient(app, raise_server_exceptions=False)

    response = safe_client.get("/id")

    assert response.status_code == 500
    assert response.json() == {"detail": "internal server error"}
