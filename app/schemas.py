"""Pydantic models for the FastAPI responses."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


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
    fencing_token: int


class LeaseResponse(BaseModel):
    worker_id: int
    owner_token: str
    expires_at: datetime
    fencing_token: int


class LeaseAcquireRequest(BaseModel):
    worker_id: int = Field(ge=0, le=1023)


class LeaseTokenRequest(BaseModel):
    owner_token: str = Field(min_length=1)


class ErrorResponse(BaseModel):
    detail: str
