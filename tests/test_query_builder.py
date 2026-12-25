"""Unit tests for deterministic query generation."""

from __future__ import annotations

import pytest

from tx2assets.query_builder import build_queries_for_segment
from tx2assets.schema import Entities, Segment


def test_skipped_segment_returns_empty_queries() -> None:
    seg = Segment(
        id="t_01",
        text="Think about how that felt.",
        skip=True,
        entities=Entities(people=["Someone"]),
        visual_intent=["portrait"],
    )

    assert build_queries_for_segment(seg) == []


def test_generates_entity_pairs_triples_and_respects_cap() -> None:
    seg = Segment(
        id="t_02",
        text=(
            "The bathyscaphe Trieste, designed by Dr. Auguste Piccard, was used by "
            "Jacques Piccard and U.S. Navy Lt. Don Walsh in Challenger Deep in 1960."
        ),
        entities=Entities(
            people=["Auguste Piccard", "Jacques Piccard", "Don Walsh"],
            places=["Challenger Deep", "Mariana Trench", "Guam"],
            dates=["1960"],
            organizations=["U.S. Navy"],
            concepts=["bathyscaphe Trieste"],
        ),
        visual_intent=["archival photo", "map of Guam", "submarine footage"],
    )

    queries = build_queries_for_segment(seg, min_queries=2, max_queries=5)

    assert 2 <= len(queries) <= 5
    assert len({q.lower() for q in queries}) == len(queries)
    assert any("Trieste" in q or "Piccard" in q for q in queries)


def test_avoids_overlapping_visual_intent_duplication() -> None:
    seg = Segment(
        id="t_01",
        text="In 1960 off Guam, the steel sphere sank.",
        entities=Entities(
            places=["Guam"],
            dates=["1960"],
            concepts=["steel sphere"],
        ),
        visual_intent=["map of Guam"],
    )

    queries = build_queries_for_segment(seg, min_queries=2, max_queries=5)

    for query in queries:
        assert query.lower().count("guam") <= 1


def test_suppresses_near_duplicates_and_subsets() -> None:
    seg = Segment(
        id="t_03",
        text="Metcalfe worked at Xerox PARC on the Xerox Alto.",
        entities=Entities(
            people=["Robert Metcalfe"],
            organizations=["Xerox", "Xerox PARC", "Xerox Palo Alto Research Center"],
            concepts=["Xerox Alto"],
        ),
        visual_intent=["archival photo of Xerox Alto"],
    )

    queries = build_queries_for_segment(seg, min_queries=2, max_queries=5)

    assert 1 <= len(queries) <= 5
    # Should never emit a query repeating "Xerox Xerox".
    assert all("xerox xerox" not in q.lower() for q in queries)


def test_sparse_segment_produces_valid_queries_without_inventing_entities() -> None:
    seg = Segment(
        id="t_04",
        text="Walsh checked every gauge twice.",
        entities=Entities(people=["Walsh"]),
        visual_intent=["close-up of pressure gauges"],
    )

    queries = build_queries_for_segment(seg, min_queries=2, max_queries=5)

    assert 1 <= len(queries) <= 5
    assert any("Walsh" in q for q in queries)


def test_empty_non_skipped_segment_returns_empty_list() -> None:
    seg = Segment(id="t_05", text="Empty.", skip=False)
    assert build_queries_for_segment(seg) == []


def test_invalid_query_bounds_raise_value_error() -> None:
    seg = Segment(id="t_01", text="Sample")
    with pytest.raises(ValueError, match="min_queries"):
        build_queries_for_segment(seg, min_queries=0)
    with pytest.raises(ValueError, match="max_queries"):
        build_queries_for_segment(seg, min_queries=4, max_queries=2)


def test_filters_bare_clock_times_while_keeping_calendar_dates() -> None:
    seg = Segment(
        id="t_05",
        text="At 1:06 p.m. on January 23, 1960, the Trieste settled onto the seabed.",
        entities=Entities(
            people=["Piccard"],
            dates=["1:06 p.m.", "14:30", "noon", "January 23, 1960"],
            concepts=["Trieste"],
        ),
        visual_intent=["archival photo"],
    )

    queries = build_queries_for_segment(seg, min_queries=2, max_queries=5)
    assert queries
    for q in queries:
        low = q.lower()
        assert "1:06" not in low
        assert "14:30" not in low
        assert "noon" not in low
    assert any("1960" in q for q in queries)
