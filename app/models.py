"""Demonstration persistence models for generated IDs and worker leases."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, SmallInteger, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class GeneratedRecord(Base):
    """A generated Snowflake ID stored in PostgreSQL."""

    __tablename__ = "generated_records"

    # autoincrement=False: the ID comes from Snowflake, never from PostgreSQL.
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False), nullable=False
    )
    worker_id: Mapped[int] = mapped_column(Integer, nullable=False)
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)


class WorkerLease(Base):
    """Exclusive ownership of one 10-bit worker ID, with a fencing token."""

    __tablename__ = "worker_leases"

    worker_id: Mapped[int] = mapped_column(
        SmallInteger, primary_key=True, autoincrement=False
    )
    owner_token: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False)


class WorkerFencing(Base):
    """Committed high-water fencing token and owner for one worker ID."""

    __tablename__ = "worker_fencing"

    worker_id: Mapped[int] = mapped_column(
        SmallInteger, primary_key=True, autoincrement=False
    )
    fencing_token: Mapped[int] = mapped_column(BigInteger, nullable=False)
    owner_token: Mapped[str] = mapped_column(Text, nullable=False)
