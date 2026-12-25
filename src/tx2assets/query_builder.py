"""Deterministic search query builder for extracted transcript segments.

Role: Turn each non-skipped segment's extracted entities and visual_intent into
2-5 concise, non-duplicate search queries for Phase 2 providers.
Inputs: A `Segment` (from manifest.json) and query count limits.
Outputs: An ordered `list[str]` of deduplicated search query strings.
"""

from __future__ import annotations

import re

from tx2assets.schema import Segment

_PUNCT_SPACE_RE = re.compile(r"[^\w\s]+")
_WHITESPACE_RE = re.compile(r"\s+")
# Bare clock times (e.g. "1:06 p.m.", "14:30", "noon") pollute web search with "time now" hits.
_CLOCK_TIME_ONLY_RE = re.compile(
    r"^(?:(?:around|about|at|by)\s+)?"
    r"(?:\d{1,2}(?::\d{2})?(?::\d{2})?\s*(?:a\.?\s*m\.?|p\.?\s*m\.?|hrs?|hours?)"
    r"|\d{1,2}:\d{2}(?::\d{2})?"
    r"|noon|midnight)$",
    re.IGNORECASE,
)
# Small glue words ignored only when checking whether two queries say the same thing.
_STOPWORDS: frozenset[str] = frozenset(
    {"a", "an", "and", "at", "for", "from", "in", "of", "on", "the", "to", "with"}
)


def _clean_phrase(text: str) -> str:
    """Collapse internal whitespace and strip outer whitespace."""
    return _WHITESPACE_RE.sub(" ", text).strip()


def _is_clock_time_only(text: str) -> bool:
    """Return True for standalone clock-time strings with no calendar date or year."""
    cleaned = _clean_phrase(text)
    return bool(cleaned and _CLOCK_TIME_ONLY_RE.fullmatch(cleaned))


def _dedupe_preserving_order(items: list[str]) -> list[str]:
    """Remove case-insensitive exact duplicates while keeping original order."""
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        cleaned = _clean_phrase(item)
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def _significant_tokens(text: str) -> set[str]:
    """Extract lowercase content tokens for overlap and near-duplicate checks."""
    stripped = _PUNCT_SPACE_RE.sub(" ", text.lower())
    tokens = [tok for tok in stripped.split() if tok and tok not in _STOPWORDS]
    return set(tokens)


def _terms_overlap(a: str, b: str) -> bool:
    """Return True if two phrases share most tokens or one contains the other.

    Used to avoid awkward redundant queries like "Xerox Xerox PARC" or
    "Guam map of Guam" when visual_intent already names the entity.
    """
    a_low = a.lower()
    b_low = b.lower()
    if a_low in b_low or b_low in a_low:
        return True
    toks_a = _significant_tokens(a)
    toks_b = _significant_tokens(b)
    if not toks_a or not toks_b:
        return False
    smaller = min(len(toks_a), len(toks_b))
    return len(toks_a & toks_b) / smaller >= 0.8


def _is_near_duplicate(candidate: str, existing: list[str], threshold: float = 0.8) -> bool:
    """Return True if candidate matches an existing query in token content."""
    cand_tokens = _significant_tokens(candidate)
    if not cand_tokens:
        return True
    for prior in existing:
        prior_tokens = _significant_tokens(prior)
        if cand_tokens == prior_tokens:
            return True
        union_size = len(cand_tokens | prior_tokens)
        if union_size > 0 and (len(cand_tokens & prior_tokens) / union_size) >= threshold:
            return True
    return False


def _join_terms(*parts: str) -> str:
    """Join distinct query parts into one clean search string."""
    kept: list[str] = []
    for part in parts:
        cleaned = _clean_phrase(part)
        if not cleaned:
            continue
        if any(_terms_overlap(cleaned, prev) for prev in kept):
            continue
        kept.append(cleaned)
    return " ".join(kept)


def build_queries_for_segment(
    segment: Segment,
    *,
    min_queries: int = 2,
    max_queries: int = 5,
) -> list[str]:
    """Generate 2-5 deduplicated search queries from a segment's entities and visual_intent.

    Skipped segments always receive an empty query list.
    """
    if min_queries < 1:
        raise ValueError("min_queries must be >= 1.")
    if max_queries < min_queries:
        raise ValueError("max_queries must be >= min_queries.")

    if segment.skip:
        return []

    ent = segment.entities
    people = _dedupe_preserving_order(ent.people)
    orgs = _dedupe_preserving_order(ent.organizations)
    events = _dedupe_preserving_order(ent.events)
    places = _dedupe_preserving_order(ent.places)
    concepts = _dedupe_preserving_order(ent.concepts)
    dates = [d for d in _dedupe_preserving_order(ent.dates) if not _is_clock_time_only(d)]
    intents = _dedupe_preserving_order(segment.visual_intent)

    # Primary subjects carry the strongest visual/search anchor for the segment.
    subjects = _dedupe_preserving_order(events + people + concepts + orgs + places)
    contexts = _dedupe_preserving_order(places + events + dates + concepts)

    if not subjects and not intents and not dates:
        return []

    candidates: list[str] = []

    # 1. Entity triples: subject + context + date when all three add new signal.
    if subjects and contexts and dates:
        for subj in subjects[:2]:
            for ctx in contexts[:2]:
                if _terms_overlap(subj, ctx):
                    continue
                for dt in dates[:1]:
                    candidates.append(_join_terms(subj, ctx, dt))

    # 2. Entity pairs: combine top subjects with distinct places, events, or dates.
    for subj in subjects[:3]:
        for ctx in contexts[:3]:
            if not _terms_overlap(subj, ctx):
                candidates.append(_join_terms(subj, ctx))

    # 3. Visual intent queries: keep self-contained phrases as-is, otherwise anchor with subject.
    primary_anchor = subjects[0] if subjects else (dates[0] if dates else "")
    for intent in intents:
        if any(_terms_overlap(subj, intent) for subj in subjects):
            candidates.append(intent)
        elif primary_anchor:
            candidates.append(_join_terms(primary_anchor, intent))
        else:
            candidates.append(intent)

    # 4. Pair remaining distinct subjects (e.g. person + concept, org + person).
    for i, first in enumerate(subjects[:4]):
        for second in subjects[i + 1 : 4]:
            if not _terms_overlap(first, second):
                candidates.append(_join_terms(first, second))

    # 5. Standalone entity fallback so sparse segments still reach min_queries when possible.
    for entity in _dedupe_preserving_order(subjects + dates):
        candidates.append(entity)

    selected: list[str] = []
    for cand in candidates:
        cleaned = _clean_phrase(cand)
        if not cleaned:
            continue
        if _is_near_duplicate(cleaned, selected):
            continue
        selected.append(cleaned)
        if len(selected) >= max_queries:
            break

    # If still short of min_queries and we have unused visual intents paired with secondary
    # entities, add them as long as they are not exact duplicates.
    if len(selected) < min_queries and len(subjects) > 1 and intents:
        for subj in subjects[1:]:
            for intent in intents:
                extra = intent if _terms_overlap(subj, intent) else _join_terms(subj, intent)
                if extra and not _is_near_duplicate(extra, selected, threshold=0.95):
                    selected.append(extra)
                if len(selected) >= min_queries or len(selected) >= max_queries:
                    break
            if len(selected) >= min_queries or len(selected) >= max_queries:
                break

    return selected[:max_queries]
