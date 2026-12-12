"""Regression tests for the v0.17.2 engine/model safety fixes.

1. headwind >= TAS          -> leg infeasible, no inf, /briefing 200 + NOGO
2. crosswind component > TAS -> leg infeasible (no clamped, impossible WCA/GS)
3. unknown load station      -> W&B NOGO (engine) / 422 with an inline aircraft
4. non-finite / negative / out-of-range inputs -> 422 (incl. JSON NaN literals)
5. degenerate / self-intersecting CG envelopes rejected
6. pilot-entered reserve below the profile reserve -> CAUTION
7. table_lookup never returns NaN
"""

import json
import math

import pytest
import respx
from pydantic import ValidationError

from app.assemble.sections.fuel import build_fuel_section
from app.assemble.sections.timetable import (
    build_navlog_section,
    build_timetable_section,
)
from app.demo import demo_flight
from app.engine.fuel import compute_fuel, hours_to_hhmm
from app.engine.navlog import compute_leg, compute_navlog
from app.engine.performance import table_lookup
from app.engine.weight_balance import compute_weight_balance
from app.ingest.cache import shared_cache
from app.models.account import MinimaProfile, Visibility
from app.models.aircraft import Aircraft, CGEnvelope, PerformanceTable, Station
from app.models.briefing import Flag
from app.models.flight import FlightRequest, FuelPlan, Leg, Route


def _leg(tc=0.0, dist=20.0):
    return Leg(from_wp="A", to_wp="B", true_course_deg=tc, distance_nm=dist)


def _aircraft(**over) -> Aircraft:
    base = dict(  # noqa: C408
        registration="HB-TST", type="test", empty_weight_lb=1450.0, empty_arm_in=87.0,
        mtow_lb=2325.0, fuel_burn_gph=9.0, usable_fuel_usg=48.0, fuel_arm_in=95.0,
        stations=[Station(name="front_seats", arm_in=80.5),
                  Station(name="baggage", arm_in=142.8, max_weight_lb=200.0)],
        cg_envelope=CGEnvelope(vertices=[(1600, 83.0), (2325, 85.0), (2325, 93.0),
                                         (1600, 93.0)]),
    )
    base.update(over)
    return Aircraft(**base)


def _all_finite(*values):
    return all(v is None or math.isfinite(v) for v in values)


# --- 1 + 2: infeasible nav legs ----------------------------------------------

def test_headwind_at_or_above_tas_is_infeasible_not_inf():
    r = compute_leg(_leg(tc=90), tas_kt=110, wind_dir_deg=90, wind_speed_kt=150,
                    mag_var_deg=-2, burn_gph=9)
    assert r.feasible is False
    assert "headwind" in r.infeasible_reason
    assert r.ground_speed_kt is None
    assert r.ete_min is None
    assert r.fuel_usg is None


def test_headwind_exactly_tas_is_infeasible():
    r = compute_leg(_leg(tc=0), 100, 0, 100, 0, 9)
    assert not r.feasible


def test_crosswind_above_tas_is_infeasible_not_clamped():
    r = compute_leg(_leg(tc=0), tas_kt=100, wind_dir_deg=120, wind_speed_kt=150,
                    mag_var_deg=0, burn_gph=9)
    assert r.feasible is False
    assert "crosswind" in r.infeasible_reason
    assert r.wca_deg is None
    assert r.true_heading_deg is None
    assert r.mag_heading_deg is None


def test_navlog_totals_none_when_any_leg_infeasible():
    nav = compute_navlog([_leg(0), _leg(180)], 100, 0, 120, 0, 9)
    assert nav.legs[0].feasible is False  # headwind
    assert nav.legs[1].feasible is True   # tailwind
    assert nav.feasible is False
    assert nav.total_ete_min is None
    assert nav.total_fuel_usg is None
    assert nav.total_time_h is None
    assert nav.total_distance_nm == 40


def test_feasible_leg_unchanged():
    r = compute_leg(_leg(tc=0, dist=50), 100, 0, 20, 0, 9)
    assert r.feasible
    assert r.infeasible_reason is None
    assert r.ground_speed_kt == pytest.approx(80)
    assert r.ete_min == pytest.approx(37.5)


