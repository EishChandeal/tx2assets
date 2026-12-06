"""Streaming httpx downloader for direct images, videos, and audio files.

Role: Download direct media URLs with streaming size limits, redirect-loop
protection, magic-byte image validation, and atomic disk writes.
Inputs: Candidate URL, expected `AssetType`, destination directory, and `httpx.Client`.
Outputs: `FetchOutcome` (with relative filename + SHA-256 on success, or `FailureReason`).
"""

from __future__ import annotations

import mimetypes
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

import httpx

from tx2assets.config import DEFAULT_ALLOWED_IMAGE_EXTENSIONS
from tx2assets.fetch.atomic import FileTooLargeError, build_safe_filename, write_bytes_atomically
from tx2assets.fetch.result import FetchOutcome
from tx2assets.fetch.validators import (
    classify_http_failure,
    classify_text_gate,
    looks_like_html,
    sniff_image_extension,
)
from tx2assets.schema import AssetType, FailureReason

_DEFAULT_EXT_BY_TYPE: dict[AssetType, str] = {
    AssetType.IMAGE: ".jpg",
    AssetType.VIDEO: ".mp4",
    AssetType.AUDIO: ".mp3",
}


def _guess_media_extension(url: str, content_type: str, asset_type: AssetType) -> str:
    ext = PurePosixPath(urlparse(url).path).suffix.lower()
    if ext:
        return ext
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime:
        guessed = mimetypes.guess_extension(mime)
        if guessed:
            return guessed.lower()
    return _DEFAULT_EXT_BY_TYPE.get(asset_type, ".bin")


def download_binary_asset(
    url: str,
    *,
    asset_type: AssetType,
    target_dir: Path,
    index: int,
    label: str,
    client: httpx.Client,
    user_agent: str,
    max_bytes: int,
    allowed_image_extensions: Sequence[str] = DEFAULT_ALLOWED_IMAGE_EXTENSIONS,
) -> FetchOutcome:
    """Stream a direct image, video, or audio URL to disk with integrity validation."""
    try:
        with client.stream(
            "GET",
            url,
            headers={"User-Agent": user_agent},
        ) as response:
            if response.status_code >= 400:
                preview = response.read()[:8192].decode("utf-8", errors="replace")
                reason, note = classify_http_failure(
                    response.status_code,
                    preview,
                    headers=response.headers,
                )
                return FetchOutcome.fail(reason, note)

            content_length = response.headers.get("content-length")
            if content_length:
                try:
                    if int(content_length) > max_bytes:
                        return FetchOutcome.fail(
                            FailureReason.TOO_LARGE,
                            f"Content-Length {content_length} exceeds {max_bytes} bytes",
                        )
                except ValueError:
                    pass

            content_type = response.headers.get("content-type", "")
            byte_iter = response.iter_bytes(chunk_size=16384)
            first_chunk = b""
            for chunk in byte_iter:
                if chunk:
                    first_chunk = chunk
                    break

            if not first_chunk:
                return FetchOutcome.fail(FailureReason.OTHER, "empty_response_body")

            # Catch fake .jpg/.mp4 URLs that actually return HTML paywall or 404 pages.
            if looks_like_html(first_chunk, content_type):
                tail = b"".join(
                    [first_chunk, *(c for _, c in zip(range(2), byte_iter, strict=False))]
                )
                gate = classify_text_gate(tail.decode("utf-8", errors="replace"))
                if gate is not None:
                    return FetchOutcome.fail(gate[0], gate[1])
                return FetchOutcome.fail(
                    FailureReason.UNSUPPORTED,
                    f"received_html_instead_of_{asset_type.value}",
                )

            if asset_type is AssetType.IMAGE:
                sniffed_ext = sniff_image_extension(first_chunk)
                if sniffed_ext is None:
                    return FetchOutcome.fail(
                        FailureReason.UNSUPPORTED,
                        "invalid_image_magic_bytes",
                    )
                allowed_set = {ext.lower() for ext in allowed_image_extensions}
                if allowed_set and sniffed_ext not in allowed_set:
                    return FetchOutcome.fail(
                        FailureReason.UNSUPPORTED,
                        f"disallowed_image_format:{sniffed_ext}",
                    )
                extension = sniffed_ext
            else:
                extension = _guess_media_extension(url, content_type, asset_type)

            filename = build_safe_filename(index, label, url, extension)
            target_path = target_dir / filename

            def _all_chunks():
                yield first_chunk
                yield from byte_iter

            _, sha256_hex = write_bytes_atomically(
                target_path,
                _all_chunks(),
                max_bytes=max_bytes,
            )
            return FetchOutcome.ok(file=filename, asset_type=asset_type, sha256=sha256_hex)

    except FileTooLargeError as exc:
        return FetchOutcome.fail(FailureReason.TOO_LARGE, str(exc))
    except httpx.TooManyRedirects:
        return FetchOutcome.fail(FailureReason.OTHER, "redirect_loop")
    except httpx.TimeoutException as exc:
        return FetchOutcome.fail(FailureReason.TIMEOUT, f"timeout: {exc}")
    except httpx.HTTPError as exc:
        return FetchOutcome.fail(FailureReason.OTHER, f"http_error: {exc}")
