"""Content validation and failure classification helpers for Phase 3.

Role: Verify downloaded bytes via magic headers (preventing HTML error pages
from masquerading as images/videos) and map HTTP/content failures to `FailureReason`.
Inputs: Leading file bytes, `Content-Type` headers, HTTP status codes, and body text.
Outputs: Detected image extension or `(FailureReason, note)` pairs.
"""

from __future__ import annotations

from collections.abc import Mapping

from tx2assets.schema import FailureReason

_PAYWALL_MARKERS: tuple[str, ...] = (
    "subscribe to continue",
    "subscriber-only",
    "subscribers only",
    "become a member to read",
    "already a subscriber",
    "you have reached your article limit",
    "paywall",
)
_LOGIN_MARKERS: tuple[str, ...] = (
    "log in to continue",
    "sign in to continue",
    "sign in to view",
    "must be logged in",
    "login required",
    "create an account to continue",
)
_BOT_WALL_MARKERS: tuple[str, ...] = (
    "just a moment...",
    "cf-browser-verification",
    "attention required! | cloudflare",
    "verify you are human",
    "please complete the captcha",
    "g-recaptcha",
    "hcaptcha",
    "access denied",
)
_GEO_MARKERS: tuple[str, ...] = (
    "not available in your country",
    "not available in your region",
    "unavailable in your location",
    "geo-blocked",
)


def sniff_image_extension(header: bytes) -> str | None:
    """Detect common raster image formats strictly from leading magic bytes."""
    if header.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return ".webp"
    if header.startswith(b"BM"):
        return ".bmp"
    if header.startswith((b"II*\x00", b"MM\x00*")):
        return ".tiff"
    return None


def looks_like_html(header: bytes, content_type: str = "") -> bool:
    """Return True if headers or leading bytes indicate an HTML document."""
    ct_low = content_type.lower()
    if "text/html" in ct_low or "application/xhtml" in ct_low:
        return True
    sample = header.lstrip()[:64].lower()
    return sample.startswith((b"<!doctype html", b"<html", b"<head", b"<body", b"<script"))


def classify_text_gate(body_text: str) -> tuple[FailureReason, str] | None:
    """Inspect HTML or error text for paywall, login, geo, or anti-bot gates."""
    low = body_text[:8192].lower()
    if any(marker in low for marker in _PAYWALL_MARKERS):
        return FailureReason.PAYWALL, "paywall_detected"
    if any(marker in low for marker in _LOGIN_MARKERS):
        return FailureReason.LOGIN_REQUIRED, "login_gate_detected"
    if any(marker in low for marker in _GEO_MARKERS):
        return FailureReason.GEO_BLOCKED, "geo_block_detected"
    if any(marker in low for marker in _BOT_WALL_MARKERS):
        return FailureReason.ROBOTS_BLOCKED, "bot_or_challenge_page"
    return None


def classify_http_failure(
    status_code: int,
    body_text: str = "",
    *,
    headers: Mapping[str, str] | None = None,
) -> tuple[FailureReason, str]:
    """Map an HTTP error status and optional body preview to `FailureReason`."""
    gate = classify_text_gate(body_text) if body_text else None

    if status_code == 402:
        return FailureReason.PAYWALL, "HTTP 402 Payment Required"
    if status_code == 401:
        return FailureReason.LOGIN_REQUIRED, "HTTP 401 Unauthorized"
    if status_code == 403:
        if gate is not None:
            return gate
        # Distinguish login walls from generic anti-bot 403s when header hints exist.
        server = (headers or {}).get("server", "").lower() if headers else ""
        if "cloudflare" in server:
            return FailureReason.ROBOTS_BLOCKED, "HTTP 403 blocked by WAF/bot guard"
        return FailureReason.LOGIN_REQUIRED, "HTTP 403 Forbidden"
    if status_code in (404, 410):
        return FailureReason.NOT_FOUND, f"HTTP {status_code}"
    if status_code == 451:
        return FailureReason.GEO_BLOCKED, "HTTP 451 Unavailable For Legal Reasons"
    if status_code == 413:
        return FailureReason.TOO_LARGE, "HTTP 413 Payload Too Large"
    if status_code in (408, 429, 504):
        return FailureReason.TIMEOUT, f"HTTP {status_code}"
    if gate is not None:
        return gate
    return FailureReason.OTHER, f"HTTP {status_code}"
