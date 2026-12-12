"""Nav log engine tests (spec section 12.5): hand-computed wind-triangle legs."""

import math

import pytest

from app.engine.navlog import compute_leg, compute_navlog
from app.models.flight import Leg


def _leg(tc, dist=60.0):
    return Leg(from_wp="A", to_wp="B", true_course_deg=tc, distance_nm=dist)


def test_no_wind_leg():
    r = compute_leg(_leg(90, 60), tas_kt=120, wind_dir_deg=0, wind_speed_kt=0,
                    mag_var_deg=0, burn_gph=9.0)
    assert r.wca_deg == pytest.approx(0)
    assert r.true_heading_deg == pytest.approx(90)
    assert r.ground_speed_kt == pytest.approx(120)
    assert r.ete_min == pytest.approx(30)  # 60 nm @ 120 kt
    assert r.fuel_usg == pytest.approx(4.5)  # 0.5 h * 9 gph


def test_pure_headwind_reduces_groundspeed():
    # Wind FROM 360 (north) while flying course 0 (north) = head-on.
    r = compute_leg(_leg(0, 80), tas_kt=100, wind_dir_deg=360, wind_speed_kt=20,
                    mag_var_deg=0, burn_gph=9.0)
    assert r.wca_deg == pytest.approx(0, abs=1e-9)
    assert r.ground_speed_kt == pytest.approx(80)  # 100 - 20, NOT 120
    assert r.ete_min == pytest.approx(60)  # 80 nm @ 80 kt


def test_pure_tailwind_increases_groundspeed():
    r = compute_leg(_leg(0), tas_kt=100, wind_dir_deg=180, wind_speed_kt=20,
                    mag_var_deg=0, burn_gph=9.0)
    assert r.ground_speed_kt == pytest.approx(120)


def test_crosswind_wca_and_gs():
    # Course 0, wind FROM 090 at 20 kt, TAS 100.
    r = compute_leg(_leg(0), tas_kt=100, wind_dir_deg=90, wind_speed_kt=20,
                    mag_var_deg=0, burn_gph=9.0)
    expected_wca = math.degrees(math.asin(20 * math.sin(math.radians(90)) / 100))
    assert r.wca_deg == pytest.approx(expected_wca)  # ~11.537°
    assert r.true_heading_deg == pytest.approx(expected_wca)
    expected_gs = 100 * math.cos(math.radians(expected_wca)) - 20 * math.cos(math.radians(90))
    assert r.ground_speed_kt == pytest.approx(expected_gs)  # ~97.98 kt


def test_magvar_east_is_negative():
    # Switzerland ~2°E: mh = th + mag_var, mag_var = -2 => mh = th - 2.
    r = compute_leg(_leg(0), tas_kt=100, wind_dir_deg=0, wind_speed_kt=0,
                    mag_var_deg=-2, burn_gph=9.0)
    assert r.mag_heading_deg == pytest.approx(358)  # 0 - 2 -> 358


def test_magvar_west_is_positive():
    r = compute_leg(_leg(10), tas_kt=100, wind_dir_deg=0, wind_speed_kt=0,
                    mag_var_deg=5, burn_gph=9.0)
    assert r.mag_heading_deg == pytest.approx(15)


def test_heading_normalised_into_range():
    r = compute_leg(_leg(359), tas_kt=100, wind_dir_deg=0, wind_speed_kt=0,
                    mag_var_deg=5, burn_gph=9.0)
    assert 0 <= r.mag_heading_deg < 360
    assert r.mag_heading_deg == pytest.approx(4)  # 359 + 5 -> 364 -> 4


def test_navlog_totals():
    legs = [_leg(90, 60), _leg(180, 60)]
    res = compute_navlog(legs, tas_kt=120, wind_dir_deg=0, wind_speed_kt=0,
                         mag_var_deg=0, burn_gph=9.0)
    assert res.total_distance_nm == pytest.approx(120)
    assert res.total_ete_min == pytest.approx(60)
    assert res.total_time_h == pytest.approx(1.0)
    assert res.total_fuel_usg == pytest.approx(9.0)
