"""Shared test fixtures and helpers."""

from __future__ import annotations

import pytest

from app.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.main import app, get_generator


def clear_app_caches() -> None:
    """Dispose pooled DB connections and clear all cached DI singletons."""
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    for cache in (get_settings, get_generator, get_engine, get_sessionmaker):
        cache.cache_clear()


@pytest.fixture(autouse=True)
def reset_app_state():
    clear_app_caches()
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()
    clear_app_caches()
