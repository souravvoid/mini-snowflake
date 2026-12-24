"""Local-file high-water timestamp persistence for restart safety."""

from __future__ import annotations

import os
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Protocol


class InvalidStateError(Exception):
    """Raised when persisted timestamp state is missing required shape or corrupt."""


class TimestampStore(Protocol):
    """Storage contract for the high-water absolute Unix timestamp in ms."""

    def load(self) -> int | None:
        """Return the persisted Unix ms, or None if no state exists yet."""
        ...

    def save(self, timestamp_ms: int) -> None:
        """Persist a new high-water absolute Unix timestamp in ms."""
        ...


class FileTimestampStore:
    """Persist one integer (Unix ms) via fsync + atomic rename in the same directory.

    Local-disk state only: it protects one worker restarting on the same host,
    not multiple hosts or shared-storage failover.
    """

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> int | None:
        if not self.path.exists():
            return None
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
            value = int(raw)
        except (OSError, ValueError) as exc:
            raise InvalidStateError(
                f"cannot read valid timestamp state from {self.path}"
            ) from exc
        if value < 0:
            raise InvalidStateError(
                f"persisted timestamp must be non-negative: {value}"
            )
        return value

    def save(self, timestamp_ms: int) -> None:
        if (
            isinstance(timestamp_ms, bool)
            or not isinstance(timestamp_ms, int)
            or timestamp_ms < 0
        ):
            raise InvalidStateError("timestamp_ms must be a non-negative int")

        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = handle.name
                handle.write(f"{timestamp_ms}\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                with suppress(OSError):
                    os.unlink(tmp_path)
