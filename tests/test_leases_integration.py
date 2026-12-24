"""PostgreSQL integration tests for worker ID leases and fencing."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import Base, get_engine, get_sessionmaker
from app.leases import (
    LeaseUnavailableError,
    StaleOwnerError,
    WorkerLeaseStore,
)
from app.main import app
from app.models import GeneratedRecord, WorkerFencing, WorkerLease
from tests.conftest import clear_app_caches

client = TestClient(app)


@pytest.fixture()
def lease_session() -> Iterator[Session]:
    clear_app_caches()
    app.dependency_overrides.clear()
    engine = get_engine()
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"PostgreSQL unavailable at {get_settings().database_url}: {exc}")

    Base.metadata.create_all(engine)
    session = get_sessionmaker()()
    try:
        for table in (GeneratedRecord, WorkerFencing, WorkerLease):
            session.execute(text(f'TRUNCATE TABLE "{table.__tablename__}"'))
        session.commit()
        yield session
    finally:
        for table in (GeneratedRecord, WorkerFencing, WorkerLease):
            session.execute(text(f'TRUNCATE TABLE "{table.__tablename__}"'))
        session.commit()
        session.close()
    app.dependency_overrides.clear()
    clear_app_caches()


def test_acquire_renew_release_and_expiry(lease_session: Session) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    clock_state = {"now": now}
    store = WorkerLeaseStore(lease_duration_s=30, clock=lambda: clock_state["now"])

    first = store.acquire(lease_session, 5)
    assert first.worker_id == 5
    assert first.fencing_token == 1

    with pytest.raises(LeaseUnavailableError):
        store.acquire(lease_session, 5)

    clock_state["now"] = now + timedelta(seconds=5)
    renewed = store.renew(lease_session, 5, first.owner_token)
    assert renewed.fencing_token == 1
    assert renewed.expires_at > first.expires_at

    with pytest.raises(StaleOwnerError):
        store.renew(lease_session, 5, "wrong-token")

    clock_state["now"] = renewed.expires_at
    expired_reacquire = store.acquire(lease_session, 5)
    assert expired_reacquire.fencing_token == 2
    assert expired_reacquire.owner_token != first.owner_token

    with pytest.raises(StaleOwnerError):
        store.release(lease_session, 5, first.owner_token)
    store.release(lease_session, 5, expired_reacquire.owner_token)
    assert lease_session.scalar(select(WorkerLease)) is None


def test_fencing_rejects_stale_owner_insert(lease_session: Session) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    clock_state = {"now": now}
    store = WorkerLeaseStore(lease_duration_s=10, clock=lambda: clock_state["now"])

    old_lease = store.acquire(lease_session, 7)
    store.assert_fencing_allowed(
        lease_session, 7, old_lease.owner_token, old_lease.fencing_token
    )
    lease_session.commit()

    clock_state["now"] = old_lease.expires_at
    new_lease = store.acquire(lease_session, 7)
    assert new_lease.fencing_token == 2
    store.assert_fencing_allowed(
        lease_session, 7, new_lease.owner_token, new_lease.fencing_token
    )
    lease_session.commit()

    with pytest.raises(StaleOwnerError, match="stale fencing token"):
        store.assert_fencing_allowed(
            lease_session, 7, old_lease.owner_token, old_lease.fencing_token
        )
    lease_session.rollback()

    # Another stale variant: same fencing token, different owner_token.
    with pytest.raises(StaleOwnerError):
        store.assert_fencing_allowed(
            lease_session, 7, "wrong-owner", new_lease.fencing_token
        )
    lease_session.rollback()


def test_two_workers_cannot_hold_same_lease_concurrently(
    lease_session: Session,
) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    store = WorkerLeaseStore(lease_duration_s=60, clock=lambda: now)

    first = store.acquire(lease_session, 9)
    with pytest.raises(LeaseUnavailableError):
        store.acquire(lease_session, 9)

    # A different worker ID can be leased simultaneously.
    other = store.acquire(lease_session, 10)
    assert other.worker_id == 10
    assert first.worker_id == 9


def test_lease_endpoints_and_stale_owner_record(lease_session: Session) -> None:
    acquire = client.post("/leases/acquire", json={"worker_id": 3})
    assert acquire.status_code == 201
    lease = acquire.json()
    assert lease["fencing_token"] == 1

    conflict = client.post("/leases/acquire", json={"worker_id": 3})
    assert conflict.status_code == 409

    renew = client.post(
        "/leases/renew",
        json={"worker_id": 3},
        params={"owner_token": lease["owner_token"]},
    )
    assert renew.status_code == 200

    # New generation records the active lease's fencing token for worker 0.
    worker_zero = client.post("/leases/acquire", json={"worker_id": 0})
    assert worker_zero.status_code == 201
    record = client.post("/records/generate")
    assert record.status_code == 201
    assert record.json()["fencing_token"] == 1

    release = client.post(
        "/leases/release",
        json={"worker_id": 3},
        params={"owner_token": lease["owner_token"]},
    )
    assert release.status_code == 204

    bad_renew = client.post(
        "/leases/renew",
        json={"worker_id": 3},
        params={"owner_token": lease["owner_token"]},
    )
    assert bad_renew.status_code == 409
