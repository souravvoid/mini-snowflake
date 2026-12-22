"""FastAPI HTTP adapter for the Snowflake generator."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from psycopg.errors import UniqueViolation
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.generator import (
    ClockRollbackError,
    InvalidIdError,
    InvalidTimestampError,
    SnowflakeError,
    SnowflakeGenerator,
)
from app.core.state import FileTimestampStore, InvalidStateError
from app.db import get_engine, get_session
from app.models import GeneratedRecord
from app.schemas import (
    DecodedIdResponse,
    ErrorResponse,
    HealthResponse,
    IdResponse,
    IdsResponse,
    RecordResponse,
    StatsResponse,
)

logger = logging.getLogger(__name__)

INTERNAL_ERROR = {"detail": "internal server error"}
BAD_CONFIG_ERROR = {"detail": "invalid application configuration"}

ERROR_400 = {400: {"model": ErrorResponse, "description": "Invalid Snowflake ID"}}
ERROR_409 = {409: {"model": ErrorResponse, "description": "Duplicate record"}}
ERROR_500 = {500: {"model": ErrorResponse, "description": "Internal server error"}}
ERROR_503 = {503: {"model": ErrorResponse, "description": "Clock unavailable"}}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Validate settings at startup and release pooled DB connections on shutdown."""
    get_settings()
    try:
        yield
    finally:
        if get_engine.cache_info().currsize:
            get_engine().dispose()


app = FastAPI(
    title="Mini-Snowflake",
    version="0.1.0",
    description="Time-sortable 64-bit Snowflake-style ID generator.",
    lifespan=lifespan,
)


@lru_cache(maxsize=1)
def get_generator() -> SnowflakeGenerator:
    """Return one process-wide generator instance (never one per request)."""
    settings = get_settings()
    store = FileTimestampStore(settings.state_path) if settings.state_path else None
    return SnowflakeGenerator(
        worker_id=settings.worker_id,
        epoch_ms=settings.epoch_ms,
        max_rollback_ms=settings.max_rollback_ms,
        state_store=store,
    )


@app.exception_handler(ValidationError)
async def config_error_handler(_: Request, exc: ValidationError) -> JSONResponse:
    logger.exception("Invalid application configuration: %s", exc)
    return JSONResponse(status_code=500, content=BAD_CONFIG_ERROR)


@app.exception_handler(Exception)
async def unexpected_error_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled exception: %s", exc)
    return JSONResponse(status_code=500, content=INTERNAL_ERROR)


@app.exception_handler(ClockRollbackError)
@app.exception_handler(InvalidTimestampError)
async def clock_error_handler(
    _: Request, exc: ClockRollbackError | InvalidTimestampError
) -> JSONResponse:
    logger.warning("Clock error: %s", exc)
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(InvalidIdError)
async def invalid_id_handler(_: Request, exc: InvalidIdError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(InvalidStateError)
async def invalid_state_handler(_: Request, exc: InvalidStateError) -> JSONResponse:
    logger.exception("Corrupt persisted timestamp state: %s", exc)
    return JSONResponse(status_code=500, content=INTERNAL_ERROR)


@app.exception_handler(SnowflakeError)
async def snowflake_error_handler(_: Request, exc: SnowflakeError) -> JSONResponse:
    logger.exception("Unexpected Snowflake error: %s", exc)
    return JSONResponse(status_code=500, content=INTERNAL_ERROR)


@app.exception_handler(IntegrityError)
async def integrity_error_handler(_: Request, exc: IntegrityError) -> JSONResponse:
    is_duplicate = isinstance(exc.orig, UniqueViolation) or (
        getattr(exc.orig, "sqlstate", None) == "23505"
    )
    if is_duplicate:
        logger.warning("Duplicate record insert rejected")
        return JSONResponse(
            status_code=409, content={"detail": "record already exists"}
        )
    logger.exception("Database integrity error: %s", exc)
    return JSONResponse(status_code=500, content=INTERNAL_ERROR)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok")


@app.get("/id", response_model=IdResponse, responses={**ERROR_503, **ERROR_500})
def get_id(generator: SnowflakeGenerator = Depends(get_generator)) -> IdResponse:
    return IdResponse(id=generator.generate())


@app.post("/ids", response_model=IdsResponse, responses={**ERROR_503, **ERROR_500})
def get_ids(
    n: int = Query(default=1000, ge=1, le=100_000),
    generator: SnowflakeGenerator = Depends(get_generator),
) -> IdsResponse:
    ids = [generator.generate() for _ in range(n)]
    return IdsResponse(count=len(ids), ids=ids)


@app.get(
    "/id/{id}/decode",
    response_model=DecodedIdResponse,
    responses={**ERROR_400, **ERROR_500},
)
def decode_id(
    id: int,
    generator: SnowflakeGenerator = Depends(get_generator),
) -> DecodedIdResponse:
    decoded = generator.decode(id)
    return DecodedIdResponse(
        id=id,
        timestamp_ms=decoded.timestamp_ms,
        created_at=decoded.created_at,
        worker_id=decoded.worker_id,
        sequence=decoded.sequence,
    )


@app.post(
    "/records/generate",
    response_model=RecordResponse,
    status_code=201,
    responses={**ERROR_409, **ERROR_503, **ERROR_500},
)
def create_record(
    generator: SnowflakeGenerator = Depends(get_generator),
    session: Session = Depends(get_session),
) -> RecordResponse:
    id_ = generator.generate()
    decoded = generator.decode(id_)
    record = GeneratedRecord(
        id=id_,
        created_at=decoded.created_at.replace(tzinfo=None),
        worker_id=decoded.worker_id,
    )
    session.add(record)
    session.commit()
    return RecordResponse(
        id=record.id, created_at=record.created_at, worker_id=record.worker_id
    )


@app.get("/stats", response_model=StatsResponse, responses=ERROR_500)
def stats(generator: SnowflakeGenerator = Depends(get_generator)) -> StatsResponse:
    snapshot = generator.stats()
    return StatsResponse(
        worker_id=snapshot.worker_id,
        epoch_ms=snapshot.epoch_ms,
        max_rollback_ms=snapshot.max_rollback_ms,
        last_timestamp_ms=snapshot.last_timestamp_ms,
        sequence=snapshot.sequence,
        generated_count=snapshot.generated_count,
        stateful=snapshot.stateful,
    )
