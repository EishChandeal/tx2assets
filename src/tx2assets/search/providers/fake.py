"""Deterministic fake search provider for offline pipeline and CLI tests.

Role: Simulate search provider responses and scripted failures without touching
the network so runner, caching, and CLI tests stay fast and reproducible.
Inputs: Query string, `max_results`, optional scripted exceptions or responses.
Outputs: Deterministic `list[SearchResult]` or raised `SearchError`.
"""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import quote_plus

from tx2assets.schema import AssetType
from tx2assets.search.base import SearchResult


class FakeSearchProvider:
    """In-memory SearchProvider for offline testing."""

    def __init__(
        self,
        name: str = "fake",
        *,
        source_type: AssetType = AssetType.IMAGE,
        license_hint: str | None = None,
        outcomes: Iterable[list[SearchResult] | Exception] | None = None,
    ) -> None:
        self.name = name
        self.supported_types = (source_type,)
        self._source_type = source_type
        self._license_hint = license_hint
        self._outcomes = list(outcomes) if outcomes is not None else None
        self.calls: list[tuple[str, int]] = []

    def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """Return scripted results/errors or synthesize deterministic dummy results."""
        self.calls.append((query, max_results))
        if self._outcomes is not None:
            outcome = self._outcomes.pop(0) if self._outcomes else []
            if isinstance(outcome, Exception):
                raise outcome
            return outcome[:max_results]

        slug = quote_plus(query.lower())
        count = min(max_results, 2)
        return [
            SearchResult(
                url=f"https://{self.name}.example.org/item/{slug}/{idx + 1}",
                title=f"{self.name} result {idx + 1} for {query}",
                snippet=f"Mock snippet for {query}",
                source_type=self._source_type,
                thumbnail=f"https://{self.name}.example.org/thumb/{slug}/{idx + 1}.jpg",
                provider=self.name,
                query=query,
                license_hint=self._license_hint,
            )
            for idx in range(count)
        ]
