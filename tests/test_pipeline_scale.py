"""Offline scale and resilience tests for `fixtures/transcripts/long.txt`."""

from __future__ import annotations

import io
from pathlib import Path

import httpx
from PIL import Image

from tx2assets.config import SegmentationMode, load_config
from tx2assets.llm import FakeLLMClient
from tx2assets.pipeline import StageStatus, run_pipeline
from tx2assets.rank import HeuristicRelevanceScorer
from tx2assets.schema import AssetType, Manifest
from tx2assets.search.base import SearchError
from tx2assets.search.providers import FakeSearchProvider


def _make_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (48, 48), (60, 140, 210)).save(buf, format="JPEG")
    return buf.getvalue()


def test_long_transcript_sentence_mode_handles_t100_plus_and_provider_errors(
    tmp_path: Path,
) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    long_tx = repo_root / "fixtures" / "transcripts" / "long.txt"
    assert long_tx.is_file()

    cfg = load_config(
        root_dir_override=tmp_path,
        project_name_override="scale_long",
        segmentation_mode_override=SegmentationMode.SENTENCE,
    ).model_copy(
        update={
            "max_downloads_per_segment": 2,
            "max_assets_per_segment": 2,
            "provider_max_calls_per_run": {"wikimedia": 20, "failing": 5},
        }
    )

    jpeg_bytes = _make_jpeg_bytes()

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("robots.txt"):
            return httpx.Response(404)
        return httpx.Response(200, headers={"Content-Type": "image/jpeg"}, content=jpeg_bytes)

    good_provider = FakeSearchProvider(
        "wikimedia",
        source_type=AssetType.IMAGE,
        license_hint="Public domain",
    )
    failing_provider = FakeSearchProvider(
        "failing",
        source_type=AssetType.IMAGE,
        outcomes=[SearchError("Simulated upstream outage")],
    )

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        res = run_pipeline(
            cfg,
            transcript_path=long_tx,
            llm_client=FakeLLMClient(),
            providers=[good_provider, failing_provider],
            scorer=HeuristicRelevanceScorer(),
            http_client=client,
        )

    assert res.ok
    assert [s.status for s in res.stages] == [StageStatus.COMPLETED] * 5
    manifest = Manifest.load(cfg.project_dir / "manifest.json")
    assert len(manifest.segments) >= 100
    assert any(seg.id == "t_100" for seg in manifest.segments)
    assert cfg.readme_path.is_file()
    assert res.finalize is not None and res.finalize.report.ok
    # Quota guard stops calling good_provider once per-run cap (20) is reached.
    assert len(good_provider.calls) <= 20