def test_hours_to_hhmm_never_raises():
    assert hours_to_hhmm(None) == "—"
    assert hours_to_hhmm(float("inf")) == "—"
    assert hours_to_hhmm(float("nan")) == "—"
    assert hours_to_hhmm(1.5) == "1.30"


def _minima(**thr):
    return MinimaProfile(id="t", name="t", visibility=Visibility.COMMUNITY, owner_id=None,
                         thresholds=thr)


def _flight(**over) -> FlightRequest:
    f = demo_flight()
    return f.model_copy(update=over)


def test_sections_are_nogo_and_finite_for_infeasible_route():
    nav = compute_navlog([_leg(0)], 100, 0, 150, 0, 9)
    flight = _flight()
    tt = build_timetable_section(flight, nav)
    nl = build_navlog_section(nav)
    fs = build_fuel_section(flight, _aircraft(), flight.route, nav, _minima())
    for sec in (tt, nl, fs):
        assert sec.flag == Flag.NOGO
        dumped = json.dumps(sec.model_dump(mode="json"), allow_nan=False)
        assert "inf" not in dumped.lower().replace("info", "")
        assert "nan" not in dumped.lower()
    assert nl.table.rows[0][5] == "—"  # GS


def test_pilot_trip_time_still_gives_fuel_when_nav_infeasible():
    nav = compute_navlog([_leg(0)], 100, 0, 150, 0, 9)
    flight = _flight(fuel_plan=FuelPlan(trip_time_h=1.0))
    fs = build_fuel_section(flight, _aircraft(), flight.route, nav, _minima())
    assert fs.flag != Flag.NOGO


# --- 3: unknown station ------------------------------------------------------

def test_unknown_weighted_station_is_nogo_and_has_no_arm():
    ac = _aircraft()
    res = compute_weight_balance(ac, {"front_seats": 340, "bagage": 50}, 30)
    assert res.flag == Flag.NOGO
    assert res.unknown_stations == ["bagage"]
    assert not res.cg_determined
    assert not res.within_envelope
    row = next(r for r in res.rows if "bagage" in r.name)
    assert row.arm_in is None
    assert row.moment_in_lb is None
    # weight still counts towards MTOW (conservative)
    assert res.total_weight_lb == pytest.approx(1450 + 340 + 50 + 180)


def test_unknown_zero_weight_station_is_ignored():
    res = compute_weight_balance(_aircraft(), {"front_seats": 340, "rear_seats": 0}, 30)
    assert res.flag == Flag.OK
    assert res.unknown_stations == []


def test_engine_guards_invalid_load_values():
    for bad in (float("nan"), float("inf"), -10.0):
        res = compute_weight_balance(_aircraft(), {"front_seats": bad}, 30)
        assert res.flag == Flag.NOGO
        assert res.invalid_loads == ["front_seats"]
        assert math.isfinite(res.cg_in)
    res = compute_weight_balance(_aircraft(), {"front_seats": 300}, float("nan"))
    assert res.flag == Flag.NOGO
    assert "fuel" in res.invalid_loads


def test_inline_aircraft_unknown_station_is_validation_error():
    data = demo_flight().model_dump(mode="json")
    data["aircraft_override"] = _aircraft().model_dump(mode="json")
    data["load_lb"] = {"front_seats": 300, "bagage": 20}
    with pytest.raises(ValidationError, match="unknown station"):
        FlightRequest.model_validate(data)
    data["load_lb"] = {"front_seats": 300, "bagage": 0}
    FlightRequest.model_validate(data)


# --- 4: model validation ------------------------------------------------------

def _flight_dict():
    return demo_flight().model_dump(mode="json")


@pytest.mark.parametrize("path,value", [
    (("fuel_usg",), float("nan")),
    (("fuel_usg",), float("inf")),
    (("fuel_usg",), -1),
    (("load_lb", "front_seats"), float("nan")),
    (("load_lb", "front_seats"), -5),
    (("route", "cruise_tas_kt"), 0),
    (("route", "cruise_tas_kt"), float("inf")),
    (("route", "wind_speed_kt"), -1),
    (("route", "wind_dir_deg"), 361),
    (("route", "wind_dir_deg"), float("nan")),
    (("route", "mag_var_deg"), float("nan")),
    (("route", "cruise_altitude_ft"), float("inf")),
    (("extra_fuel_usg",), float("nan")),
    (("minima_override",), {"visibility_min_km": float("nan")}),
    (("minima_override",), {"visibility_min_km": -1}),
    (("fuel_plan",), {"reserve_time_h": float("inf")}),
])
def test_flight_request_rejects_bad_numbers(path, value):
    d = _flight_dict()
    tgt = d
    for k in path[:-1]:
        tgt = tgt[k]
    tgt[path[-1]] = value
    with pytest.raises(ValidationError):
        FlightRequest.model_validate(d)


