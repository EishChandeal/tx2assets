"""URL-only evidence.md generator for Phase 2 search results.

Role: Create per-segment folders for non-skipped segments and write clean,
URL-only `evidence.md` files (Phase 5 later replaces these with full tables).
Inputs: A `Segment` (`asset_location`, `skip`) and its deduplicated `SearchResult` list.
Outputs: Path to the written `evidence.md` file, or `None` for skipped segments.
"""

from __future__ import annotations

from pathlib import Path

from tx2assets.schema import Segment
from tx2assets.search.base import SearchResult, normalize_url_for_dedupe


def write_segment_evidence_urls(
    segment: Segment,
    results: list[SearchResult],
    *,
    fallback_dir: Path | None = None,
) -> Path | None:
    """Write a URL-only `evidence.md` file for a non-skipped segment.

    Skipped segments never get a folder or an evidence file.
    """
    if segment.skip:
        return None

    target_dir = Path(segment.asset_location) if segment.asset_location else fallback_dir
    if target_dir is None:
        raise ValueError(f"Segment {segment.id!r} has no asset_location or fallback_dir.")

    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / "evidence.md"

    seen: set[str] = set()
    urls: list[str] = []
    for item in results:
        norm = normalize_url_for_dedupe(item.url)
        if norm in seen:
            continue
        seen.add(norm)
        urls.append(item.url)

    lines = [f"# {segment.id}", ""]
    lines.extend(f"- {url}" for url in urls)
    payload = "\n".join(lines).rstrip() + "\n"

    from tx2assets.fetch.atomic import write_text_atomically

    write_text_atomically(target_path, payload)
    return target_path
