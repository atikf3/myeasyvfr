"""DABS parser tests (spec section 7.2). Pure, offline — runs against a
committed real-bulletin fixture, never the network."""

import time
from pathlib import Path

import pytest

from app.ingest.dabs import (
    TRACK_PROXIMITY_NM,
    DabsArea,
    DabsResult,
    StubDabsProvider,
    _dms_to_deg,
    _haversine_nm,
    _radius_nm_token,
    min_dist_to_track,
    parse_dabs_pdf,
)

FIXTURE = Path(__file__).parent / "fixtures" / "dabs_sample.pdf"


@pytest.fixture(scope="module")
def areas() -> list[DabsArea]:
    return parse_dabs_pdf(FIXTURE.read_bytes())


def test_parses_all_records(areas):
    # The fixture bulletin carries 17 tabular restrictions across its pages.
    assert len(areas) == 17


def test_record_fields_are_structured(areas):
    a = next(a for a in areas if a.area == "W1352/26")
    assert a.validity_utc == "0400 - 1800"
    assert a.lower_limit == "GND"
    assert a.upper_limit == "600m / 1950ft"
    assert a.radius_nm == 0.2
    assert a.center is not None
    lat, lon = a.center
    # 472626N 0082814E -> ~47.44N, ~8.47E (Regensdorf, near LSZH).
    assert lat == pytest.approx(47.44, abs=0.02)
    assert lon == pytest.approx(8.47, abs=0.02)
    assert "DRONE" in a.remarks


def test_no_boilerplate_leaks_into_records(areas):
    for a in areas:
        assert "Skyguide" not in a.remarks
        assert "Version" not in a.remarks
        # Every record id is a real identifier, not a header fragment.
        assert a.area[0].isalpha()


def test_dms_to_deg_signs():
    assert _dms_to_deg("463259N") == pytest.approx(46.5497, abs=1e-3)
    assert _dms_to_deg("0063411E") == pytest.approx(6.5697, abs=1e-3)
    # Southern / western hemispheres are negative.
    assert _dms_to_deg("463259S") < 0
    assert _dms_to_deg("0063411W") < 0


def test_haversine_known_distance():
    # LSGL (Lausanne) to LSGG (Genève) is ~30 NM.
    d = _haversine_nm((46.5453, 6.6166), (46.2381, 6.1089))
    assert d == pytest.approx(30, abs=4)


def test_proximity_filters_by_radius_and_threshold():
    near = DabsArea("X", "0000 - 2359", "GND", "UNL",
                    center=(46.55, 6.62), radius_nm=1.0)
    far = DabsArea("Y", "0000 - 2359", "GND", "UNL",
                   center=(47.46, 8.55), radius_nm=1.0)
    no_center = DabsArea("Z", "0000 - 2359", "GND", "UNL")
    res = DabsResult(areas=[near, far, no_center], available=True)
    lsgl = (46.5453, 6.6166)
    hits = {a.area for a in res.hits_near_route([lsgl], threshold_nm=10.0)}
    assert hits == {"X"}  # near matched, far excluded, no-centre never matched


def test_min_dist_to_track_empty_returns_none():
    # No segments -> None (manual route, no coordinates).
    assert min_dist_to_track((46.55, 6.62), []) is None


def test_min_dist_to_track_point_on_segment():
    # Point lies exactly on the segment endpoint; distance should be ~0.
    a = (46.5453, 6.6166)  # LSGL
    b = (46.2381, 6.1089)  # LSGG
    segs = [(a, b)]
    # Distance from A to the segment is ~0 (it IS point A).
    d = min_dist_to_track(a, segs)
    assert d == pytest.approx(0, abs=0.01)


def test_min_dist_to_track_perpendicular_close():
    # Segment runs roughly east-west at ~46.5°N.
    # A point slightly north should have cross-track distance < endpoint distance.
    a = (46.500, 6.500)
    b = (46.500, 7.500)
    p = (46.510, 7.000)  # ~0.6 nm north, midway along the segment
    segs = [(a, b)]
    d = min_dist_to_track(p, segs)
    # Rough check: should be ~0.6 nm (1' latitude ≈ 1 nm).
    assert d == pytest.approx(0.6, abs=0.15)


def test_min_dist_to_track_point_past_endpoint():
    # Point is past the end of the segment; nearest point is the endpoint.
    a = (46.500, 6.500)
    b = (46.500, 7.000)
    p = (46.500, 7.500)  # half a degree east of B
    segs = [(a, b)]
    d_seg = min_dist_to_track(p, segs)
    d_endpoint = _haversine_nm(p, b)
    assert d_seg == pytest.approx(d_endpoint, abs=0.1)


def test_track_proximity_constant_is_positive():
    assert TRACK_PROXIMITY_NM > 0


@pytest.mark.asyncio
async def test_stub_provider_is_unavailable():
    res = await StubDabsProvider().fetch()
    assert res.available is False
    assert res.areas == []


_radius = _radius_nm_token


@pytest.mark.parametrize(
    "text, expected",
    [
        ("0.4KM / 0.2NM", "0.2"),
        ("3.7KM / 2NM", "2"),
        ("1.9KM / 1 NM", "1"),
        ("1.9KM / 1.0   NM", "1.0"),
        ("12KM / 6.5NM", "6.5"),
        ("radius 5NM around ARP", "5"),
        ("0.4KM / .5NM", ".5"),
        ("1.2.3 NM", "1.2.3"),
        ("1.2.3NM", "1.2.3"),
        ("0.4KM", None),
        ("NM", None),
        ("", None),
    ],
)
def test_radius_nm_regex(text, expected):
    # Expected values are what the original r"([\d.]+)\s*NM" captured.
    assert _radius(text) == expected


def test_malformed_radius_still_fails_loudly():
    # A radius the proximity check can't trust must not be silently dropped.
    captured = _radius("1.2.3NM")
    assert captured is not None
    with pytest.raises(ValueError):
        float(captured)


def test_radius_nm_regex_linear_on_adversarial_input():
    for text in ("1" * 50000 + "X", "1." * 25000 + "X", "1" * 50000 + " " * 50000 + "X"):
        t0 = time.perf_counter()
        assert _radius_nm_token(text) is None
        assert time.perf_counter() - t0 < 0.5
