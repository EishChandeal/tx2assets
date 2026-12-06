"""Unit tests for NASA Asset API resolution and isolated yt-dlp media downloading."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
import yt_dlp

from tx2assets.fetch.media import YtDlpMediaDownloader, download_nasa_details
from tx2assets.schema import AssetType, FailureReason


def test_download_nasa_details_resolves_medium_mp4_and_streams(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/asset/JPL_CLIP_01"):
            return httpx.Response(
                200,
                json={
                    "collection": {
                        "items": [
                            {"href": "https://images-assets.nasa.gov/video/JPL/clip~orig.mp4"},
                            {"href": "https://images-assets.nasa.gov/video/JPL/clip~medium.mp4"},
                        ]
                    }
                },
            )
        if request.url.path.endswith("clip~medium.mp4"):
            return httpx.Response(
                200,
                headers={"content-type": "video/mp4"},
                content=b"\x00\x00\x00\x18ftypmp42FAKEVIDEO",
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    outcome = download_nasa_details(
        "https://images.nasa.gov/details/JPL_CLIP_01",
        asset_type=AssetType.VIDEO,
        target_dir=tmp_path / "t_01",
        index=1,
        label="JPL Ocean Clip",
        client=client,
        user_agent="tx2assets",
        max_bytes=1024 * 1024,
    )

    assert outcome.success is True
    assert outcome.file is not None
    assert outcome.file.endswith(".mp4")
    assert (tmp_path / "t_01" / outcome.file).is_file()


def test_ytdlp_downloader_isolates_staging_dir_and_moves_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target_dir = tmp_path / "t_01"

    class _FakeYDL:
        def __init__(self, opts: dict[str, Any]) -> None:
            self.opts = opts

        def __enter__(self) -> _FakeYDL:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
            assert download is False
            return {"duration": 120, "filesize_approx": 5000}

        def download(self, _urls: list[str]) -> int:
            outtmpl = Path(self.opts["outtmpl"])
            staging = outtmpl.parent
            (staging / "media.mp4").write_bytes(b"MP4DATA")
            (staging / "media.mp4.part").write_bytes(b"LEFTOVERPART")
            return 0

    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    downloader = YtDlpMediaDownloader(max_duration_s=600, max_bytes=1024 * 1024)

    outcome = downloader.download(
        "https://www.youtube.com/watch?v=abc123",
        asset_type=AssetType.VIDEO,
        target_dir=target_dir,
        index=1,
        label="Trieste Clip",
    )

    assert outcome.success is True
    assert outcome.file is not None
    assert (target_dir / outcome.file).read_bytes() == b"MP4DATA"
    # Staging directory and .part files must be cleaned up.
    assert list(target_dir.glob(".tmp_ytdlp_*")) == []
    assert list(target_dir.glob("*.part")) == []


def test_ytdlp_downloader_enforces_duration_cap_before_downloading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    download_called = False

    class _LongYDL:
        def __init__(self, _opts: dict[str, Any]) -> None:
            pass

        def __enter__(self) -> _LongYDL:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
            return {"duration": 3600}

        def download(self, _urls: list[str]) -> int:
            nonlocal download_called
            download_called = True
            return 0

    monkeypatch.setattr(yt_dlp, "YoutubeDL", _LongYDL)
    downloader = YtDlpMediaDownloader(max_duration_s=600)

    outcome = downloader.download(
        "https://www.youtube.com/watch?v=long",
        asset_type=AssetType.VIDEO,
        target_dir=tmp_path / "t_01",
        index=1,
        label="Long Doc",
    )

    assert outcome.success is False
    assert outcome.failure_reason is FailureReason.TOO_LARGE
    assert download_called is False
    assert list((tmp_path / "t_01").glob(".tmp_ytdlp_*")) == []


def test_ytdlp_downloader_maps_geo_and_login_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _ErrYDL:
        def __init__(self, msg: str) -> None:
            self.msg = msg

        def __enter__(self) -> _ErrYDL:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
            raise yt_dlp.utils.DownloadError(self.msg)

    monkeypatch.setattr(
        yt_dlp,
        "YoutubeDL",
        lambda _o: _ErrYDL("ERROR: Video is not available in your country"),
    )
    dl = YtDlpMediaDownloader()
    res1 = dl.download(
        "https://youtu.be/geo", asset_type=AssetType.VIDEO, target_dir=tmp_path, index=1, label="g"
    )
    assert res1.failure_reason is FailureReason.GEO_BLOCKED

    monkeypatch.setattr(
        yt_dlp,
        "YoutubeDL",
        lambda _o: _ErrYDL("ERROR: Sign in to confirm your age"),
    )
    res2 = dl.download(
        "https://youtu.be/age", asset_type=AssetType.VIDEO, target_dir=tmp_path, index=2, label="a"
    )
    assert res2.failure_reason is FailureReason.LOGIN_REQUIRED
