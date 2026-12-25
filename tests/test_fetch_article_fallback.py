"""Tests for graceful Playwright fallback degradation when browser extra is missing."""

from __future__ import annotations

import builtins
from pathlib import Path

import httpx

from tx2assets.fetch.article import _render_with_playwright, download_article
from tx2assets.schema import FailureReason


def test_render_with_playwright_returns_none_when_package_missing(monkeypatch) -> None:
    real_import = builtins.__import__

    def _blocked_import(name, *args, **kwargs):
        if name.startswith("playwright"):
            raise ImportError("playwright not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked_import)
    assert _render_with_playwright("https://example.org/js-only", timeout_s=5.0) is None


def test_download_article_handles_js_shell_when_playwright_unavailable(
    tmp_path: Path, monkeypatch
) -> None:
    real_import = builtins.__import__

    def _blocked_import(name, *args, **kwargs):
        if name.startswith("playwright"):
            raise ImportError("playwright not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked_import)

    js_shell = "<html><body><div id='root'></div><script>boot();</script></body></html>"

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "text/html"}, text=js_shell)

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        outcome = download_article(
            "https://example.org/js-only",
            target_dir=tmp_path,
            index=1,
            label="js-only",
            client=client,
            user_agent="tx2assets-test",
            max_bytes=1024 * 1024,
            enable_playwright_fallback=True,
        )

    assert not outcome.success
    assert outcome.failure_reason is FailureReason.UNSUPPORTED
