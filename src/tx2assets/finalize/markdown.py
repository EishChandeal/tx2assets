"""Markdown escaping and formatting helpers for Phase 5 output documents.

Role: Safely render untrusted web titles, URLs, failure notes, and transcript text
inside Markdown tables and links without breaking formatting.
Inputs: Raw strings and optional max-length caps.
Outputs: Escaped single-line Markdown cell or link strings.
"""

from __future__ import annotations

import re

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")
_WS_RE = re.compile(r"\s+")


def md_cell(text: str | None, *, max_len: int | None = None) -> str:
    """Sanitize arbitrary text for safe placement inside a Markdown table cell."""
    if not text:
        return ""
    cleaned = _CONTROL_RE.sub("", text)
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    if max_len is not None and len(cleaned) > max_len:
        cleaned = cleaned[: max(0, max_len - 1)].rstrip() + "…"
    cleaned = cleaned.replace("\\", "\\\\")
    cleaned = cleaned.replace("|", "\\|")
    cleaned = cleaned.replace("`", "\\`")
    return cleaned


def md_url(url: str) -> str:
    """Format a URL safely for Markdown tables without breaking on parens or pipes."""
    cleaned = _CONTROL_RE.sub("", url).strip()
    cleaned = cleaned.replace("|", "%7C").replace(" ", "%20")
    cleaned = cleaned.replace("(", "%28").replace(")", "%29")
    cleaned = cleaned.replace("<", "%3C").replace(">", "%3E")
    return f"<{cleaned}>" if cleaned else ""


def md_link(label: str, target: str) -> str:
    """Format a relative or external Markdown link safely."""
    safe_label = md_cell(label) or target
    safe_target = _CONTROL_RE.sub("", target).strip()
    safe_target = safe_target.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
    return f"[{safe_label}]({safe_target})"


def md_blockquote(text: str) -> str:
    """Render potentially multi-line text as a clean Markdown blockquote."""
    cleaned = _CONTROL_RE.sub("", text).strip()
    if not cleaned:
        return "> _Empty._"
    return "\n".join(f"> {line}" if line else ">" for line in cleaned.splitlines())
