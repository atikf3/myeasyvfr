"""Regression tests: engine inputs that once produced inf/NaN, a crash or nonsense.

1. W&B total overflow            -> clean NOGO, finite numbers, "total (not finite)"
2. nav-log total distance overflow -> totals None, route not flyable
3. NaN/negative/infinite default reserve -> reported + CAUTION, never ignored
4. hours_to_hhmm negative/huge   -> "—"
5. performance formulas outside their domain -> None, section says "not computed"

No verdict may become more favourable; the Rust port is compared in
test_engine_rs_differential.py.
"""

import json
import math

import pytest

from app.assemble.sections.fuel import build_fuel_section
from app.assemble.sections.performance import _density_altitude_item
from app.assemble.sections.timetable import (
    build_navlog_section,
    build_timetable_section,
)
from app.demo import demo_flight
from app.engine.fuel import MAX_DISPLAY_HOURS, compute_fuel, hours_to_hhmm
from app.engine.navlog import compute_navlog
from app.engine.performance import (
    density_altitude_ft,
    isa_temp_c,
    pressure_altitude_ft,
)
from app.engine.weight_balance import NOT_FINITE_TOTAL, compute_weight_balance
from app.models.account import MinimaProfile, Visibility
from app.models.aircraft import Aircraft, CGEnvelope, Station
from app.models.briefing import Flag
from app.models.flight import FuelPlan, Leg
from app.models.weather import MetarDecoded

INF, NAN = float("inf"), float("nan")


def _aircraft() -> Aircraft:
    return Aircraft(
        registration="HB-TST", type="test", empty_weight_lb=1450.0, empty_arm_in=87.0,
        mtow_lb=2325.0, fuel_burn_gph=9.0, usable_fuel_usg=48.0, fuel_arm_in=95.0,
        stations=[Station(name="front_seats", arm_in=80.5)],
        cg_envelope=CGEnvelope(vertices=[(1600, 83.0), (2325, 87.0), (2325, 93.0),
                                         (1600, 93.0)]),
    )


def _minima(**thr) -> MinimaProfile:
    # model_construct: these tests feed the engine guard values the boundary
    # validator (models.minima_schema) would already have refused.
    return MinimaProfile.model_construct(
        id="t", name="t", visibility=Visibility.COMMUNITY, owner_id=None, thresholds=thr)


# --- 1: W&B overflow ------------------------------------------------------------

@pytest.mark.parametrize("loads, fuel", [
    ({}, 1e308),
    ({}, 1.7e308),
    ({"front_seats": 1.7e308, "unknown": 1.7e308}, 10.0),
])
def test_wb_overflow_is_clean_nogo_with_finite_numbers(loads, fuel):
    r = compute_weight_balance(_aircraft(), loads, fuel)
    assert r.flag == Flag.NOGO
    assert NOT_FINITE_TOTAL in r.invalid_loads
    assert not r.cg_determined
    assert not r.within_mtow
    assert not r.within_envelope
    nums = [r.total_weight_lb, r.total_moment_in_lb, r.cg_in, r.over_by_lb,
            *(x.weight_lb for x in r.rows)]
    assert all(math.isfinite(x) for x in nums)


def test_wb_normal_load_unaffected_by_overflow_guard():
    r = compute_weight_balance(_aircraft(), {"front_seats": 350.0}, 30.0)
    assert r.flag == Flag.OK
    assert NOT_FINITE_TOTAL not in r.invalid_loads


# --- 2: nav-log distance overflow -----------------------------------------------

def test_navlog_distance_overflow_gives_none_totals_and_not_flyable():
    legs = [Leg(from_wp="A", to_wp="B", true_course_deg=0, distance_nm=1.7e308)] * 2
    nav = compute_navlog(legs, 1e300, 0.0, 0.0, 0.0, 9.0)
    assert all(leg.feasible for leg in nav.legs)
    assert nav.total_distance_nm is None
    assert nav.total_ete_min is None
    assert nav.total_fuel_usg is None
    assert nav.total_time_h is None
    assert not nav.feasible


def test_navlog_finite_sum_overflow_is_not_flyable_either():
    legs = [Leg(from_wp="A", to_wp="B", true_course_deg=0, distance_nm=1e306)] * 2
    nav = compute_navlog(legs, 1.0, 0.0, 0.5, 0.0, 9.0)
    assert nav.total_distance_nm == 2e306
    assert nav.total_ete_min is None
    assert not nav.feasible


def test_navlog_sections_render_dash_and_stay_json_safe_on_overflow():
    legs = [Leg(from_wp="A", to_wp="B", true_course_deg=0, distance_nm=1.7e308)] * 2
    nav = compute_navlog(legs, 1e300, 0.0, 0.0, 0.0, 9.0)
    flight = demo_flight()
    tt = build_timetable_section(flight, nav)
    nl = build_navlog_section(nav)
    assert tt.flag == Flag.NOGO
    assert nl.flag == Flag.NOGO
    assert nl.table.rows[-1][0] == "A → B"
    assert nl.table.footer[6] == "—"
    for sec in (tt, nl):
        dumped = json.dumps(sec.model_dump(mode="json"), allow_nan=False).lower()
        assert "inf" not in dumped.replace("info", "")
        assert "nan" not in dumped


