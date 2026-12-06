"""Live integration smoke test for Phase 2 search providers (skipped in offline CI)."""

from __future__ import annotations

import pytest

from tx2assets.config import load_config
from tx2assets.search import build_providers


@pytest.mark.live
def test_live_open_and_configured_providers_return_results() -> None:
    cfg = load_config()
    providers = build_providers(cfg)
    assert providers, "Expected at least open search providers to initialize."

    # Exercise all initialized providers on a real historical query.
    results = []
    for provider in providers:
        items = provider.search("Jacques Piccard bathyscaphe Trieste", max_results=2)
        results.extend(items)

    assert len(results) >= 1
