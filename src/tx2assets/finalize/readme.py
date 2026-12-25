"""Project-level `README.md` generator for Phase 5.

Role: Render a deterministic, self-contained `{project_dir}/README.md` summarizing
the project manifest, asset/license breakdowns, per-segment links, and gaps.
Inputs: A validated `Manifest` object and target output path.
Outputs: Atomically written `{project_dir}/README.md` path.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from tx2assets.fetch.atomic import write_text_atomically
from tx2assets.finalize.markdown import md_cell, md_link
from tx2assets.schema import Manifest


def _format_counter(counts: Counter[str]) -> str:
    if not counts:
        return "—"
    return ", ".join(f"`{md_cell(key)}`: {val}" for key, val in sorted(counts.items()))


def render_project_readme(manifest: Manifest) -> str:
    """Render deterministic Markdown documentation for a finalized project folder."""
    active = [seg for seg in manifest.segments if not seg.skip]
    skipped = [seg for seg in manifest.segments if seg.skip]

    type_counts: Counter[str] = Counter()
    license_counts: Counter[str] = Counter()
    total_assets = 0
    total_unscraped = 0
    total_rejected = 0

    for seg in active:
        total_assets += len(seg.assets)
        total_unscraped += len(seg.unscraped)
        total_rejected += len(seg.rejected)
        for asset in seg.assets:
            type_counts[asset.type.value] += 1
            license_counts[asset.license] += 1

    lines: list[str] = [
        f"# {md_cell(manifest.project)}",
        "",
        (
            f"Prepared by `tx2assets` — manifest `manifest.json` "
            f'(`schema_version: "{manifest.schema_version}"`).'
        ),
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| :--- | :--- |",
        f"| Segments total | {len(manifest.segments)} |",
        f"| Active segments | {len(active)} |",
        f"| Skipped segments | {len(skipped)} |",
        f"| Kept assets | {total_assets} |",
        f"| Unscraped sources | {total_unscraped} |",
        f"| Rejected candidates | {total_rejected} |",
        f"| Assets by type | {_format_counter(type_counts)} |",
        f"| Assets by license | {_format_counter(license_counts)} |",
        "",
        "## Segments",
        "",
        "| ID | Status | Assets | Unscraped | Rejected | Evidence | Preview |",
        "| :--- | :--- | ---: | ---: | ---: | :--- | :--- |",
    ]

    for seg in manifest.segments:
        status = "skipped" if seg.skip else "active"
        evidence_cell = "—" if seg.skip else md_link("evidence.md", f"{seg.id}/evidence.md")
        preview = md_cell(seg.text, max_len=72)
        lines.append(
            f"| `{seg.id}` | `{status}` | {len(seg.assets)} | {len(seg.unscraped)} "
            f"| {len(seg.rejected)} | {evidence_cell} | {preview} |"
        )

    attention_lines: list[str] = []
    for seg in active:
        flags: list[str] = []
        if not seg.assets:
            flags.append("0 kept assets")
        if seg.unscraped:
            flags.append(f"{len(seg.unscraped)} unscraped source(s)")
        unknown_lic = sum(1 for a in seg.assets if a.license == "unknown")
        if unknown_lic:
            flags.append(f"{unknown_lic} asset(s) with `unknown` license")
        if flags:
            attention_lines.append(f"- `{seg.id}`: {', '.join(flags)}")

    lines.extend(["", "## Needs Attention", ""])
    if attention_lines:
        lines.extend(attention_lines)
    else:
        lines.append("_No segment gaps flagged._")

    lines.extend(
        [
            "",
            "## Notes for Downstream Assembly",
            "",
            "- `manifest.json` is the machine-readable source of truth for segments, asset paths, "
            "roles, relevance scores, and SHA-256 digests.",
            "- Each active `{segment_id}/evidence.md` lists kept assets alongside unscraped, "
            "rejected, and search provenance.",
            "- `.rejected/` (when present) stores archived overflow from ranking and is excluded "
            "from the final cut.",
            "",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def write_project_readme(manifest: Manifest, target_path: Path) -> Path:
    """Atomically write the project-level `README.md` file."""
    content = render_project_readme(manifest)
    write_text_atomically(target_path, content)
    return target_path
