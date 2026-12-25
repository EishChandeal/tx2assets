"""Final per-segment `evidence.md` generator for Phase 5.

Role: Replace Phase 2's URL-only `{t_id}/evidence.md` with structured Markdown tables
covering kept assets, unscraped sources, rejected candidates, and optional unfetched
search URLs from `search_results.json`.
Inputs: A `Segment`, target segment directory, and optional `SearchResult` list.
Outputs: Atomically written `evidence.md` path, or `None` for skipped segments.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from tx2assets.fetch.atomic import write_text_atomically
from tx2assets.finalize.markdown import md_blockquote, md_cell, md_link, md_url
from tx2assets.schema import Segment
from tx2assets.search.base import SearchResult, normalize_url_for_dedupe


def _format_entities(segment: Segment) -> list[str]:
    ent = segment.entities
    groups = (
        ("People", ent.people),
        ("Places", ent.places),
        ("Dates", ent.dates),
        ("Events", ent.events),
        ("Organizations", ent.organizations),
        ("Concepts", ent.concepts),
    )
    lines = [
        f"- **{label}:** {', '.join(md_cell(item) for item in values)}"
        for label, values in groups
        if values
    ]
    return lines


def _collect_unfetched(
    segment: Segment,
    search_results: Sequence[SearchResult] | None,
) -> list[SearchResult]:
    if not search_results:
        return []

    seen_urls: set[str] = set()
    for asset in segment.assets:
        seen_urls.add(normalize_url_for_dedupe(asset.source_url))
    for item in segment.unscraped:
        seen_urls.add(normalize_url_for_dedupe(item.url))
    for rej in segment.rejected:
        seen_urls.add(normalize_url_for_dedupe(rej.source_url))

    extras: list[SearchResult] = []
    for candidate in search_results:
        norm = normalize_url_for_dedupe(candidate.url)
        if not norm or norm in seen_urls:
            continue
        seen_urls.add(norm)
        extras.append(candidate)
    return extras


def render_segment_evidence(
    segment: Segment,
    *,
    search_results: Sequence[SearchResult] | None = None,
    include_unfetched: bool = True,
) -> str:
    """Render structured Markdown provenance content for one non-skipped segment."""
    lines: list[str] = [f"# {segment.id}", "", md_blockquote(segment.text), ""]

    entity_lines = _format_entities(segment)
    if entity_lines:
        lines.extend(["## Context", "", *entity_lines])
        if segment.visual_intent:
            intents = ", ".join(md_cell(item) for item in segment.visual_intent)
            lines.append(f"- **Visual Intent:** {intents}")
        if segment.queries:
            queries = ", ".join(f"`{md_cell(q)}`" for q in segment.queries)
            lines.append(f"- **Queries:** {queries}")
        lines.append("")
    elif segment.visual_intent or segment.queries:
        lines.extend(["## Context", ""])
        if segment.visual_intent:
            intents = ", ".join(md_cell(item) for item in segment.visual_intent)
            lines.append(f"- **Visual Intent:** {intents}")
        if segment.queries:
            queries = ", ".join(f"`{md_cell(q)}`" for q in segment.queries)
            lines.append(f"- **Queries:** {queries}")
        lines.append("")

    # Kept assets
    lines.extend([f"## Kept Assets ({len(segment.assets)})", ""])
    if segment.assets:
        lines.extend(
            [
                "| File | Type | Role | Relevance | License | Source |",
                "| :--- | :--- | :--- | ---: | :--- | :--- |",
            ]
        )
        for asset in segment.assets:
            role = asset.role.value if asset.role is not None else "—"
            rel = f"{asset.relevance:.2f}" if asset.relevance is not None else "—"
            lic = md_cell(asset.license) or "unknown"
            lines.append(
                f"| {md_link(asset.file, asset.file)} | `{asset.type.value}` | `{role}` "
                f"| {rel} | `{lic}` | {md_url(asset.source_url)} |"
            )
    else:
        lines.append("_None._")
    lines.append("")

    # Unscraped sources
    lines.extend([f"## Unscraped Sources ({len(segment.unscraped)})", ""])
    if segment.unscraped:
        lines.extend(
            [
                "| URL | Reason | Note |",
                "| :--- | :--- | :--- |",
            ]
        )
        for item in segment.unscraped:
            note = md_cell(item.note, max_len=160) if item.note else "—"
            lines.append(f"| {md_url(item.url)} | `{item.reason.value}` | {note} |")
    else:
        lines.append("_None._")
    lines.append("")

    # Rejected candidates
    lines.extend([f"## Rejected Candidates ({len(segment.rejected)})", ""])
    if segment.rejected:
        lines.extend(
            [
                "| Source URL | Reason |",
                "| :--- | :--- |",
            ]
        )
        for rej in segment.rejected:
            lines.append(f"| {md_url(rej.source_url)} | `{md_cell(rej.reason)}` |")
    else:
        lines.append("_None._")
    lines.append("")

    # Optional additional search URLs (collapsible to preserve provenance cleanly)
    if include_unfetched:
        extras = _collect_unfetched(segment, search_results)
        if extras:
            lines.extend(
                [
                    f"## Additional Search Candidates ({len(extras)})",
                    "",
                    "<details>",
                    f"<summary>Show {len(extras)} unfetched search URL(s)</summary>",
                    "",
                    "| Provider | Type | Title | URL |",
                    "| :--- | :--- | :--- | :--- |",
                ]
            )
            for item in extras:
                title = md_cell(item.title, max_len=100) or "—"
                lines.append(
                    f"| `{md_cell(item.provider)}` | `{item.source_type.value}` "
                    f"| {title} | {md_url(item.url)} |"
                )
            lines.extend(["", "</details>", ""])

    return "\n".join(lines).rstrip() + "\n"


def write_segment_evidence(
    segment: Segment,
    *,
    target_dir: Path,
    search_results: Sequence[SearchResult] | None = None,
    include_unfetched: bool = True,
) -> Path | None:
    """Atomically write structured `evidence.md` for an active segment.

    Skipped segments never receive a directory or `evidence.md` file.
    """
    if segment.skip:
        return None
    target_path = target_dir / "evidence.md"
    content = render_segment_evidence(
        segment,
        search_results=search_results,
        include_unfetched=include_unfetched,
    )
    write_text_atomically(target_path, content)
    return target_path
