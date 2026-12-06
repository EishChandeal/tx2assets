"""Local mock HTTP server integration tests for Phase 3 downloaders."""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from tx2assets.fetch.article import download_article
from tx2assets.fetch.image import download_binary_asset
from tx2assets.fetch.robots import RobotsChecker
from tx2assets.schema import AssetType, FailureReason

# Minimal valid 1x1 PNG header + IDAT/IEND payload.
_VALID_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)

_GOOD_ARTICLE_HTML = """<!DOCTYPE html>
<html>
<head><title>Trieste Descent 1960</title></head>
<body>
  <article>
    <h1>Trieste Descent 1960</h1>
    <p>On January 23, 1960, Jacques Piccard and U.S. Navy Lt. Don Walsh climbed inside the
    bathyscaphe Trieste off the coast of Guam and descended into the Challenger Deep.</p>
    <p>They reached a depth of nearly eleven kilometers in the Mariana Trench, proving that
    complex life could survive under extreme deep-ocean pressure.</p>
  </article>
</body>
</html>
"""


class _MockMediaHandler(BaseHTTPRequestHandler):
    def log_message(self, _format: str, *_args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/robots.txt":
            body = b"User-agent: *\nDisallow: /private/\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/good.png":
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(_VALID_PNG)))
            self.end_headers()
            self.wfile.write(_VALID_PNG)
            return

        if self.path == "/fake.jpg":
            body = b"<!DOCTYPE html><html><body>Not actually a jpg</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/missing.jpg":
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not found")
            return

        if self.path == "/slow.jpg":
            time.sleep(0.8)
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(_VALID_PNG)
            except OSError:
                pass
            return

        if self.path == "/huge.jpg":
            payload = _VALID_PNG + (b"A" * 4096)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(payload)
            return

        if self.path == "/loop":
            self.send_response(302)
            self.send_header("Location", "/loop")
            self.end_headers()
            return

        if self.path == "/paywall.html":
            body = (
                b"<html><body><p>Please subscribe to continue reading this article.</p>"
                b"</body></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/article.html":
            body = _GOOD_ARTICLE_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/js_shell.html":
            body = b"<html><body><div id='root'></div></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_response(404)
        self.end_headers()


@pytest.fixture()
def mock_server_url() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockMediaHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()


def test_local_mock_server_image_and_failure_buckets(mock_server_url: str, tmp_path: Path) -> None:
    target_dir = tmp_path / "t_01"
    with httpx.Client(timeout=0.35, follow_redirects=True, max_redirects=3) as client:
        good = download_binary_asset(
            f"{mock_server_url}/good.png",
            asset_type=AssetType.IMAGE,
            target_dir=target_dir,
            index=1,
            label="trieste",
            client=client,
            user_agent="tx2assets-test",
            max_bytes=1024 * 1024,
        )
        assert good.success is True
        assert good.file is not None
        assert (target_dir / good.file).read_bytes() == _VALID_PNG

        fake_jpg = download_binary_asset(
            f"{mock_server_url}/fake.jpg",
            asset_type=AssetType.IMAGE,
            target_dir=target_dir,
            index=2,
            label="fake",
            client=client,
            user_agent="tx2assets-test",
            max_bytes=1024 * 1024,
        )
        assert fake_jpg.success is False
        assert fake_jpg.failure_reason is FailureReason.UNSUPPORTED

        missing = download_binary_asset(
            f"{mock_server_url}/missing.jpg",
            asset_type=AssetType.IMAGE,
            target_dir=target_dir,
            index=3,
            label="missing",
            client=client,
            user_agent="tx2assets-test",
            max_bytes=1024 * 1024,
        )
        assert missing.failure_reason is FailureReason.NOT_FOUND

        slow = download_binary_asset(
            f"{mock_server_url}/slow.jpg",
            asset_type=AssetType.IMAGE,
            target_dir=target_dir,
            index=4,
            label="slow",
            client=client,
            user_agent="tx2assets-test",
            max_bytes=1024 * 1024,
        )
        assert slow.failure_reason is FailureReason.TIMEOUT

        huge = download_binary_asset(
            f"{mock_server_url}/huge.jpg",
            asset_type=AssetType.IMAGE,
            target_dir=target_dir,
            index=5,
            label="huge",
            client=client,
            user_agent="tx2assets-test",
            max_bytes=512,
        )
        assert huge.failure_reason is FailureReason.TOO_LARGE

        loop = download_binary_asset(
            f"{mock_server_url}/loop",
            asset_type=AssetType.IMAGE,
            target_dir=target_dir,
            index=6,
            label="loop",
            client=client,
            user_agent="tx2assets-test",
            max_bytes=1024 * 1024,
        )
        assert loop.failure_reason is FailureReason.OTHER
        assert loop.failure_note == "redirect_loop"

        assert list(target_dir.glob("*.tmp")) == []


def test_local_mock_server_articles_paywall_robots_and_playwright_fallback(
    mock_server_url: str, tmp_path: Path
) -> None:
    target_dir = tmp_path / "t_02"
    with httpx.Client(timeout=2.0, follow_redirects=True, max_redirects=3) as client:
        robots = RobotsChecker(client=client, user_agent="tx2assets")
        assert robots.is_allowed(f"{mock_server_url}/private/secret.html") is False
        assert robots.is_allowed(f"{mock_server_url}/article.html") is True

        article = download_article(
            f"{mock_server_url}/article.html",
            target_dir=target_dir,
            index=1,
            label="Trieste Descent 1960",
            client=client,
            user_agent="tx2assets",
            max_bytes=1024 * 1024,
        )
        assert article.success is True
        assert article.file is not None
        md_text = (target_dir / article.file).read_text(encoding="utf-8")
        assert "Jacques Piccard" in md_text
        assert f"Source: {mock_server_url}/article.html" in md_text

        paywall = download_article(
            f"{mock_server_url}/paywall.html",
            target_dir=target_dir,
            index=2,
            label="Paywalled",
            client=client,
            user_agent="tx2assets",
            max_bytes=1024 * 1024,
        )
        assert paywall.success is False
        assert paywall.failure_reason is FailureReason.PAYWALL

        js_no_fallback = download_article(
            f"{mock_server_url}/js_shell.html",
            target_dir=target_dir,
            index=3,
            label="JS Shell",
            client=client,
            user_agent="tx2assets",
            max_bytes=1024 * 1024,
            enable_playwright_fallback=False,
        )
        assert js_no_fallback.failure_reason is FailureReason.UNSUPPORTED

        js_with_fallback = download_article(
            f"{mock_server_url}/js_shell.html",
            target_dir=target_dir,
            index=4,
            label="JS Rendered",
            client=client,
            user_agent="tx2assets",
            max_bytes=1024 * 1024,
            enable_playwright_fallback=True,
            playwright_renderer=lambda _u, _t: _GOOD_ARTICLE_HTML,
        )
        assert js_with_fallback.success is True


def test_long_article_mentioning_captcha_is_not_falsely_blocked(tmp_path: Path) -> None:
    long_html = (
        "<html><head><script>var cfg='captcha';</script></head><body><article>"
        "<h1>Bathyscaphe Trieste</h1>"
        + ("<p>On January 23, 1960, Piccard and Walsh descended into Challenger Deep. </p>" * 12)
        + "</article></body></html>"
    )
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, headers={"content-type": "text/html"}, text=long_html)
        )
    )
    res = download_article(
        "https://en.wikipedia.org/wiki/Trieste",
        target_dir=tmp_path / "t_01",
        index=1,
        label="Trieste",
        client=client,
        user_agent="tx2assets",
        max_bytes=1024 * 1024,
    )
    assert res.success is True
