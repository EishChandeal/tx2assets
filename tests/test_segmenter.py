"""Tests for tx2assets.segmenter."""

from __future__ import annotations

from pathlib import Path

import pytest

from tx2assets.config import SegmentationMode
from tx2assets.segmenter import ABBREVIATIONS, SegmentDraft, segment_transcript

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "transcripts"


@pytest.mark.parametrize(
    "sample",
    [
        "The U.S. Navy explored the trench.",
        "She spoke in Washington, D.C. about the report.",
        "Dr. Piccard designed the pressure sphere.",
        "Mr. Smith and Mrs. Smith arrived early.",
        "Ms. Hopper led the compiler team.",
        "Lt. Walsh and Col. Glenn briefed the crew.",
        "Gen. Marshall met Sgt. Carter at dawn.",
        "They walked down St. James Street together.",
        "He earned his Ph.D. at Harvard University.",
        "Use simple formats, e.g. JSON or YAML.",
        "Keep the interface small, i.e. under five methods.",
        "Bring cameras, tripods, etc. to the shoot.",
        "Compare Ethernet vs. Token Ring performance.",
        "Martin Luther King Jr. and Sammy Davis Sr. spoke.",
        "Author J. R. R. Tolkien wrote the trilogy.",
    ],
)
def test_sentence_mode_does_not_split_on_abbreviations_or_initials(sample: str) -> None:
    segments = segment_transcript(sample, mode=SegmentationMode.SENTENCE, min_chars=5)
    assert segments == [SegmentDraft(id="t_01", text=sample)]


def test_every_registered_abbreviation_is_covered() -> None:
    for abbr in ABBREVIATIONS:
        sentence = f"This checks {abbr} inside one full sentence."
        segments = segment_transcript(sentence, mode="sentence", min_chars=5)
        assert len(segments) == 1, f"Unexpected split on abbreviation {abbr!r}: {segments}"


def test_decimals_and_ellipses_do_not_split() -> None:
    text = (
        "Pi is roughly 3.14 in geometry. "
        "Wait... let us check 10.916 kilometers too. "
        "The signal faded\u2026 and then returned!"
    )
    segments = segment_transcript(text, mode="sentence", min_chars=5)
    assert [s.text for s in segments] == [
        "Pi is roughly 3.14 in geometry.",
        "Wait... let us check 10.916 kilometers too.",
        "The signal faded\u2026 and then returned!",
    ]


def test_closing_quotes_and_parentheses_stay_attached_to_sentence() -> None:
    text = (
        'He shouted, "Hold the line!" Everyone froze. '
        "(See the appendix.) Then we continued. "
        "Did she say \u2018Ready?\u2019 Yes she did."
    )
    segments = segment_transcript(text, mode="sentence", min_chars=5)
    assert [s.text for s in segments] == [
        'He shouted, "Hold the line!"',
        "Everyone froze.",
        "(See the appendix.)",
        "Then we continued.",
        "Did she say \u2018Ready?\u2019",
        "Yes she did.",
    ]


def test_crlf_and_bare_cr_and_blank_line_runs(tmp_path: Path) -> None:
    crlf_file = tmp_path / "crlf.txt"
    crlf_bytes = (
        b"  First\t\tparagraph   here.  \r\n\r\n  \t \r\n"
        b"Second   paragraph\rwith bare CR\r\nlines. \r\n"
    )
    crlf_file.write_bytes(crlf_bytes)

    raw_text = crlf_file.read_bytes().decode("utf-8")
    segments = segment_transcript(raw_text, mode="paragraph", min_chars=5)
    assert segments == [
        SegmentDraft(id="t_01", text="First paragraph here."),
        SegmentDraft(id="t_02", text="Second paragraph with bare CR lines."),
    ]


@pytest.mark.parametrize("empty_text", ["", "   ", "\n\n\t\r\n  "])
def test_empty_and_whitespace_only_returns_empty_list(empty_text: str) -> None:
    assert segment_transcript(empty_text, mode="paragraph") == []
    assert segment_transcript(empty_text, mode="sentence") == []


def test_tiny_fragments_merge_correctly() -> None:
    text = "Hi.\n\nThis first real paragraph is long enough.\n\nBye.\n\nEnd."
    segments = segment_transcript(text, mode="paragraph", min_chars=20)
    assert segments == [
        SegmentDraft(id="t_01", text="Hi. This first real paragraph is long enough. Bye. End.")
    ]

    text_two = (
        "A long opening paragraph with plenty of text.\n\n"
        "Ok.\n\nAnother long paragraph right after."
    )
    segments_two = segment_transcript(text_two, mode="paragraph", min_chars=20)
    assert segments_two == [
        SegmentDraft(id="t_01", text="A long opening paragraph with plenty of text. Ok."),
        SegmentDraft(id="t_02", text="Another long paragraph right after."),
    ]

    tiny_only = segment_transcript("Tiny.", mode="paragraph", min_chars=20)
    assert tiny_only == [SegmentDraft(id="t_01", text="Tiny.")]


def test_id_widening_past_99_segments_and_stability() -> None:
    paragraphs = [f"Paragraph number {i:03d} with enough words." for i in range(1, 121)]
    text = "\n\n".join(paragraphs)

    first_run = segment_transcript(text, mode="paragraph", min_chars=10)
    second_run = segment_transcript(text, mode="paragraph", min_chars=10)

    assert len(first_run) == 120
    assert first_run[0].id == "t_01"
    assert first_run[98].id == "t_99"
    assert first_run[99].id == "t_100"
    assert first_run[119].id == "t_120"
    assert first_run == second_run


def test_invalid_mode_or_min_chars_raises() -> None:
    with pytest.raises(ValueError, match="min_chars"):
        segment_transcript("Hello world.", min_chars=0)
    with pytest.raises(ValueError):
        segment_transcript("Hello world.", mode="word")


@pytest.mark.parametrize("fixture_name", ["short.txt", "medium.txt", "long.txt"])
@pytest.mark.parametrize("mode", [SegmentationMode.PARAGRAPH, SegmentationMode.SENTENCE])
def test_fixtures_preserve_all_words_and_sequential_ids(
    fixture_name: str, mode: SegmentationMode
) -> None:
    raw = (FIXTURES_DIR / fixture_name).read_text(encoding="utf-8")
    segments = segment_transcript(raw, mode=mode, min_chars=20)

    assert len(segments) > 0
    expected_ids = [f"t_{i:02d}" for i in range(1, len(segments) + 1)]
    assert [s.id for s in segments] == expected_ids

    reconstructed_words = " ".join(s.text for s in segments).split()
    original_words = raw.split()
    assert reconstructed_words == original_words