def test_route_leg_count_and_leg_values():
    d = _flight_dict()
    leg = d["route"]["legs"][0]
    for legs in ([], [leg] * 101):
        d["route"]["legs"] = legs
        with pytest.raises(ValidationError):
            FlightRequest.model_validate(d)
    for field, value in (("distance_nm", 0), ("distance_nm", float("nan")),
                         ("true_course_deg", 400), ("true_course_deg", -1),
                         ("from_lat", 95)):
        bad = dict(leg, **{field: value})
        d["route"]["legs"] = [bad]
        with pytest.raises(ValidationError):
            FlightRequest.model_validate(d)


def test_load_dict_size_capped():
    d = _flight_dict()
    d["load_lb"] = {f"k{i}": 0 for i in range(100)}
    with pytest.raises(ValidationError):
        FlightRequest.model_validate(d)


@pytest.mark.parametrize("field,value", [
    ("empty_weight_lb", 0), ("empty_weight_lb", float("nan")), ("mtow_lb", -1),
    ("fuel_burn_gph", 0), ("usable_fuel_usg", 0), ("avgas_lb_per_usg", 0),
    ("empty_arm_in", float("inf")), ("fuel_arm_in", float("nan")),
])
def test_aircraft_rejects_bad_numbers(field, value):
    d = _aircraft().model_dump()
    d[field] = value
    with pytest.raises(ValidationError):
        Aircraft.model_validate(d)


def test_station_validation():
    with pytest.raises(ValidationError):
        Station(name="x", arm_in=float("nan"))
    with pytest.raises(ValidationError):
        Station(name="x", arm_in=80, max_weight_lb=-1)
    d = _aircraft().model_dump()
    d["stations"] = [d["stations"][0], d["stations"][0]]
    with pytest.raises(ValidationError, match="duplicate"):
        Aircraft.model_validate(d)


# --- 5: CG envelope -------------------------------------------------------------

@pytest.mark.parametrize("verts", [
    [(0, 0), (1, 1)],                          # too few
    [(0, 0), (0, 0), (1, 1)],                  # duplicate -> 2 distinct
    [(0, 0), (1, 1), (2, 2)],                  # collinear, zero area
    [(0, 0), (1, 1), (1, 0), (0, 1)],          # symmetric bow-tie
    [(0, 0), (2, 2), (2, 0), (0, 1)],          # asymmetric bow-tie
    [(0, 0), (4, 0), (4, 4), (2, 0), (0, 4)],  # vertex touching an edge
    [(0, 0), (1, float("nan")), (1, 0)],
])
def test_cg_envelope_rejects_degenerate(verts):
    with pytest.raises(ValidationError):
        CGEnvelope(vertices=verts)


def test_cg_envelope_accepts_closed_and_collinear_points():
    env = CGEnvelope(vertices=[(1600, 83), (1950, 83), (2325, 87), (2325, 93),
                               (1600, 93), (1600, 83)])
    assert len(env.vertices) == 5  # closing duplicate dropped
    CGEnvelope(vertices=[(0, 0), (2, 0), (4, 0), (4, 4), (0, 4)])


# --- 6: reserve below default ---------------------------------------------------

def test_reserve_below_profile_default_is_caution():
    res = compute_fuel(9, 48, 1.0, reserve_time_h=0.0, default_reserve_time_h=0.5)
    assert res.flag == Flag.CAUTION
    assert res.reserve_below_default
    res = compute_fuel(9, 48, 1.0, reserve_time_h=0.5, default_reserve_time_h=0.5)
    assert res.flag == Flag.OK
    assert not res.reserve_below_default
    res = compute_fuel(9, 8, 1.0, reserve_time_h=0.0, default_reserve_time_h=0.5)
    assert res.flag == Flag.NOGO  # insufficient still wins


