"""Tests for sample transcript fixtures."""

from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "transcripts"


@pytest.mark.parametrize(
    ("filename", "target_words"),
    [
        ("short.txt", 200),
        ("medium.txt", 1000),
        ("long.txt", 5000),
    ],
)
def test_transcript_fixture_exists_and_within_word_count_tolerance(
    filename: str, target_words: int
) -> None:
    path = FIXTURES_DIR / filename
    assert path.is_file(), f"Missing transcript fixture: {path}"

    text = path.read_text(encoding="utf-8")
    word_count = len(text.split())
    lower_bound = target_words * 0.85
    upper_bound = target_words * 1.15

    assert lower_bound <= word_count <= upper_bound, (
        f"{filename} has {word_count} words; expected between "
        f"{lower_bound:.0f} and {upper_bound:.0f}."
    )
    assert "\n\n" in text
    assert "..." in text
    assert "U.S." in text
    assert "Dr." in text
