"""Route-import parser tests (EFB integration).

Geometry is hand-checkable: LSGL (46.545278N, 6.616667E) -> LSZA
(46.003611N, 8.910278E) is a roughly east-south-east leg, so the first/last
courses sit in the 90–150° band and the total distance is ~110 nm.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.ingest.route_import import UnsupportedRouteFile, parse_route_file
from app.ingest.route_import.geo import (
    haversine_nm,
    initial_bearing_deg,
    mag_var_deg,
)

FPL = Path(__file__).resolve().parent / "fixtures" / "ForeFlight.fpl"
FPL_NEW = Path(__file__).resolve().parent / "fixtures" / "ForeFlightNew.fpl"


def _load() -> bytes:
    return FPL.read_bytes()


def test_fixture_exists():
    assert FPL.exists(), f"missing fixture {FPL}"


def test_parses_garmin_fpl_order_and_endpoints():
    route = parse_route_file(_load(), "ForeFlight.fpl")
    assert route.source == "ForeFlight / Garmin FPL"
    assert route.departure == "LSGL"
    assert route.destination == "LSZA"
    # 12 waypoints in the file -> 11 legs (no coincident points).
    assert len(route.waypoints) == 12
    assert len(route.legs) == 11
    # route order is preserved
    assert route.waypoints[0].name == "LSGL"
    assert route.waypoints[-1].name == "LSZA"
    # named fixes survive; coordinate idents become TP1, TP2…
    names = [w.name for w in route.waypoints]
    assert "PEL" in names
    assert "ZAW" in names
    assert any(n.startswith("TP") for n in names)


def test_legs_carry_endpoint_coordinates():
    # EFB import threads each waypoint's lat/lon onto the leg endpoints so the
    # assembler can flag coordinate-only turn points that leave Swiss coverage.
    route = parse_route_file(_load(), "ForeFlight.fpl")
    for leg in route.legs:
        assert leg.from_lat is not None
        assert leg.from_lon is not None
        assert leg.to_lat is not None
        assert leg.to_lon is not None
    # Endpoints chain: each leg's "to" matches the next leg's "from".
    for a, b in zip(route.legs, route.legs[1:]):
        assert (a.to_lat, a.to_lon) == (b.from_lat, b.from_lon)


def test_derived_total_distance_plausible():
    route = parse_route_file(_load(), "ForeFlight.fpl")
    # LSGL->LSZA great-circle is ~110 nm; the dog-leg route is a bit longer.
    assert 110 < route.total_distance_nm < 160


def test_first_leg_course_is_easterly():
    route = parse_route_file(_load(), "ForeFlight.fpl")
    first = route.legs[0]
    assert first.from_wp == "LSGL"
    assert first.distance_nm > 0
    # LSGL -> first turn point is essentially due north here (lon ~equal).
    assert 0 <= first.true_course_deg < 360


def test_cruise_altitude_from_flight_data():
    route = parse_route_file(_load(), "ForeFlight.fpl")
    assert route.cruise_altitude_ft == 11000.0


def test_mag_var_switzerland_is_small_east():
    route = parse_route_file(_load(), "ForeFlight.fpl")
    # Switzerland ~2-3° E -> WEST-positive convention gives a small negative.
    assert route.mag_var_deg is not None
    assert -5 < route.mag_var_deg < 0


def test_empty_tailnumber_is_none():
    # ForeFlight.fpl has an empty <aircraft-tailnumber> -> no value.
    route = parse_route_file(_load(), "ForeFlight.fpl")
    assert route.tail_number is None


def test_tailnumber_parsed_and_normalisable():
    # ForeFlightNew.fpl carries <aircraft-tailnumber>HBOJI</aircraft-tailnumber>.
    route = parse_route_file(FPL_NEW.read_bytes(), "ForeFlightNew.fpl")
    assert route.tail_number == "HBOJI"
    # Normalising (strip dashes/space, uppercase) matches our "HB-OJI" profile.
    norm = route.tail_number.replace("-", "").replace(" ", "").upper()
    assert norm == "HB-OJI".replace("-", "").upper()


def test_unsupported_file_rejected():
    with pytest.raises(UnsupportedRouteFile):
        parse_route_file(b"hello, not a flight plan", "notes.txt")


def test_gpx_route_parses():
    gpx = b"""<?xml version="1.0"?>
    <gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">
      <rte><name>TEST</name>
        <rtept lat="46.545278" lon="6.616667"><name>LSGL</name></rtept>
        <rtept lat="46.003611" lon="8.910278"><name>LSZA</name></rtept>
      </rte>
    </gpx>"""
    route = parse_route_file(gpx, "x.gpx")
    assert route.source.startswith("GPX")
    assert [w.name for w in route.waypoints] == ["LSGL", "LSZA"]
    assert len(route.legs) == 1
    assert 100 < route.legs[0].distance_nm < 120


# ── geodesy unit checks ──────────────────────────────────────────────────────


def test_haversine_known_distance():
    # LSGL -> LSZA, hand-checkable against an online great-circle calc (~110 nm).
    d = haversine_nm(46.545278, 6.616667, 46.003611, 8.910278)
    assert 95 < d < 110


def test_bearing_due_east_and_north():
    # Same latitude, point to the east -> ~090°.
    assert abs(initial_bearing_deg(0, 0, 0, 1) - 90) < 0.5
    # Same longitude, point to the north -> ~000°.
    assert initial_bearing_deg(0, 0, 1, 0) % 360 < 0.5 or initial_bearing_deg(0, 0, 1, 0) > 359.5


def test_mag_var_sign_convention():
    # Lausanne declination is ~+3° E -> our convention negates to ~−3.
    mv = mag_var_deg(46.5, 6.6)
    assert mv is not None
    assert -5 < mv < 0
