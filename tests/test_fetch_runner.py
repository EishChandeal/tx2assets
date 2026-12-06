"""Tests for Phase 3 fetch runner, diversity scheduling, checkpointing, and resumability."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from tx2assets.config import load_config
from tx2assets.fetch.result import FetchOutcome
from tx2assets.fetch.robots import DomainRateLimiter, RobotsChecker
from tx2assets.fetch.runner import FetchStageError, run_fetch, schedule_diverse_candidates
from tx2assets.schema import AssetType, Entities, FailureReason, Manifest, Segment
from tx2assets.search.base import SearchResult
from tx2assets.search.runner import ProjectSearchResults, SegmentSearchResults

_VALID_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)

_ARTICLE_HTML = (
    "<html><body><article><h1>History</h1>"
    "<p>Jacques Piccard and Lt. Don Walsh descended to the Challenger Deep in 1960 "
    "inside the bathyscaphe Trieste off the coast of Guam, proving vertebrate life "
    "could endure extreme ocean floor pressure.</p>"
    "</article></body></html>"
)


class _FakeMediaDownloader:
    def __init__(self, *, fail_urls: set[str] | None = None) -> None:
        self.calls: list[str] = []
        self.fail_urls = fail_urls or set()

    def download(
        self,
        url: str,
        *,
        asset_type: AssetType,
        target_dir: Path,
        index: int,
        label: str,
    ) -> FetchOutcome:
        self.calls.append(url)
        if url in self.fail_urls:
            return FetchOutcome.fail(FailureReason.GEO_BLOCKED, "blocked_by_region")
        target_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{index:02d}_{label[:10].lower().replace(' ', '_')}.mp4"
        (target_dir / fname).write_bytes(b"FAKE_MP4")
        return FetchOutcome.ok(file=fname, asset_type=asset_type, sha256="a" * 64)


def _setup_project(root: Path, project: str = "demo") -> tuple[Path, Path]:
    proj_dir = root / project
    manifest = Manifest(
        project=project,
        root=root.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Trieste near Guam.",
                skip=False,
                entities=Entities(places=["Guam"]),
                queries=["Trieste Guam"],
                asset_location=(proj_dir / "t_01").as_posix(),
            ),
            Segment(
                id="t_02",
                text="Pause and think.",
                skip=True,
                asset_location=None,
            ),
        ],
    )
    candidates = ProjectSearchResults(
        project=project,
        segments=[
            SegmentSearchResults(
                segment_id="t_01",
                queries=["Trieste Guam"],
                results=[
                    SearchResult(
                        url="https://www.youtube.com/watch?v=vid1",
                        title="Video 1",
                        source_type=AssetType.ARTICLE,  # classifier must override to VIDEO
                        provider="tavily",
                        query="Trieste Guam",
                    ),
                    SearchResult(
                        url="https://www.facebook.com/page/post/1",
                        title="Social post",
                        source_type=AssetType.ARTICLE,
                        provider="tavily",
                        query="Trieste Guam",
                    ),
                    SearchResult(
                        url="https://commons.wikimedia.org/wiki/scan.pdf",
                        title="Noisy PDF",
                        source_type=AssetType.OTHER,
                        provider="wikimedia",
                        query="Trieste Guam",
                    ),
                    SearchResult(
                        url="https://images.example.org/photo.png",
                        title="Trieste Photo",
                        source_type=AssetType.IMAGE,
                        provider="wikimedia",
                        query="Trieste Guam",
                    ),
                    SearchResult(
                        url="https://news.example.org/story",
                        title="Trieste Story",
                        source_type=AssetType.ARTICLE,
                        provider="tavily",
                        query="Trieste Guam",
                    ),
                    SearchResult(
                        url="https://paywall.example.org/story",
                        title="Locked Story",
                        source_type=AssetType.ARTICLE,
                        provider="tavily",
                        query="Trieste Guam",
                    ),
                ],
            )
        ],
    )
    m_path = manifest.save(proj_dir / "manifest.json")
    sr_path = candidates.save(proj_dir / "search_results.json")
    return m_path, sr_path


def test_schedule_diverse_candidates_interleaves_types_and_defers_forums() -> None:
    items = [
        SearchResult(
            url="https://www.facebook.com/p/1",
            title="FB",
            source_type=AssetType.ARTICLE,
            provider="tavily",
            query="q",
        ),
        SearchResult(
            url="https://www.youtube.com/watch?v=1",
            title="YT1",
            source_type=AssetType.VIDEO,
            provider="youtube",
            query="q",
        ),
        SearchResult(
            url="https://www.youtube.com/watch?v=2",
            title="YT2",
            source_type=AssetType.VIDEO,
            provider="youtube",
            query="q",
        ),
        SearchResult(
            url="https://img.example.org/a.jpg",
            title="Img1",
            source_type=AssetType.IMAGE,
            provider="wikimedia",
            query="q",
        ),
        SearchResult(
            url="https://news.example.org/a",
            title="Art1",
            source_type=AssetType.ARTICLE,
            provider="tavily",
            query="q",
        ),
    ]

    ordered = schedule_diverse_candidates(items, blocked_extensions=[".pdf"])
    urls = [item.url for item, _ in ordered]

    # Round-robin puts image, first video, article ahead of second video and Facebook forum tail.
    assert urls[:3] == [
        "https://img.example.org/a.jpg",
        "https://www.youtube.com/watch?v=1",
        "https://news.example.org/a",
    ]
    assert urls[-1] == "https://www.facebook.com/p/1"


def test_run_fetch_end_to_end_and_resumability(tmp_path: Path) -> None:
    root = tmp_path / "my projects (win)"
    cfg = load_config(root_dir_override=root, project_name_override="trieste").model_copy(
        update={"domain_min_delay_s": 0.0}
    )
    m_path, sr_path = _setup_project(root, "trieste")

    seen_requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if request.url.host == "images.example.org":
            return httpx.Response(200, headers={"content-type": "image/png"}, content=_VALID_PNG)
        if request.url.host == "news.example.org":
            return httpx.Response(200, headers={"content-type": "text/html"}, text=_ARTICLE_HTML)
        if request.url.host == "paywall.example.org":
            return httpx.Response(402, text="Subscription required")
        if request.url.host == "www.facebook.com":
            return httpx.Response(403, text="Log in to continue")
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    media_dl = _FakeMediaDownloader()

    first = run_fetch(
        m_path,
        sr_path,
        cfg,
        http_client=client,
        media_downloader=media_dl,
        robots_checker=RobotsChecker(client=client, enabled=True),
        domain_limiter=DomainRateLimiter(min_delay_s=0.0),
    )

    assert first.fetched_segments == 1
    assert first.skipped_segments == 1
    assert first.downloaded_count == 3  # PNG image + YT video + article markdown
    assert first.unscraped_count == 3  # PDF unsupported + paywall 402 + facebook login_required
    assert not (cfg.project_dir / "t_02").exists()

    saved = Manifest.load(m_path)
    seg1 = saved.segments[0]
    assert len(seg1.assets) == 3
    for asset in seg1.assets:
        assert (cfg.project_dir / "t_01" / asset.file).is_file()
        assert asset.license == "unknown"
    reasons = {item.reason for item in seg1.unscraped}
    assert reasons == {
        FailureReason.UNSUPPORTED,
        FailureReason.PAYWALL,
        FailureReason.LOGIN_REQUIRED,
    }

    # Rerun must skip all already-downloaded and unscraped URLs (zero extra HTTP/media calls).
    seen_requests.clear()
    media_dl.calls.clear()
    second = run_fetch(
        m_path,
        sr_path,
        cfg,
        http_client=client,
        media_downloader=media_dl,
        robots_checker=RobotsChecker(client=client, enabled=True),
        domain_limiter=DomainRateLimiter(min_delay_s=0.0),
    )
    assert second.downloaded_count == 0
    assert second.resumed_skipped_count == 6
    assert seen_requests == []
    assert media_dl.calls == []

    # Delete one downloaded asset and confirm resume re-downloads only that missing file.
    missing_file = cfg.project_dir / "t_01" / seg1.assets[0].file
    missing_file.unlink()
    third = run_fetch(
        m_path,
        sr_path,
        cfg,
        http_client=client,
        media_downloader=media_dl,
        robots_checker=RobotsChecker(client=client, enabled=True),
        domain_limiter=DomainRateLimiter(min_delay_s=0.0),
    )
    assert third.downloaded_count == 1
    assert len(Manifest.load(m_path).segments[0].assets) == 3


def test_run_fetch_mid_segment_crash_preserves_prior_checkpoint(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="crash_test")
    m_path, sr_path = _setup_project(tmp_path, "crash_test")

    call_count = 0

    def flaky_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        call_count += 1
        if request.url.host == "images.example.org":
            return httpx.Response(200, headers={"content-type": "image/png"}, content=_VALID_PNG)
        if request.url.host == "news.example.org":
            raise KeyboardInterrupt("Simulated Ctrl-C mid-segment")
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(flaky_handler))
    media_dl = _FakeMediaDownloader()

    with pytest.raises(KeyboardInterrupt):
        run_fetch(
            m_path,
            sr_path,
            cfg,
            http_client=client,
            media_downloader=media_dl,
            robots_checker=RobotsChecker(client=client, enabled=True),
            domain_limiter=DomainRateLimiter(min_delay_s=0.0),
        )

    # Image downloaded before the crash is already checkpointed in manifest.json.
    mid_manifest = Manifest.load(m_path)
    assert len(mid_manifest.segments[0].assets) >= 1
    assert list((cfg.project_dir / "t_01").glob("*.tmp")) == []


def test_run_fetch_dry_run_and_missing_inputs(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="dry_fetch")
    m_path, sr_path = _setup_project(tmp_path, "dry_fetch")

    res = run_fetch(m_path, sr_path, cfg, dry_run=True)
    assert res.estimated_candidates == 6
    assert res.downloaded_count == 0
    assert not (cfg.project_dir / "t_01").exists()

    with pytest.raises(FetchStageError, match="Manifest not found"):
        run_fetch(tmp_path / "nope.json", sr_path, cfg)

    with pytest.raises(FetchStageError, match="Search results not found"):
        run_fetch(m_path, tmp_path / "nope_sr.json", cfg)