def test_fuel_section_says_trip_fuel_cannot_be_computed_on_overflow():
    legs = [Leg(from_wp="A", to_wp="B", true_course_deg=0, distance_nm=1.7e308)] * 2
    nav = compute_navlog(legs, 1e300, 0.0, 0.0, 0.0, 9.0)
    flight = demo_flight()
    sec = build_fuel_section(flight, _aircraft(), flight.route, nav, _minima())
    assert sec.flag == Flag.NOGO
    assert sec.items[0]["value"] == "cannot be computed"


# --- 3: invalid default reserve -------------------------------------------------

@pytest.mark.parametrize("default", [NAN, -1.0, INF, -INF])
def test_invalid_default_reserve_is_caution_not_ignored(default):
    res = compute_fuel(9, 48, 1.0, default_reserve_time_h=default)
    assert res.flag == Flag.CAUTION
    assert res.default_reserve_invalid
    assert not res.reserve_below_default
    assert res.default_reserve_time_h is None
    assert res.block_usg == pytest.approx(13.5)  # arithmetic unchanged


@pytest.mark.parametrize("default", [NAN, -1.0, INF])
def test_invalid_default_reserve_never_masks_a_nogo(default):
    assert compute_fuel(9, 1, 1.0, default_reserve_time_h=default).flag == Flag.NOGO
    unusable = compute_fuel(9, 48, NAN, default_reserve_time_h=default)
    assert unusable.flag == Flag.NOGO
    assert unusable.default_reserve_invalid


def test_valid_default_reserve_is_not_flagged_invalid():
    for default in (None, 0.0, 0.5):
        res = compute_fuel(9, 48, 1.0, default_reserve_time_h=default)
        assert not res.default_reserve_invalid
        assert res.flag == Flag.OK


def test_fuel_section_names_an_invalid_default_reserve():
    from app.engine.navlog import compute_navlog as nav_for

    nav = nav_for([Leg(from_wp="A", to_wp="B", true_course_deg=0, distance_nm=20)],
                  100, 0, 0, 0, 9)
    flight = demo_flight().model_copy(update={"fuel_plan": FuelPlan(reserve_time_h=0.5)})
    sec = build_fuel_section(flight, _aircraft(), flight.route, nav,
                             _minima(reserve_time_h=-1.0))
    assert sec.flag == Flag.CAUTION
    row = next(i for i in sec.items if i["label"] == "Invalid default reserve")
    assert row["flag"] == "CAUTION"


# --- 4: hours_to_hhmm -----------------------------------------------------------

@pytest.mark.parametrize("hours", [-1.5, -1e-9, -INF, NAN, INF, None, 1e300, 1.7e308,
                                   MAX_DISPLAY_HOURS * 1.01])
def test_hours_to_hhmm_unusable_is_dash(hours):
    assert hours_to_hhmm(hours) == "—"


def test_hours_to_hhmm_still_formats_normal_values():
    assert hours_to_hhmm(0.0) == "0.00"
    assert hours_to_hhmm(-0.0) == "0.00"
    assert hours_to_hhmm(1.5) == "1.30"
    assert hours_to_hhmm(MAX_DISPLAY_HOURS) == "1000000.00"


# --- 5: performance formulas outside the domain ----------------------------------

@pytest.mark.parametrize("elev, qnh", [
    (146000.0, 1013.25),   # above the ISA troposphere formula: complex in Python
    (0.0, -1013.25),       # negative QNH
    (1e300, 1013.25),
    (NAN, 1013.25), (0.0, NAN), (INF, 1013.25), (0.0, INF),
])
def test_pressure_altitude_out_of_domain_is_none(elev, qnh):
    assert pressure_altitude_ft(elev, qnh) is None


@pytest.mark.parametrize("pa, oat", [
    (0.0, -273.15),        # ZeroDivisionError
    (0.0, -300.0),         # below absolute zero: complex
    (150000.0, 15.0),      # above the formula's ceiling: complex
    (NAN, 15.0), (0.0, NAN), (0.0, INF),
])
def test_density_altitude_out_of_domain_is_none(pa, oat):
    assert density_altitude_ft(pa, oat) is None


def test_isa_temp_non_finite_is_none():
    assert isa_temp_c(NAN) is None
    assert isa_temp_c(INF) is None
    assert isa_temp_c(0.0) == 15.0


def test_performance_normal_values_unchanged():
    pa = pressure_altitude_ft(1000.0, 1013.25)
    assert pa == pytest.approx(1000.0, abs=0.01)
    assert density_altitude_ft(pa, 15.0 - 1.98) == pytest.approx(pa, abs=50)


@pytest.mark.parametrize("elev, qnh, temp", [
    (146000.0, 1013.0, 15.0),
    (0.0, 1013.0, -273.15),
    (0.0, 1013.0, -400.0),
])
def test_performance_section_shows_not_computed_instead_of_crashing(elev, qnh, temp):
    m = MetarDecoded(icao="LSXX", raw="x", elevation_ft=elev, qnh_hpa=qnh, temp_c=temp)
    conditions: dict = {}
    item = _density_altitude_item("LSXX", "departure", m, conditions)
    assert item["value"] == "not computed"
    assert conditions == {}
