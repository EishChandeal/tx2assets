"""Deterministic rule-based fake LLM client for offline tests."""

from __future__ import annotations

import re
from collections.abc import Iterable

from tx2assets.llm.base import (
    LLMAuthError,
    LLMInvalidResponseError,
    LLMRateLimitError,
    SegmentExtraction,
)
from tx2assets.schema import Entities
from tx2assets.segmenter import SegmentDraft

_YEAR_RE = re.compile(r"\b(?:1[0-9]{3}|20[0-9]{2})\b")
_CAP_PHRASE_RE = re.compile(r"\b(?:[A-Z][a-zA-Z0-9'\.-]+(?:\s+[A-Z][a-zA-Z0-9'\.-]+)*)\b")
_NON_ENTITY_STARTERS = frozenset(
    {
        "A",
        "After",
        "All",
        "Almost",
        "An",
        "And",
        "Another",
        "As",
        "At",
        "Before",
        "Between",
        "Both",
        "But",
        "By",
        "Chapter",
        "Did",
        "Does",
        "During",
        "Each",
        "Even",
        "Every",
        "First",
        "For",
        "From",
        "He",
        "Her",
        "Here",
        "His",
        "However",
        "If",
        "In",
        "Inside",
        "Instead",
        "It",
        "Its",
        "Just",
        "Later",
        "Looking",
        "Meanwhile",
        "More",
        "Most",
        "Neither",
        "No",
        "Not",
        "Now",
        "Of",
        "On",
        "Once",
        "One",
        "Only",
        "Or",
        "Our",
        "Outside",
        "Perhaps",
        "Rather",
        "Second",
        "She",
        "Since",
        "So",
        "Some",
        "Still",
        "Such",
        "That",
        "The",
        "Their",
        "Then",
        "There",
        "These",
        "They",
        "Think",
        "This",
        "Those",
        "Though",
        "Through",
        "Today",
        "Together",
        "True",
        "Two",
        "Under",
        "Unlike",
        "Until",
        "Wait",
        "We",
        "What",
        "When",
        "Whenever",
        "Where",
        "While",
        "With",
        "Within",
        "Without",
        "Working",
        "Years",
        "Yes",
        "Yet",
        "You",
    }
)
_MONTHS = frozenset(
    {
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    }
)
_ORG_MARKERS = (
    "Navy",
    "NASA",
    "University",
    "College",
    "Corporation",
    "Corp",
    "Inc",
    "PARC",
    "IEEE",
    "Bureau",
    "Department",
    "Office",
    "Press",
    "Committee",
    "Alliance",
    "Laboratory",
)
_PLACE_MARKERS = (
    "Ocean",
    "Trench",
    "Deep",
    "Mountains",
    "River",
    "Harbor",
    "City",
    "Guam",
    "Switzerland",
    "California",
    "Massachusetts",
    "Virginia",
    "Pennsylvania",
    "Hawaii",
    "London",
    "Paris",
    "Boston",
    "Philadelphia",
    "Cambridge",
    "Washington",
    "New York",
    "United States",
    "Palo Alto",
)


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _extract_rule_based(segment: SegmentDraft) -> SegmentExtraction:
    text = segment.text
    dates = _dedupe(_YEAR_RE.findall(text))
    people: list[str] = []
    places: list[str] = []
    organizations: list[str] = []
    concepts: list[str] = []

    for match in _CAP_PHRASE_RE.finditer(text):
        phrase = match.group(0).strip(".,;:\"'()")
        parts = phrase.split()
        while parts and parts[0] in _NON_ENTITY_STARTERS:
            parts = parts[1:]
        if not parts:
            continue
        cleaned = " ".join(parts)
        if cleaned in _MONTHS:
            continue
        if any(marker in cleaned for marker in _ORG_MARKERS):
            organizations.append(cleaned)
        elif any(marker in cleaned for marker in _PLACE_MARKERS):
            places.append(cleaned)
        elif len(parts) >= 2 or parts[0] in {"Dr.", "Lt.", "Mr.", "Mrs.", "Ms."}:
            people.append(cleaned)
        else:
            concepts.append(cleaned)

    entities = Entities(
        people=_dedupe(people),
        places=_dedupe(places),
        dates=dates,
        organizations=_dedupe(organizations),
        concepts=_dedupe(concepts),
    )

    has_entities = any(
        (
            entities.people,
            entities.places,
            entities.dates,
            entities.events,
            entities.organizations,
            entities.concepts,
        )
    )

    visual_intent: list[str] = []
    if entities.people:
        visual_intent.append("portrait")
    if entities.places:
        visual_intent.append("location map")
    if entities.dates or entities.organizations:
        visual_intent.append("archival photo")
    if has_entities and not visual_intent:
        visual_intent.append("editorial illustration")

    return SegmentExtraction(
        segment_id=segment.id,
        entities=entities,
        visual_intent=visual_intent[:3],
        skip=not has_entities,
    )


class FakeLLMClient:
    """Deterministic rule-based LLMClient with configurable failure injection."""

    def __init__(
        self,
        *,
        rate_limit_failures: int = 0,
        invalid_json_failures: int = 0,
        invalid_json_always: bool = False,
        auth_error: bool = False,
        fail_segment_ids: Iterable[str] = (),
    ) -> None:
        self.rate_limit_failures = rate_limit_failures
        self.invalid_json_failures = invalid_json_failures
        self.invalid_json_always = invalid_json_always
        self.auth_error = auth_error
        self.fail_segment_ids = set(fail_segment_ids)
        self.calls: list[list[str]] = []
        self._rate_limit_count = 0
        self._invalid_json_count = 0

    def extract(self, segments: list[SegmentDraft]) -> list[SegmentExtraction]:
        """Extract entities deterministically or trigger configured failures."""
        self.calls.append([seg.id for seg in segments])

        if self.auth_error:
            raise LLMAuthError("Simulated authentication failure (401).")

        if self._rate_limit_count < self.rate_limit_failures:
            self._rate_limit_count += 1
            raise LLMRateLimitError("Simulated rate limit (429).", retry_after=0.0)

        if self.invalid_json_always or self._invalid_json_count < self.invalid_json_failures:
            self._invalid_json_count += 1
            raise LLMInvalidResponseError("Simulated malformed JSON response.")

        for seg in segments:
            if seg.id in self.fail_segment_ids:
                raise LLMInvalidResponseError(f"Simulated permanent failure for segment {seg.id}.")

        return [_extract_rule_based(seg) for seg in segments]
