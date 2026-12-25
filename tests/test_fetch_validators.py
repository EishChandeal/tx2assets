"""Unit tests for magic-byte image sniffing, HTTP failure classification, and robots."""

from __future__ import annotations

import httpx
import pytest

from tx2assets.fetch.robots import DomainRateLimiter, RobotsChecker
from tx2assets.fetch.validators import (
    classify_http_failure,
    looks_like_html,
    sniff_image_extension,
)
from tx2assets.schema import FailureReason


def test_sniff_image_extension_detects_real_headers_and_rejects_html() -> None:
    assert sniff_image_extension(b"\xff\xd8\xff\xe0\x00\x10JFIF") == ".jpg"
    assert sniff_image_extension(b"\x89PNG\r\n\x1a\n\x00\x00") == ".png"
    assert sniff_image_extension(b"GIF89a\x01\x00") == ".gif"
    assert sniff_image_extension(b"RIFF\x24\x00\x00\x00WEBPVP8 ") == ".webp"
    assert sniff_image_extension(b"<!DOCTYPE html><html>") is None
    assert looks_like_html(b"<!DOCTYPE html><html>", "") is True
    assert looks_like_html(b"\x89PNG", "text/html; charset=utf-8") is True
    assert looks_like_html(b"\xff\xd8\xff\xe0", "image/jpeg") is False


@pytest.mark.parametrize(
    ("status", "body", "headers", "expected_reason"),
    [
        (402, "Payment required", {}, FailureReason.PAYWALL),
        (200, "Please subscribe to continue reading", {}, FailureReason.PAYWALL),
        (401, "Unauthorized", {}, FailureReason.LOGIN_REQUIRED),
        (403, "Forbidden", {"server": "cloudflare"}, FailureReason.ROBOTS_BLOCKED),
        (403, "Just a moment... verify you are human", {}, FailureReason.ROBOTS_BLOCKED),
        (403, "Log in to continue viewing", {}, FailureReason.LOGIN_REQUIRED),
        (404, "Not found", {}, FailureReason.NOT_FOUND),
        (410, "Gone", {}, FailureReason.NOT_FOUND),
        (451, "Unavailable", {}, FailureReason.GEO_BLOCKED),
        (413, "Too big", {}, FailureReason.TOO_LARGE),
        (408, "Timeout", {}, FailureReason.TIMEOUT),
        (429, "Rate limit", {}, FailureReason.TIMEOUT),
        (500, "Server error", {}, FailureReason.OTHER),
    ],
)
def test_classify_http_failure_buckets(
    status: int,
    body: str,
    headers: dict[str, str],
    expected_reason: FailureReason,
) -> None:
    reason, _ = classify_http_failure(status, body, headers=headers)
    assert reason is expected_reason


def test_robots_checker_enforces_disallow_and_allows_missing_robots() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "blocked.example":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")
        return httpx.Response(404, text="Not found")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    checker = RobotsChecker(client=client, user_agent="tx2assets")

    assert checker.is_allowed("https://blocked.example/private/pic.jpg") is False
    assert checker.is_allowed("https://blocked.example/public/pic.jpg") is True
    assert checker.is_allowed("https://open.example/anything.jpg") is True


def test_domain_rate_limiter_spaces_requests_to_same_host() -> None:
    clock = [10.0]
    sleeps: list[float] = []

    def fake_sleep(sec: float) -> None:
        sleeps.append(sec)
        clock[0] += sec

    limiter = DomainRateLimiter(min_delay_s=1.5, clock=lambda: clock[0], sleep_fn=fake_sleep)
    limiter.wait("https://example.org/a.jpg")
    clock[0] += 0.5
    limiter.wait("https://example.org/b.jpg")
    limiter.wait("https://other.org/c.jpg")

    assert sleeps == [pytest.approx(1.0)]


def test_classify_url_blocks_watermarked_stock_domains() -> None:
    from tx2assets.fetch.classifier import DownloadKind, classify_url
    from tx2assets.schema import AssetType

    for url in (
        "https://www.dreamstime.com/stock-photo-trieste-image123",
        "https://www.shutterstock.com/image-photo/ocean-123.jpg",
        "https://media.gettyimages.com/photos/submarine",
    ):
        res = classify_url(url, source_type_hint=AssetType.IMAGE)
        assert res.kind is DownloadKind.UNSUPPORTED
        assert res.reason.startswith("blocked_stock_domain:")

    # Open archives remain unaffected.
    ok = classify_url(
        "https://commons.wikimedia.org/wiki/File:Trieste.jpg",
        source_type_hint=AssetType.IMAGE,
    )
    assert ok.kind is DownloadKind.IMAGE
