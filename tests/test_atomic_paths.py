"""Unit tests for Windows/Linux-safe filenames and atomic byte streaming."""

from __future__ import annotations

from pathlib import Path

import pytest

from tx2assets.fetch.atomic import (
    FileTooLargeError,
    build_safe_filename,
    write_bytes_atomically,
    write_text_atomically,
)


def test_build_safe_filename_handles_reserved_names_and_special_chars() -> None:
    reserved = build_safe_filename(1, "CON", "https://example.org/con.jpg", "jpg")
    assert not reserved.lower().startswith("01_con_")
    assert reserved.endswith(".jpg")

    weird = build_safe_filename(2, "A/B:C*D? <Trieste>!!!", "https://example.org/1", ".PNG")
    assert "/" not in weird
    assert ":" not in weird
    assert "*" not in weird
    assert weird.endswith(".png")
    assert len(weird) < 60


def test_write_bytes_atomically_leaves_no_tmp_on_interruption(tmp_path: Path) -> None:
    spaced_dir = tmp_path / "my project (2026)" / "t_01"
    target = spaced_dir / "01_image_abcd1234.jpg"

    def broken_stream():
        yield b"\xff\xd8\xff\xe0"
        raise RuntimeError("Simulated mid-download crash")

    with pytest.raises(RuntimeError, match="Simulated mid-download crash"):
        write_bytes_atomically(target, broken_stream())

    assert not target.exists()
    assert list(spaced_dir.glob("*.tmp")) == []


def test_write_bytes_atomically_enforces_max_bytes_and_computes_sha256(tmp_path: Path) -> None:
    target = tmp_path / "01_big.bin"

    with pytest.raises(FileTooLargeError):
        write_bytes_atomically(target, [b"123456", b"7890"], max_bytes=8)

    assert not target.exists()
    assert list(tmp_path.glob("*.tmp")) == []

    size, sha = write_text_atomically(tmp_path / "note.md", "hello world")
    assert size == 11
    assert len(sha) == 64
