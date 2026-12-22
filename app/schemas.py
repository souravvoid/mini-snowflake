"""Pydantic models for the FastAPI responses."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str


class IdResponse(BaseModel):
    id: int


class IdsResponse(BaseModel):
    count: int
    ids: list[int]


class DecodedIdResponse(BaseModel):
    id: int
    timestamp_ms: int
    created_at: datetime
    worker_id: int
    sequence: int


class StatsResponse(BaseModel):
    worker_id: int
    epoch_ms: int
    max_rollback_ms: int
    last_timestamp_ms: int | None
    sequence: int
    generated_count: int
    stateful: bool


class RecordResponse(BaseModel):
    id: int
    created_at: datetime
    worker_id: int


class ErrorResponse(BaseModel):
    detail: str