def test_fuel_section_flags_zero_reserve():
    nav = compute_navlog([_leg(0)], 100, 0, 0, 0, 9)
    flight = _flight(fuel_plan=FuelPlan(reserve_time_h=0))
    sec = build_fuel_section(flight, _aircraft(), flight.route, nav,
                             _minima(reserve_time_h=0.5))
    assert sec.flag == Flag.CAUTION
    row = next(i for i in sec.items if i["label"] == "Reserve below default")
    assert row["flag"] == "CAUTION"


def test_fuel_engine_rejects_non_finite():
    res = compute_fuel(9, 48, float("nan"))
    assert res.flag == Flag.NOGO
    assert res.invalid_inputs == ["trip_time_h"]
    assert all(math.isfinite(r.usg) for r in res.rows)


# --- 7: table lookup -------------------------------------------------------------

def test_table_lookup_never_nan():
    pa, t = [0, 1000], [0, 10]
    assert table_lookup(pa, t, [[1, 2], [3, float("nan")]], 500, 5) is None
    assert table_lookup(pa, t, [[1, 2], [3, 4]], float("nan"), 5) is None
    assert table_lookup(pa, t, [[1, 2], [3, 4]], 500, float("inf")) is None
    assert table_lookup(pa, t, [[1, 2], [3, 4]], 500, 5) == pytest.approx(2.5)


def test_performance_table_rejects_non_finite_or_negative():
    for cell in (float("nan"), -1):
        with pytest.raises(ValidationError):
            PerformanceTable(weight_lb=2325, pressure_altitudes_ft=[0, 1000],
                             temperatures_c=[0, 10], distances_m=[[1, 2], [3, cell]],
                             source="t")


# --- API: end to end ---------------------------------------------------------

@pytest.fixture
def offline():
    shared_cache.clear()
    with respx.mock(assert_all_called=False) as m:
        m.route(host="test").pass_through()
        m.get(url__regex=r"https?://(?!test).*").respond(503)
        yield m
    shared_cache.clear()


def _infeasible_flight_json() -> dict:
    f = _flight_dict()
    for leg in f["route"]["legs"]:
        leg["true_course_deg"] = 90
    f["route"].update(wind_dir_deg=90, wind_speed_kt=150, cruise_tas_kt=110)
    return f


@pytest.mark.parametrize("path", ["/briefing", "/briefing.html"])
async def test_api_headwind_route_is_200_nogo(client, offline, path):
    r = await client.post(path, json=_infeasible_flight_json())
    assert r.status_code == 200, r.text[:300]
    if path == "/briefing":
        b = r.json()
        assert b["overall"] == "NOGO"
        nav = next(s for s in b["sections"] if s["title"] == "Navigation log")
        assert nav["flag"] == "NOGO"


async def test_api_crosswind_route_is_200_nogo(client, offline):
    f = _flight_dict()
    for leg in f["route"]["legs"]:
        leg["true_course_deg"] = 0
    f["route"].update(wind_dir_deg=120, wind_speed_kt=150, cruise_tas_kt=100)
    r = await client.post("/briefing", json=f)
    assert r.status_code == 200
    assert r.json()["overall"] == "NOGO"


async def test_api_json_nan_literal_is_422(client, offline):
    body = json.dumps(_flight_dict()).replace('"fuel_usg": ', '"fuel_usg": NaN, "_x": ', 1)
    r = await client.post("/briefing", content=body,
                          headers={"content-type": "application/json"})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"][-1] == "fuel_usg"


async def test_api_unknown_station_is_nogo(client, offline):
    f = _flight_dict()
    f["load_lb"]["bagage"] = 50
    r = await client.post("/briefing", json=f)
    assert r.status_code == 200
    wb = next(s for s in r.json()["sections"] if s["title"] == "Weight & Balance")
    assert wb["flag"] == "NOGO"
    assert any(i["label"] == "Unknown station" for i in wb["items"])


async def test_saved_route_validation_uses_same_rules(client, register, offline):
    headers = await register("pilot@example.com")
    f = _flight_dict()
    f["route"]["legs"] = []
    r = await client.post("/routes", json={"name": "x", "flight": f}, headers=headers)
    assert r.status_code == 422


def test_route_model_direct():
    with pytest.raises(ValidationError):
        Route(departure="LSGL", destination="LSGG", legs=[], cruise_tas_kt=100,
              cruise_altitude_ft=4500, wind_dir_deg=0, wind_speed_kt=0)
