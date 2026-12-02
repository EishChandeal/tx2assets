"""Deterministic paragraph and sentence transcript segmentation."""

from __future__ import annotations

import re
from dataclasses import dataclass

from tx2assets.config import SegmentationMode

ABBREVIATIONS: frozenset[str] = frozenset(
    {
        "U.S.",
        "D.C.",
        "Dr.",
        "Mr.",
        "Mrs.",
        "Ms.",
        "Lt.",
        "Col.",
        "Gen.",
        "Sgt.",
        "St.",
        "Ph.D.",
        "e.g.",
        "i.e.",
        "etc.",
        "vs.",
        "Jr.",
        "Sr.",
    }
)
_ABBREVIATIONS_LOWER: frozenset[str] = frozenset(abbr.lower() for abbr in ABBREVIATIONS)
_INITIALS_PATTERN = re.compile(r"(?:[A-Za-z]\.)+")
_OPENING_WRAPPERS = "\"'“‘(["
_CLOSING_WRAPPERS = frozenset({'"', "'", "”", "’", ")", "]"})
_TERMINAL_PUNCT = frozenset({".", "!", "?"})
_BLANK_LINE_RE = re.compile(r"\n[ \t]*\n+")
_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class SegmentDraft:
    """A segmented piece of transcript text before LLM extraction."""

    id: str
    text: str


def _normalize_newlines(text: str) -> str:
    """Convert CRLF and bare CR line endings to LF."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _collapse_whitespace(text: str) -> str:
    """Collapse internal whitespace runs to single spaces and strip edges."""
    return _WHITESPACE_RE.sub(" ", text).strip()


def _is_non_splitting_period(paragraph: str, index: int) -> bool:
    """Return True if the period at `index` should not end a sentence."""
    if (index > 0 and paragraph[index - 1] == ".") or (
        index + 1 < len(paragraph) and paragraph[index + 1] == "."
    ):
        return True

    if (
        index > 0
        and index + 1 < len(paragraph)
        and paragraph[index - 1].isdigit()
        and paragraph[index + 1].isdigit()
    ):
        return True

    word_start = index
    while word_start > 0 and paragraph[word_start - 1] != " ":
        word_start -= 1
    token = paragraph[word_start : index + 1].lstrip(_OPENING_WRAPPERS)

    if token.lower() in _ABBREVIATIONS_LOWER:
        return True
    if _INITIALS_PATTERN.fullmatch(token):
        return True

    return False


def _split_paragraph_into_sentences(paragraph: str) -> list[str]:
    """Split a whitespace-collapsed paragraph into sentences."""
    if not paragraph:
        return []

    sentences: list[str] = []
    start = 0
    i = 0
    length = len(paragraph)

    while i < length:
        ch = paragraph[i]
        if ch not in _TERMINAL_PUNCT:
            i += 1
            continue

        if ch == "." and _is_non_splitting_period(paragraph, i):
            i += 1
            continue

        end = i + 1
        while end < length and paragraph[end] in _CLOSING_WRAPPERS:
            end += 1

        if end < length and paragraph[end] != " ":
            i += 1
            continue

        chunk = paragraph[start:end].strip()
        if chunk:
            sentences.append(chunk)

        while end < length and paragraph[end] == " ":
            end += 1
        start = end
        i = end

    tail = paragraph[start:].strip()
    if tail:
        sentences.append(tail)

    return sentences


def _merge_short_segments(chunks: list[str], min_chars: int) -> list[str]:
    """Merge chunks shorter than `min_chars` into adjacent segments."""
    merged: list[str] = []
    pending_prefix: str | None = None

    for chunk in chunks:
        candidate = f"{pending_prefix} {chunk}".strip() if pending_prefix is not None else chunk
        if len(candidate) < min_chars:
            if merged:
                merged[-1] = f"{merged[-1]} {candidate}"
                pending_prefix = None
            else:
                pending_prefix = candidate
        else:
            merged.append(candidate)
            pending_prefix = None

    if pending_prefix is not None:
        merged.append(pending_prefix)

    return merged


def segment_transcript(
    text: str,
    mode: str | SegmentationMode = SegmentationMode.PARAGRAPH,
    min_chars: int = 20,
) -> list[SegmentDraft]:
    """Split transcript text into ordered, ID-tagged SegmentDraft objects."""
    if min_chars < 1:
        raise ValueError("min_chars must be >= 1.")

    seg_mode = SegmentationMode(mode)
    normalized = _normalize_newlines(text).strip()
    if not normalized:
        return []

    raw_paragraphs = [
        _collapse_whitespace(part)
        for part in _BLANK_LINE_RE.split(normalized)
        if _collapse_whitespace(part)
    ]
    if not raw_paragraphs:
        return []

    if seg_mode is SegmentationMode.PARAGRAPH:
        raw_chunks = raw_paragraphs
    else:
        raw_chunks = []
        for para in raw_paragraphs:
            raw_chunks.extend(_split_paragraph_into_sentences(para))

    merged_chunks = _merge_short_segments(raw_chunks, min_chars)
    return [
        SegmentDraft(id=f"t_{index:02d}", text=chunk)
        for index, chunk in enumerate(merged_chunks, start=1)
    ]
