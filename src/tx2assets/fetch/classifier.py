"""URL classifier for Phase 3 fetching and downloading.

Role: Decide how each candidate URL should be downloaded (direct image, direct
media stream, platform video/audio via yt-dlp, NASA asset API, article/forum
HTML, or unsupported early-skip) using both URL structure and Phase 2 hints.
Inputs: Candidate URL string, optional `AssetType` hint, and blocked extensions.
Outputs: A `ClassifiedURL` describing `DownloadKind` and normalized `AssetType`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from urllib.parse import urlparse

from tx2assets.config import DEFAULT_BLOCKED_EXTENSIONS
from tx2assets.schema import AssetType

_VIDEO_PLATFORM_HOSTS: frozenset[str] = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
        "vimeo.com",
        "player.vimeo.com",
        "dailymotion.com",
        "www.dailymotion.com",
        "twitch.tv",
        "www.twitch.tv",
        "tiktok.com",
        "www.tiktok.com",
    }
)
_FORUM_HOSTS: frozenset[str] = frozenset(
    {
        "reddit.com",
        "www.reddit.com",
        "old.reddit.com",
        "facebook.com",
        "www.facebook.com",
        "m.facebook.com",
        "fb.com",
        "instagram.com",
        "www.instagram.com",
        "twitter.com",
        "www.twitter.com",
        "x.com",
        "www.x.com",
        "threads.net",
        "www.threads.net",
        "linkedin.com",
        "www.linkedin.com",
    }
)
# Watermarked commercial stock-preview sites pollute visual/article slots.
_WATERMARKED_STOCK_HOSTS: frozenset[str] = frozenset(
    {
        "dreamstime.com",
        "shutterstock.com",
        "gettyimages.com",
        "istockphoto.com",
        "alamy.com",
        "123rf.com",
        "depositphotos.com",
        "vecteezy.com",
        "stock.adobe.com",
    }
)
_IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
)
_VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".webm", ".mov", ".m4v", ".mkv", ".ogv"})
_AUDIO_EXTENSIONS: frozenset[str] = frozenset({".mp3", ".wav", ".m4a", ".ogg", ".flac", ".opus"})
_HTML_PAGE_EXTENSIONS: frozenset[str] = frozenset({".html", ".htm", ".php", ".asp", ".aspx"})


class DownloadKind(StrEnum):
    """Internal Phase 3 routing categories selecting which downloader runs."""

    IMAGE = "image"
    DIRECT_MEDIA = "direct_media"
    PLATFORM_MEDIA = "platform_media"
    NASA_DETAILS = "nasa_details"
    ARTICLE = "article"
    FORUM = "forum"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True)
class ClassifiedURL:
    """Classification output guiding Phase 3 downloaders and manifest AssetType."""

    url: str
    kind: DownloadKind
    asset_type: AssetType
    reason: str = ""


def _host_matches(host: str, known_hosts: frozenset[str]) -> bool:
    low = host.lower().strip()
    if low in known_hosts:
        return True
    return any(low.endswith(f".{domain}") for domain in known_hosts)


def _path_extension(path: str) -> str:
    if not path:
        return ""
    return PurePosixPath(path).suffix.lower()


def classify_url(
    url: str,
    *,
    source_type_hint: AssetType | None = None,
    blocked_extensions: Sequence[str] = DEFAULT_BLOCKED_EXTENSIONS,
) -> ClassifiedURL:
    """Classify a candidate URL into a Phase 3 downloader route and `AssetType`."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    ext = _path_extension(path)

    if scheme not in ("http", "https") or not host:
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.UNSUPPORTED,
            asset_type=AssetType.OTHER,
            reason="unsupported_scheme_or_host",
        )

    blocked_set = {item.lower() for item in blocked_extensions}
    if ext and ext in blocked_set:
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.UNSUPPORTED,
            asset_type=AssetType.OTHER,
            reason=f"blocked_extension:{ext}",
        )

    if _host_matches(host, _WATERMARKED_STOCK_HOSTS):
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.UNSUPPORTED,
            asset_type=AssetType.OTHER,
            reason=f"blocked_stock_domain:{host}",
        )

    # Override web-search hints (e.g. Tavily marking YouTube URLs as article).
    if _host_matches(host, _VIDEO_PLATFORM_HOSTS):
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.PLATFORM_MEDIA,
            asset_type=AssetType.VIDEO,
        )

    if host == "images.nasa.gov" and "/details/" in path.lower():
        target_type = (
            source_type_hint
            if source_type_hint in (AssetType.VIDEO, AssetType.AUDIO)
            else AssetType.VIDEO
        )
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.NASA_DETAILS,
            asset_type=target_type,
        )

    # Archive.org /details/ pages can be either videos/audio or scanned text documents.
    if host in ("archive.org", "www.archive.org") and "/details/" in path.lower():
        if source_type_hint in (AssetType.VIDEO, AssetType.AUDIO):
            return ClassifiedURL(
                url=cleaned,
                kind=DownloadKind.PLATFORM_MEDIA,
                asset_type=source_type_hint,
            )
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.ARTICLE,
            asset_type=AssetType.ARTICLE,
        )

    if ext in _IMAGE_EXTENSIONS:
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.IMAGE,
            asset_type=AssetType.IMAGE,
        )

    if ext in _VIDEO_EXTENSIONS:
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.DIRECT_MEDIA,
            asset_type=AssetType.VIDEO,
        )

    if ext in _AUDIO_EXTENSIONS:
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.DIRECT_MEDIA,
            asset_type=AssetType.AUDIO,
        )

    if _host_matches(host, _FORUM_HOSTS):
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.FORUM,
            asset_type=AssetType.ARTICLE,
        )

    # Extensionless image CDN links flagged as image by Phase 2 still go through magic-byte checks.
    if source_type_hint is AssetType.IMAGE and ext not in _HTML_PAGE_EXTENSIONS:
        return ClassifiedURL(
            url=cleaned,
            kind=DownloadKind.IMAGE,
            asset_type=AssetType.IMAGE,
        )

    return ClassifiedURL(
        url=cleaned,
        kind=DownloadKind.ARTICLE,
        asset_type=AssetType.ARTICLE,
    )
