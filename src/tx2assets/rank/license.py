"""License normalization and 3-tier commercial tie-breaker scoring for Phase 4.

Role: Map provider names and raw `license_hint` strings (Wikimedia, NASA,
Pixabay, Internet Archive, LoC) into standardized license tags, keeping all
unverified web/YouTube sources strictly marked as `"unknown"`.
Inputs: Provider name, optional `license_hint` string, and `source_url`.
Outputs: Standardized license tag string and commercial tie-breaker bonus.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

_CC_URL_RE = re.compile(
    r"creativecommons\.org/licenses/([a-z-]+)/([0-9]+\.[0-9]+)",
    re.IGNORECASE,
)
_CC_TEXT_RE = re.compile(
    r"\bcc[\s_-]*(by(?:[\s_-]*(?:sa|nc|nd))*)(?:[\s_-]*([0-9]+\.[0-9]+))?",
    re.IGNORECASE,
)

_TIER1_LICENSES: frozenset[str] = frozenset(
    {
        "public_domain",
        "public_domain_nasa",
        "cc0",
        "no_known_restrictions",
        "pixabay_license",
    }
)


def _normalize_cc_clause(clause: str, version: str | None) -> str:
    parts = [tok.lower() for tok in re.split(r"[\s_-]+", clause.strip()) if tok]
    base = "cc_" + "_".join(parts)
    if version:
        return f"{base}_{version}"
    return base


def normalize_license(
    *,
    provider: str | None = None,
    license_hint: str | None = None,
    source_url: str = "",
) -> str:
    """Return a standardized license tag, defaulting strictly to `"unknown"`."""
    prov = (provider or "").strip().lower()
    hint = (license_hint or "").strip()
    hint_low = hint.lower()
    host = (urlparse(source_url).hostname or "").lower()

    if prov == "nasa" or hint_low == "public_domain_nasa" or host.endswith(".nasa.gov"):
        return "public_domain_nasa"

    if prov == "pixabay" or hint_low == "pixabay" or host in ("pixabay.com", "cdn.pixabay.com"):
        return "pixabay_license"

    if hint_low == "no_known_restrictions":
        return "no_known_restrictions"

    if hint:
        if "creativecommons.org/publicdomain/zero" in hint_low or "cc0" in hint_low:
            return "cc0"

        if (
            "creativecommons.org/publicdomain/mark" in hint_low
            or "usa.gov/government-works" in hint_low
            or "public domain" in hint_low
            or hint_low.startswith("pd-")
            or hint_low == "pd"
            or "cc-pd-mark" in hint_low
        ):
            return "public_domain"

        url_match = _CC_URL_RE.search(hint_low)
        if url_match:
            return _normalize_cc_clause(url_match.group(1), url_match.group(2))

        text_match = _CC_TEXT_RE.search(hint_low)
        if text_match:
            return _normalize_cc_clause(text_match.group(1), text_match.group(2))

        if hint_low == "attribution":
            return "cc_by"

        if any(tok in hint_low for tok in ("copyright", "all rights reserved", "fair use")):
            return "restricted"

    return "unknown"


def license_bonus(license_tag: str, *, prefer_open: bool = True) -> float:
    """Compute a small commercial-safety tie-breaker for ranking equal-relevance assets.

    Non-commercial (`_nc`) and `unknown` licenses receive zero boost so monetized
    video workflows prefer verified public-domain or commercial-safe assets on ties.
    """
    if not prefer_open:
        return 0.0

    tag = license_tag.strip().lower()
    if tag in _TIER1_LICENSES:
        return 0.05
    if tag.startswith("cc_by") and "_nc" not in tag:
        return 0.03
    return 0.0
