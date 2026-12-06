"""Unit tests for Phase 3 URL classifier across 50+ mixed real-world URLs."""

from __future__ import annotations

import pytest

from tx2assets.fetch.classifier import DownloadKind, classify_url
from tx2assets.schema import AssetType


@pytest.mark.parametrize(
    ("url", "hint", "expected_kind", "expected_type"),
    [
        # Video platforms (including overrides of Tavily's article hint)
        (
            "https://www.youtube.com/watch?v=ROf5H-Lhj80",
            AssetType.ARTICLE,
            DownloadKind.PLATFORM_MEDIA,
            AssetType.VIDEO,
        ),
        ("https://youtu.be/dQw4w9WgXcQ", None, DownloadKind.PLATFORM_MEDIA, AssetType.VIDEO),
        (
            "https://m.youtube.com/watch?v=abc123",
            None,
            DownloadKind.PLATFORM_MEDIA,
            AssetType.VIDEO,
        ),
        (
            "https://music.youtube.com/watch?v=xyz",
            None,
            DownloadKind.PLATFORM_MEDIA,
            AssetType.VIDEO,
        ),
        ("https://vimeo.com/123456789", None, DownloadKind.PLATFORM_MEDIA, AssetType.VIDEO),
        (
            "https://player.vimeo.com/video/12345",
            None,
            DownloadKind.PLATFORM_MEDIA,
            AssetType.VIDEO,
        ),
        (
            "https://www.dailymotion.com/video/x7tgad0",
            None,
            DownloadKind.PLATFORM_MEDIA,
            AssetType.VIDEO,
        ),
        ("https://www.twitch.tv/videos/123456", None, DownloadKind.PLATFORM_MEDIA, AssetType.VIDEO),
        (
            "https://www.tiktok.com/@user/video/123",
            None,
            DownloadKind.PLATFORM_MEDIA,
            AssetType.VIDEO,
        ),
        # NASA details (dedicated asset API route)
        (
            "https://images.nasa.gov/details/JPL_2020_Ocean_Clip",
            AssetType.VIDEO,
            DownloadKind.NASA_DETAILS,
            AssetType.VIDEO,
        ),
        (
            "https://images.nasa.gov/details/Apollo_Audio_01",
            AssetType.AUDIO,
            DownloadKind.NASA_DETAILS,
            AssetType.AUDIO,
        ),
        # Archive.org /details/ hint-aware routing
        (
            "https://archive.org/details/trieste-dive-1960",
            AssetType.VIDEO,
            DownloadKind.PLATFORM_MEDIA,
            AssetType.VIDEO,
        ),
        (
            "https://archive.org/details/apollo-audio-reel",
            AssetType.AUDIO,
            DownloadKind.PLATFORM_MEDIA,
            AssetType.AUDIO,
        ),
        (
            "https://archive.org/details/cia-readingroom-document",
            AssetType.ARTICLE,
            DownloadKind.ARTICLE,
            AssetType.ARTICLE,
        ),
        (
            "https://www.archive.org/details/some-book",
            None,
            DownloadKind.ARTICLE,
            AssetType.ARTICLE,
        ),
        # Direct images
        (
            "https://upload.wikimedia.org/wikipedia/commons/a/ab/Trieste.jpg",
            None,
            DownloadKind.IMAGE,
            AssetType.IMAGE,
        ),
        (
            "https://upload.wikimedia.org/wikipedia/commons/a/ab/Trieste.JPG",
            None,
            DownloadKind.IMAGE,
            AssetType.IMAGE,
        ),
        ("https://example.org/photo.jpeg?width=1200", None, DownloadKind.IMAGE, AssetType.IMAGE),
        ("https://example.org/diagram.png", None, DownloadKind.IMAGE, AssetType.IMAGE),
        ("https://example.org/frame.webp", None, DownloadKind.IMAGE, AssetType.IMAGE),
        ("https://example.org/anim.gif", None, DownloadKind.IMAGE, AssetType.IMAGE),
        ("https://example.org/scan.bmp", None, DownloadKind.IMAGE, AssetType.IMAGE),
        ("https://example.org/archive.tif", None, DownloadKind.IMAGE, AssetType.IMAGE),
        (
            "https://pixabay.com/get/g37adf75_1280.png",
            AssetType.IMAGE,
            DownloadKind.IMAGE,
            AssetType.IMAGE,
        ),
        (
            "https://cdn.example.org/image-render?id=42",
            AssetType.IMAGE,
            DownloadKind.IMAGE,
            AssetType.IMAGE,
        ),
        (
            "https://images-assets.nasa.gov/image/GSFC_01/GSFC_01~thumb.jpg",
            AssetType.IMAGE,
            DownloadKind.IMAGE,
            AssetType.IMAGE,
        ),
        # Direct video & audio streams
        (
            "https://cdn.pixabay.com/video/2016/04/16/2818-163160472_medium.mp4",
            AssetType.VIDEO,
            DownloadKind.DIRECT_MEDIA,
            AssetType.VIDEO,
        ),
        ("https://example.org/clip.webm", None, DownloadKind.DIRECT_MEDIA, AssetType.VIDEO),
        ("https://example.org/clip.mov", None, DownloadKind.DIRECT_MEDIA, AssetType.VIDEO),
        ("https://example.org/clip.m4v", None, DownloadKind.DIRECT_MEDIA, AssetType.VIDEO),
        ("https://example.org/clip.mkv", None, DownloadKind.DIRECT_MEDIA, AssetType.VIDEO),
        ("https://example.org/audio.mp3", None, DownloadKind.DIRECT_MEDIA, AssetType.AUDIO),
        ("https://example.org/audio.wav", None, DownloadKind.DIRECT_MEDIA, AssetType.AUDIO),
        ("https://example.org/audio.m4a", None, DownloadKind.DIRECT_MEDIA, AssetType.AUDIO),
        ("https://example.org/audio.ogg", None, DownloadKind.DIRECT_MEDIA, AssetType.AUDIO),
        ("https://example.org/audio.flac", None, DownloadKind.DIRECT_MEDIA, AssetType.AUDIO),
        # Forum & social URLs
        (
            "https://www.reddit.com/r/HistoryPorn/comments/10jlvhj/trieste",
            AssetType.ARTICLE,
            DownloadKind.FORUM,
            AssetType.ARTICLE,
        ),
        (
            "https://old.reddit.com/r/space/comments/abc/apollo",
            None,
            DownloadKind.FORUM,
            AssetType.ARTICLE,
        ),
        (
            "https://www.facebook.com/fbhistorypage/posts/122268",
            None,
            DownloadKind.FORUM,
            AssetType.ARTICLE,
        ),
        ("https://www.instagram.com/p/Dfn08WdGeH7", None, DownloadKind.FORUM, AssetType.ARTICLE),
        ("https://x.com/nasa/status/12345", None, DownloadKind.FORUM, AssetType.ARTICLE),
        ("https://twitter.com/nasa/status/12345", None, DownloadKind.FORUM, AssetType.ARTICLE),
        ("https://www.linkedin.com/posts/someone_123", None, DownloadKind.FORUM, AssetType.ARTICLE),
        # Articles
        (
            "https://en.wikipedia.org/wiki/Trieste_(bathyscaphe)",
            AssetType.ARTICLE,
            DownloadKind.ARTICLE,
            AssetType.ARTICLE,
        ),
        (
            "https://www.britannica.com/science/Mariana-Trench",
            None,
            DownloadKind.ARTICLE,
            AssetType.ARTICLE,
        ),
        (
            "https://example.com/news/post.html",
            AssetType.IMAGE,
            DownloadKind.ARTICLE,
            AssetType.ARTICLE,
        ),
        ("https://example.com/story/index.php?id=9", None, DownloadKind.ARTICLE, AssetType.ARTICLE),
        # Blocked / unsupported URLs
        (
            "https://upload.wikimedia.org/wikipedia/commons/3/3c/1982_Census.pdf",
            AssetType.OTHER,
            DownloadKind.UNSUPPORTED,
            AssetType.OTHER,
        ),
        (
            "https://upload.wikimedia.org/wikipedia/commons/2/2b/Harmonies.djvu",
            AssetType.OTHER,
            DownloadKind.UNSUPPORTED,
            AssetType.OTHER,
        ),
        ("https://example.org/bundle.zip", None, DownloadKind.UNSUPPORTED, AssetType.OTHER),
        ("https://example.org/installer.exe", None, DownloadKind.UNSUPPORTED, AssetType.OTHER),
        ("mailto:editor@example.org", None, DownloadKind.UNSUPPORTED, AssetType.OTHER),
        ("ftp://files.example.org/image.jpg", None, DownloadKind.UNSUPPORTED, AssetType.OTHER),
    ],
)
def test_classify_url_50_plus_mixed_urls(
    url: str,
    hint: AssetType | None,
    expected_kind: DownloadKind,
    expected_type: AssetType,
) -> None:
    classified = classify_url(url, source_type_hint=hint)
    assert classified.kind is expected_kind
    assert classified.asset_type is expected_type
