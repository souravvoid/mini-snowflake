"""PostgreSQL integration tests for generated_records (requires a running database)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.generator import DEFAULT_EPOCH_MS, DecodedID, decode
from app.db import Base, get_engine, get_sessionmaker
from app.main import app, get_generator
from app.models import GeneratedRecord

client = TestClient(app)


@pytest.fixture()
def db_session() -> Iterator[Session]:
    caches = (get_settings, get_generator, get_engine, get_sessionmaker)
    for cache in caches:
        cache.cache_clear()
    app.dependency_overrides.clear()

    engine = get_engine()
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except OperationalError as exc:
        pytest.skip(f"PostgreSQL unavailable at {get_settings().database_url}: {exc}")

    Base.metadata.create_all(engine)
    session = get_sessionmaker()()
    try:
        session.execute(text("TRUNCATE TABLE generated_records"))
        session.commit()
        yield session
    finally:
        session.execute(text("TRUNCATE TABLE generated_records"))
        session.commit()
        session.close()

    app.dependency_overrides.clear()
    for cache in caches:
        cache.cache_clear()


def row_count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(GeneratedRecord)) or 0)


def test_create_record_endpoint_persists_row(db_session: Session) -> None:
    response = client.post("/records/generate")

    assert response.status_code == 201
    body = response.json()
    assert body["id"] > 0
    assert body["worker_id"] == get_settings().worker_id

    row = db_session.get(GeneratedRecord, body["id"])
    assert row is not None
    assert row.worker_id == body["worker_id"]
    assert row.created_at == datetime.fromisoformat(body["created_at"])


def test_primary_key_enforces_uniqueness(db_session: Session) -> None:
    id_ = 4_107_713_390_597_590_656
    row = GeneratedRecord(id=id_, created_at=datetime(2026, 1, 1), worker_id=1)
    db_session.add(row)
    db_session.commit()

    duplicate = insert(GeneratedRecord).values(
        id=id_, created_at=datetime(2026, 1, 2), worker_id=1
    )
    with pytest.raises(IntegrityError):
        db_session.execute(duplicate)
        db_session.commit()
    db_session.rollback()

    assert row_count(db_session) == 1


def test_duplicate_id_endpoint_returns_409(db_session: Session) -> None:
    class FixedGenerator:
        def generate(self) -> int:
            return fixed_id

        def decode(self, value: int) -> DecodedID:
            return decode(value, epoch_ms=DEFAULT_EPOCH_MS)

    first = client.post("/records/generate")
    assert first.status_code == 201
    fixed_id = first.json()["id"]

    app.dependency_overrides[get_generator] = lambda: FixedGenerator()
    second = client.post("/records/generate")

    assert second.status_code == 409
    assert second.json() == {"detail": "record already exists"}
    assert row_count(db_session) == 1


def test_bigint_stores_full_snowflake_range(db_session: Session) -> None:
    id_ = (1 << 62) + 12345
    db_session.add(
        GeneratedRecord(id=id_, created_at=datetime(2026, 1, 1), worker_id=1023)
    )
    db_session.commit()

    row = db_session.get(GeneratedRecord, id_)
    assert row is not None
    assert row.id == id_
