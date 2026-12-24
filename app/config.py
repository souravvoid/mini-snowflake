"""Environment-based application configuration."""

from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.generator import (
    DEFAULT_EPOCH_MS,
    DEFAULT_MAX_ROLLBACK_MS,
    MAX_WORKER_ID,
)


class Settings(BaseSettings):
    """Settings loaded from MINI_SNOWFLAKE_* environment variables and .env."""

    model_config = SettingsConfigDict(
        env_prefix="MINI_SNOWFLAKE_", env_file=".env", extra="ignore"
    )

    worker_id: int = Field(default=0, ge=0, le=MAX_WORKER_ID)
    epoch_ms: int = Field(default=DEFAULT_EPOCH_MS, ge=0)
    max_rollback_ms: int = Field(default=DEFAULT_MAX_ROLLBACK_MS, ge=0)
    state_path: Path | None = None
    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://mini:mini@localhost:5432/mini_snowflake"
    )

    @field_validator("epoch_ms")
    @classmethod
    def epoch_must_not_be_in_future(cls, value: int) -> int:
        if value > time.time_ns() // 1_000_000:
            raise ValueError("epoch_ms cannot be in the future")
        return value

    @field_validator("state_path", mode="before")
    @classmethod
    def empty_state_path_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return one process-wide validated settings object."""
    return Settings()
