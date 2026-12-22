"""SQLAlchemy engine/session wiring for PostgreSQL (unused by core generation)."""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Declarative base shared by ORM models and Alembic metadata."""


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Return one process-wide engine with pre-ping for stale pooled connections."""
    return create_engine(
        get_settings().database_url.get_secret_value(), pool_pre_ping=True
    )


@lru_cache(maxsize=1)
def get_sessionmaker() -> sessionmaker[Session]:
    """Return the session factory; expire_on_commit=False skips a post-commit reload."""
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """Yield a request-scoped session and close it (rolling back on error)."""
    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.close()
