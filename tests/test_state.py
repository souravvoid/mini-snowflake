"""Tests for local-file high-water timestamp persistence."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.state import FileTimestampStore, InvalidStateError


def test_save_and_load_round_trip(tmp_path: Path) -> None:
    store = FileTimestampStore(tmp_path / "high_water.txt")

    assert store.load() is None
    store.save(1_700_000_001_000)
    assert store.load() == 1_700_000_001_000
    content = (tmp_path / "high_water.txt").read_text(encoding="utf-8").strip()
    assert content == "1700000001000"


def test_save_replaces_atomically_without_temp_leftovers(tmp_path: Path) -> None:
    store = FileTimestampStore(tmp_path / "nested" / "high_water.txt")

    store.save(1000)
    store.save(2000)

    assert sorted(p.name for p in (tmp_path / "nested").iterdir()) == ["high_water.txt"]
    assert store.load() == 2000


@pytest.mark.parametrize("content", ["", "   \n", "not-a-number", "-1", "1.5"])
def test_corrupt_state_fails_closed(tmp_path: Path, content: str) -> None:
    path = tmp_path / "high_water.txt"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(InvalidStateError):
        FileTimestampStore(path).load()


def test_failed_replace_cleans_up_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_replace(src: str, dst: str) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr("app.core.state.os.replace", fail_replace)
    store = FileTimestampStore(tmp_path / "high_water.txt")

    with pytest.raises(OSError, match="simulated replace failure"):
        store.save(1000)

    assert list(tmp_path.iterdir()) == []
    assert store.load() is None


@pytest.mark.parametrize("bad_value", [-1, True, 1.5])
def test_save_rejects_invalid_values(tmp_path: Path, bad_value: object) -> None:
    with pytest.raises(InvalidStateError):
        FileTimestampStore(tmp_path / "high_water.txt").save(bad_value)  # type: ignore[arg-type]
