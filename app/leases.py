"""PostgreSQL-backed worker ID leases and fencing tokens (adapter, not core)."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import WorkerFencing, WorkerLease


class LeaseError(Exception):
    """Base exception for worker lease failures."""


class LeaseUnavailableError(LeaseError):
    """Raised when no worker ID can be leased right now."""


class StaleOwnerError(LeaseError):
    """Raised when a caller's owner token or fencing token is stale."""


@dataclass(frozen=True, slots=True)
class Lease:
    worker_id: int
    owner_token: str
    expires_at: datetime
    fencing_token: int


class WorkerLeaseStore:
    """Allocate, renew, and release exclusive worker ID leases in PostgreSQL.

    Uniqueness is enforced by the worker_leases primary key plus row locking;
    fencing_token increases monotonically on each new ownership so downstream
    storage can reject inserts from stale owners.
    """

    def __init__(self, lease_duration_s: int = 30, clock=None) -> None:
        self.lease_duration_s = lease_duration_s
        self._now = clock or (lambda: datetime.now(UTC))

    def acquire(self, session: Session, worker_id: int) -> Lease:
        """Acquire a free or expired lease for worker_id."""
        now = self._now()
        expires_at = now + timedelta(seconds=self.lease_duration_s)
        owner_token = secrets.token_hex(16)

        lease = session.scalar(
            select(WorkerLease)
            .where(WorkerLease.worker_id == worker_id)
            .with_for_update()
        )
        if lease is None:
            lease = WorkerLease(
                worker_id=worker_id,
                owner_token=owner_token,
                expires_at=expires_at,
                fencing_token=1,
            )
            session.add(lease)
        elif lease.expires_at <= now:
            lease.owner_token = owner_token
            lease.expires_at = expires_at
            lease.fencing_token += 1
        else:
            raise LeaseUnavailableError(f"worker_id {worker_id} is currently leased")

        session.commit()
        return Lease(
            worker_id=lease.worker_id,
            owner_token=lease.owner_token,
            expires_at=lease.expires_at,
            fencing_token=lease.fencing_token,
        )

    def renew(self, session: Session, worker_id: int, owner_token: str) -> Lease:
        """Extend an active lease only if owner_token still owns it."""
        lease = self._check_owner(session, worker_id, owner_token)
        now = self._now()
        if lease.expires_at <= now:
            raise LeaseUnavailableError(
                f"lease for worker_id {worker_id} already expired"
            )
        lease.expires_at = now + timedelta(seconds=self.lease_duration_s)
        session.commit()
        return Lease(
            worker_id=lease.worker_id,
            owner_token=lease.owner_token,
            expires_at=lease.expires_at,
            fencing_token=lease.fencing_token,
        )

    def release(self, session: Session, worker_id: int, owner_token: str) -> None:
        """Delete a lease only if owner_token still owns it."""
        lease = self._check_owner(session, worker_id, owner_token)
        session.delete(lease)
        session.commit()

    def assert_fencing_allowed(
        self, session: Session, worker_id: int, owner_token: str, fencing_token: int
    ) -> None:
        """Reject inserts from a stale owner or a lower fencing token.

        Must be called inside the same transaction as the record insert and
        after SELECT ... FOR UPDATE on the worker_fencing row so concurrent
        inserts for the same worker serialize.
        """
        state = session.scalar(
            select(WorkerFencing)
            .where(WorkerFencing.worker_id == worker_id)
            .with_for_update()
        )
        if state is None:
            session.add(
                WorkerFencing(
                    worker_id=worker_id,
                    fencing_token=fencing_token,
                    owner_token=owner_token,
                )
            )
            return
        if fencing_token < state.fencing_token or (
            fencing_token == state.fencing_token and owner_token != state.owner_token
        ):
            raise StaleOwnerError(
                f"stale fencing token {fencing_token} for worker_id {worker_id}"
            )
        state.fencing_token = fencing_token
        state.owner_token = owner_token

    def _check_owner(
        self, session: Session, worker_id: int, owner_token: str
    ) -> WorkerLease:
        lease = session.scalar(
            select(WorkerLease)
            .where(WorkerLease.worker_id == worker_id)
            .with_for_update()
        )
        if lease is None or lease.owner_token != owner_token:
            raise StaleOwnerError(f"owner token does not hold worker_id {worker_id}")
        return lease
