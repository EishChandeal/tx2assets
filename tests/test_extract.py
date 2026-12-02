"""End-to-end tests for tx2assets.extract using FakeLLMClient."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from tx2assets.config import SegmentationMode, load_config
from tx2assets.extract import ExtractionError, run_extraction
from tx2assets.llm import FakeLLMClient, SegmentExtraction
from tx2assets.schema import Entities, Manifest
from tx2assets.segmenter import SegmentDraft, segment_transcript

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "transcripts"


@pytest.mark.parametrize("fixture_name", ["short.txt", "medium.txt", "long.txt"])
def test_end_to_end_on_fixtures_produces_valid_manifest(fixture_name: str, tmp_path: Path) -> None:
    transcript_path = FIXTURES_DIR / fixture_name
    cfg = load_config(
        root_dir_override=tmp_path / "projects",
        project_name_override=f"proj_{fixture_name.removesuffix('.txt')}",
    )
    fake_llm = FakeLLMClient()

    result = run_extraction(transcript_path, cfg, fake_llm)

    assert result.manifest_path == cfg.project_dir / "manifest.json"
    assert result.manifest_path.is_file()
    assert result.all_batches_failed is False
    assert result.failed_count == 0

    # Only manifest.json exists inside project_dir; no segment folders were created.
    assert list(cfg.project_dir.iterdir()) == [result.manifest_path]

    reloaded = Manifest.load(result.manifest_path)
    assert reloaded == result.manifest

    expected_drafts = segment_transcript(
        transcript_path.read_text(encoding="utf-8"),
        mode=cfg.segmentation_mode,
        min_chars=cfg.min_segment_chars,
    )
    assert [s.id for s in reloaded.segments] == [d.id for d in expected_drafts]
    assert [s.text for s in reloaded.segments] == [d.text for d in expected_drafts]

    for seg in reloaded.segments:
        if seg.skip:
            assert seg.asset_location is None
        else:
            assert seg.asset_location == f"{cfg.root_dir.as_posix()}/{cfg.project_name}/{seg.id}"
            assert "\\" not in seg.asset_location


def test_entityless_segment_forced_to_skip_and_text_preserved(tmp_path: Path) -> None:
    class _LyingClient:
        def extract(self, segments: list[SegmentDraft]) -> list[SegmentExtraction]:
            return [
                SegmentExtraction(
                    segment_id=segments[0].id,
                    entities=Entities(),  # empty entities
                    visual_intent=["something"],
                    skip=False,  # model claims skip=False
                ),
                SegmentExtraction(
                    segment_id=segments[1].id,
                    entities=Entities(people=["Dr. Grace Hopper"]),
                    visual_intent=["portrait"],
                    skip=True,  # model explicitly asks to skip
                ),
            ]

    transcript = tmp_path / "tx.txt"
    transcript.write_text(
        "First segment exact text.\n\nSecond segment with Dr. Grace Hopper.",
        encoding="utf-8",
    )
    cfg = load_config(root_dir_override=tmp_path, project_name_override="skip_rules")

    result = run_extraction(transcript, cfg, _LyingClient())

    assert result.skipped_count == 2
    assert result.extracted_count == 0
    assert result.manifest.segments[0].skip is True
    assert result.manifest.segments[0].visual_intent == []
    assert result.manifest.segments[0].asset_location is None
    assert result.manifest.segments[0].text == "First segment exact text."
    assert result.manifest.segments[1].skip is True
    assert result.manifest.segments[1].asset_location is None


def test_partial_batch_failure_continues_and_reports(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    transcript = tmp_path / "multi_batch.txt"
    transcript.write_text(
        "\n\n".join(
            [
                "On January 23, 1960, Jacques Piccard dove in Guam.",
                "In 1973 Bob Metcalfe worked at Xerox PARC.",
                "In 1944 Grace Hopper arrived at Harvard University.",
                "In 1959 CODASYL met at the Pentagon in Virginia.",
            ]
        ),
        encoding="utf-8",
    )
    cfg = load_config(root_dir_override=tmp_path, project_name_override="partial")
    cfg = cfg.model_copy(update={"llm_batch_size": 2})
    fake_llm = FakeLLMClient(fail_segment_ids=["t_03"])

    with caplog.at_level(logging.WARNING, logger="tx2assets"):
        result = run_extraction(transcript, cfg, fake_llm)

    assert result.total_batches == 2
    assert result.failed_batches == 1
    assert result.all_batches_failed is False
    assert result.extracted_count == 2
    assert result.failed_count == 2
    assert result.failed_segment_ids == ["t_03", "t_04"]
    assert "t_03" in caplog.text
    assert "t_04" in caplog.text

    seg_t03 = result.manifest.segments[2]
    assert seg_t03.id == "t_03"
    assert seg_t03.skip is False
    assert seg_t03.entities == Entities()
    assert seg_t03.asset_location == f"{cfg.root_dir.as_posix()}/partial/t_03"


def test_all_batches_failed_flags_result(tmp_path: Path) -> None:
    transcript = tmp_path / "all_fail.txt"
    transcript.write_text(
        "Segment one has enough text.\n\nSegment two also has enough text.",
        encoding="utf-8",
    )
    cfg = load_config(root_dir_override=tmp_path, project_name_override="all_fail")
    cfg = cfg.model_copy(update={"llm_batch_size": 1})

    result = run_extraction(transcript, cfg, FakeLLMClient(invalid_json_always=True))
    assert result.total_batches == 2
    assert result.failed_batches == 2
    assert result.all_batches_failed is True
    assert result.failed_count == 2

    auth_fail_client = FakeLLMClient(auth_error=True)
    auth_result = run_extraction(transcript, cfg, auth_fail_client)
    assert auth_result.all_batches_failed is True
    assert len(auth_fail_client.calls) == 1  # stopped fast on auth error


def test_bom_transcript_rerun_and_spaced_root_path(tmp_path: Path) -> None:
    transcript = tmp_path / "bom.txt"
    transcript.write_bytes(
        "\ufeffDr. Grace Hopper worked in Cambridge in 1944.\n\nWait a second.".encode()
    )

    spaced_root = tmp_path / "my projects folder"
    cfg = load_config(
        root_dir_override=spaced_root,
        project_name_override="spaced_proj",
        segmentation_mode_override=SegmentationMode.PARAGRAPH,
    )

    first = run_extraction(transcript, cfg, FakeLLMClient())
    assert first.manifest.segments[0].text.startswith("Dr. Grace Hopper")
    assert not first.manifest.segments[0].text.startswith("\ufeff")
    assert "my projects folder" in (first.manifest.segments[0].asset_location or "")

    # Re-run overwrites cleanly without leaving temp files
    second = run_extraction(transcript, cfg, FakeLLMClient())
    assert second.manifest == first.manifest
    assert list(cfg.project_dir.iterdir()) == [second.manifest_path]


def test_empty_missing_and_invalid_transcript_errors(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path)

    with pytest.raises(ExtractionError, match="not found"):
        run_extraction(tmp_path / "missing.txt", cfg, FakeLLMClient())

    with pytest.raises(ExtractionError, match="not a file"):
        run_extraction(tmp_path, cfg, FakeLLMClient())

    empty_file = tmp_path / "empty.txt"
    empty_file.write_text("   \n\n\t ", encoding="utf-8")
    with pytest.raises(ExtractionError, match="empty"):
        run_extraction(empty_file, cfg, FakeLLMClient())

    bad_utf8 = tmp_path / "binary.txt"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x80")
    with pytest.raises(ExtractionError, match="Failed to read"):
        run_extraction(bad_utf8, cfg, FakeLLMClient())


def test_dry_run_skips_llm_and_writes_manifest(tmp_path: Path) -> None:
    transcript = tmp_path / "tx.txt"
    transcript.write_text(
        "First paragraph has plenty of characters.\n\nSecond paragraph also has enough.",
        encoding="utf-8",
    )
    cfg = load_config(root_dir_override=tmp_path, project_name_override="dry")

    result = run_extraction(transcript, cfg, llm_client=None, dry_run=True)

    assert result.total_segments == 2
    assert result.estimated_api_calls == 1
    assert result.total_batches == 0
    assert result.manifest_path.is_file()
    assert all(seg.entities == Entities() for seg in result.manifest.segments)
    assert all(seg.skip is False for seg in result.manifest.segments)
