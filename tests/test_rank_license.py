"""Unit tests for Phase 4 license normalization and 3-tier commercial tie-breakers."""

from __future__ import annotations

import pytest

from tx2assets.rank.license import license_bonus, normalize_license


@pytest.mark.parametrize(
    ("provider", "hint", "url", "expected"),
    [
        (
            "nasa",
            "public_domain_nasa",
            "https://images-assets.nasa.gov/img/1.jpg",
            "public_domain_nasa",
        ),
        (None, None, "https://images.nasa.gov/details/JPL_01", "public_domain_nasa"),
        ("pixabay", "pixabay", "https://cdn.pixabay.com/video/1.mp4", "pixabay_license"),
        ("loc", "no_known_restrictions", "https://www.loc.gov/item/1/", "no_known_restrictions"),
        ("wikimedia", "Public domain", "https://upload.wikimedia.org/a.jpg", "public_domain"),
        ("wikimedia", "PD-USGov", "https://upload.wikimedia.org/b.jpg", "public_domain"),
        ("wikimedia", "CC0", "https://upload.wikimedia.org/c.jpg", "cc0"),
        ("wikimedia", "CC BY-SA 4.0", "https://upload.wikimedia.org/d.jpg", "cc_by_sa_4.0"),
        ("wikimedia", "CC BY-NC 4.0", "https://upload.wikimedia.org/e.jpg", "cc_by_nc_4.0"),
        (
            "internet_archive",
            "https://creativecommons.org/publicdomain/mark/1.0/",
            "https://archive.org/details/1",
            "public_domain",
        ),
        (
            "internet_archive",
            "https://creativecommons.org/licenses/by/4.0/",
            "https://archive.org/details/2",
            "cc_by_4.0",
        ),
        (
            "internet_archive",
            "https://www.usa.gov/government-works",
            "https://archive.org/details/3",
            "public_domain",
        ),
        ("tavily", None, "https://www.britannica.com/science/Trieste", "unknown"),
        ("youtube", None, "https://www.youtube.com/watch?v=abc", "unknown"),
        (None, None, "https://randomsite.example/photo.jpg", "unknown"),
        ("wikimedia", "Copyrighted", "https://upload.wikimedia.org/f.jpg", "restricted"),
    ],
)
def test_normalize_license_cases(
    provider: str | None, hint: str | None, url: str, expected: str
) -> None:
    tag = normalize_license(provider=provider, license_hint=hint, source_url=url)
    assert tag == expected
    assert tag != "free"


def test_license_bonus_tiers_exclude_non_commercial_and_unknown() -> None:
    assert license_bonus("public_domain_nasa") == 0.05
    assert license_bonus("pixabay_license") == 0.05
    assert license_bonus("cc0") == 0.05
    assert license_bonus("cc_by_4.0") == 0.03
    assert license_bonus("cc_by_sa_4.0") == 0.03
    assert license_bonus("cc_by_nc_4.0") == 0.0
    assert license_bonus("unknown") == 0.0
    assert license_bonus("public_domain", prefer_open=False) == 0.0
