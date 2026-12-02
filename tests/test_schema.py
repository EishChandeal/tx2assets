"""Validation tests for tx2assets.schema."""

import pytest
from pydantic import ValidationError

from tx2assets.schema import (
    Asset,
    AssetRole,
    AssetType,
    Entities,
    FailureReason,
    Manifest,
    RejectedAsset,
    Segment,
    UnscrapedItem,
)


def _sample_manifest() -> Manifest:
    return Manifest(
        project="demo",
        root="/tmp/projects",
        segments=[
            Segment(
                id="t_01",
                text="Dr. Ada Lovelace worked in London in 1843.",
                entities=Entities(
                    people=["Ada Lovelace"],
                    places=["London"],
                    dates=["1843"],
                ),
                visual_intent=["archival portrait"],
                queries=["Ada Lovelace portrait 1843"],
                asset_location="t_01",
                assets=[
                    Asset(
                        file="t_01/ada.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://example.com/ada.jpg",
                        license="CC-BY-4.0",
                        relevance=0.92,
                        role=AssetRole.EVIDENCE,
                        sha256="deadbeef",
                    )
                ],
                unscraped=[
                    UnscrapedItem(
                        url="https://example.com/paywalled",
                        reason=FailureReason.PAYWALL,
                        note="Subscription required",
                    )
                ],
                rejected=[
                    RejectedAsset(
                        source_url="https://example.com/blurry.jpg",
                        reason="low resolution",
                    )
                ],
            ),
            Segment(id="t_100", text="Transition pause.", skip=True),
        ],
    )


def test_valid_manifest_passes() -> None:
    manifest = _sample_manifest()
    assert manifest.schema_version == "1.0"
    assert len(manifest.segments) == 2
    assert manifest.segments[0].assets[0].license == "CC-BY-4.0"
    assert manifest.segments[1].skip is True
    assert manifest.segments[1].entities == Entities()


@pytest.mark.parametrize("bad_id", ["t_1", "01", "seg_01", "t_01a", "T_01", ""])
def test_bad_segment_id_fails(bad_id: str) -> None:
    with pytest.raises(ValidationError, match="Invalid segment id"):
        Segment(id=bad_id, text="Some text")


def test_duplicate_segment_ids_fail() -> None:
    with pytest.raises(ValidationError, match="Duplicate segment id 't_01'"):
        Manifest(
            project="demo",
            root="/tmp/projects",
            segments=[
                Segment(id="t_01", text="First"),
                Segment(id="t_01", text="Second"),
            ],
        )


@pytest.mark.parametrize(
    ("factory", "bad_kwargs"),
    [
        (Manifest, {"project": "p", "root": "/tmp", "unexpected": 1}),
        (Segment, {"id": "t_01", "text": "hi", "extra_field": True}),
        (Entities, {"people": ["Ada"], "animals": ["cat"]}),
        (
            Asset,
            {
                "file": "a.jpg",
                "type": "image",
                "source_url": "https://example.com/a.jpg",
                "foo": "bar",
            },
        ),
        (
            UnscrapedItem,
            {"url": "https://example.com", "reason": "timeout", "extra": "x"},
        ),
        (RejectedAsset, {"source_url": "https://example.com", "reason": "dup", "extra": 2}),
    ],
)
def test_unknown_fields_forbidden(factory: type, bad_kwargs: dict) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        factory(**bad_kwargs)


def test_schema_version_is_frozen_to_v1() -> None:
    with pytest.raises(ValidationError):
        Manifest(schema_version="2.0", project="demo", root="/tmp/projects")  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_relevance", [-0.01, 1.01, 2.5])
def test_relevance_outside_bounds_fails(bad_relevance: float) -> None:
    with pytest.raises(ValidationError):
        Asset(
            file="a.jpg",
            type=AssetType.IMAGE,
            source_url="https://example.com/a.jpg",
            relevance=bad_relevance,
        )


@pytest.mark.parametrize("good_relevance", [0.0, 0.5, 1.0, None])
def test_relevance_boundary_values_pass(good_relevance: float | None) -> None:
    asset = Asset(
        file="a.jpg",
        type=AssetType.IMAGE,
        source_url="https://example.com/a.jpg",
        relevance=good_relevance,
    )
    assert asset.relevance == good_relevance
    assert asset.license == "unknown"


def test_invalid_enum_values_fail() -> None:
    with pytest.raises(ValidationError):
        Asset(file="a.bin", type="spreadsheet", source_url="https://example.com/a.bin")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        Asset(
            file="a.jpg",
            type=AssetType.IMAGE,
            source_url="https://example.com/a.jpg",
            role="foreground",  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        UnscrapedItem(url="https://example.com", reason="captcha")  # type: ignore[arg-type]
