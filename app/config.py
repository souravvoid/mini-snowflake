"""Environment-based application configuration."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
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
