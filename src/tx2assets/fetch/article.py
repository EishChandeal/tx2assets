"""Article and forum-post text extractor using httpx, trafilatura, and optional Playwright.

Role: Fetch HTML pages, detect paywall/login/bot blocks cleanly, extract main
readable prose into Markdown via trafilatura, and save atomically as `.md`.
Inputs: Candidate article/forum URL, title label, `httpx.Client`, and fallback flag.
Outputs: `FetchOutcome` with relative `.md` filename + SHA-256, or `FailureReason`.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import httpx
import trafilatura

from tx2assets.fetch.atomic import (
    FileTooLargeError,
    build_safe_filename,
    write_text_atomically,
)
from tx2assets.fetch.result import FetchOutcome
from tx2assets.fetch.validators import classify_http_failure, classify_text_gate
from tx2assets.schema import AssetType, FailureReason

_MIN_ARTICLE_CHARS = 80
_MAX_HTML_BYTES = 10 * 1024 * 1024

PlaywrightRenderFn = Callable[[str, float], str | None]


def _render_with_playwright(url: str, timeout_s: float) -> str | None:
    """Optional headless Chromium render when `playwright` extra is installed."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=int(timeout_s * 1000))
                return page.content()
            finally:
                browser.close()
    except Exception:
        return None


def _extract_markdown(html: str, url: str) -> str:
    extracted = trafilatura.extract(
        html,
        url=url,
        output_format="markdown",
        include_links=False,
        include_comments=False,
    )
    return (extracted or "").strip()


def download_article(
    url: str,
    *,
    target_dir: Path,
    index: int,
    label: str,
    client: httpx.Client,
    user_agent: str,
    max_bytes: int,
    timeout_s: float = 30.0,
    enable_playwright_fallback: bool = False,
    playwright_renderer: PlaywrightRenderFn | None = None,
) -> FetchOutcome:
    """Fetch an HTML page, extract cleaned Markdown prose, and write atomically."""
    html_cap = min(max_bytes, _MAX_HTML_BYTES)

    try:
        with client.stream(
            "GET",
            url,
            headers={
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            },
        ) as response:
            if response.status_code >= 400:
                preview = response.read()[:8192].decode("utf-8", errors="replace")
                reason, note = classify_http_failure(
                    response.status_code,
                    preview,
                    headers=response.headers,
                )
                return FetchOutcome.fail(reason, note)

            content_type = response.headers.get("content-type", "").lower()
            if content_type and not any(
                tok in content_type for tok in ("text/html", "application/xhtml", "text/plain")
            ):
                return FetchOutcome.fail(
                    FailureReason.UNSUPPORTED,
                    f"unexpected_content_type:{content_type.split(';', 1)[0]}",
                )

            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes(chunk_size=16384):
                if not chunk:
                    continue
                total += len(chunk)
                if total > html_cap:
                    raise FileTooLargeError(f"HTML response exceeded {html_cap} byte cap.")
                chunks.append(chunk)

            encoding = response.encoding or "utf-8"
            html = b"".join(chunks).decode(encoding, errors="replace")

    except FileTooLargeError as exc:
        return FetchOutcome.fail(FailureReason.TOO_LARGE, str(exc))
    except httpx.TooManyRedirects:
        return FetchOutcome.fail(FailureReason.OTHER, "redirect_loop")
    except httpx.TimeoutException as exc:
        return FetchOutcome.fail(FailureReason.TIMEOUT, f"timeout: {exc}")
    except httpx.HTTPError as exc:
        return FetchOutcome.fail(FailureReason.OTHER, f"http_error: {exc}")

    markdown = _extract_markdown(html, url)

    # Check gate markers only when extracted content is short/empty so full articles
    # that happen to mention words like "paywall" or "captcha" are never falsely rejected.
    if len(markdown) < 400:
        gate = classify_text_gate(html)
        if gate is not None:
            return FetchOutcome.fail(gate[0], gate[1])

    # Only fall back to Playwright on 200 OK pages that look like empty JS shells.
    if len(markdown) < _MIN_ARTICLE_CHARS and enable_playwright_fallback:
        renderer = playwright_renderer or _render_with_playwright
        rendered_html = renderer(url, timeout_s)
        if rendered_html:
            rendered_gate = classify_text_gate(rendered_html)
            if rendered_gate is not None:
                return FetchOutcome.fail(rendered_gate[0], rendered_gate[1])
            markdown = _extract_markdown(rendered_html, url)

    if len(markdown) < _MIN_ARTICLE_CHARS:
        return FetchOutcome.fail(FailureReason.UNSUPPORTED, "js_required_or_empty_article")

    title_line = label.strip() or url
    document = f"# {title_line}\n\nSource: {url}\n\n{markdown}\n"
    filename = build_safe_filename(index, label, url, ".md")
    _, sha256_hex = write_text_atomically(target_dir / filename, document)
    return FetchOutcome.ok(file=filename, asset_type=AssetType.ARTICLE, sha256=sha256_hex)
