"""Property-based tests (hypothesis) for the safety-relevant engines and models.

nav log : finite inputs -> finite result or explicitly infeasible; headings in
          [0, 360); GS <= TAS + WS; wind-triangle vector identity holds.
W&B     : CG lies between the extreme arms loaded; adding weight never turns an
          overweight NOGO into OK; kg<->lb round-trips; point-in-polygon agrees
          with an independent half-plane test on convex envelopes.
models  : NaN / inf / negative values are rejected.
"""

import math

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from app.demo import demo_flight
from app.engine.fuel import compute_fuel, hours_to_hhmm
from app.engine.navlog import compute_leg, compute_navlog
from app.engine.performance import table_lookup
from app.engine.units import kg_to_lb, lb_to_kg, usg_to_lb
from app.engine.weight_balance import compute_weight_balance, point_in_polygon
from app.models.aircraft import Aircraft, CGEnvelope, Station
from app.models.briefing import Flag
from app.models.flight import FlightRequest, Leg

# database=None: no .hypothesis/ example store left in the repo.
SETTINGS = settings(max_examples=200, deadline=None, database=None)

angle = st.floats(min_value=0, max_value=360, allow_nan=False)
tas = st.floats(min_value=1, max_value=400, allow_nan=False)
wind = st.floats(min_value=0, max_value=400, allow_nan=False)
dist = st.floats(min_value=0.01, max_value=2000, allow_nan=False)
magvar = st.floats(min_value=-180, max_value=180, allow_nan=False)
burn = st.floats(min_value=0.1, max_value=50, allow_nan=False)


def _unit(deg: float) -> tuple[float, float]:
    r = math.radians(deg)
    return math.cos(r), math.sin(r)  # (north, east)


# --- nav log -------------------------------------------------------------------

@SETTINGS
@given(tc=angle, d=dist, v=tas, wd=angle, ws=wind, mv=magvar, b=burn)
def test_navlog_leg_finite_or_infeasible(tc, d, v, wd, ws, mv, b):
    leg = Leg(from_wp="A", to_wp="B", true_course_deg=tc, distance_nm=d)
    r = compute_leg(leg, v, wd, ws, mv, b)
    derived = (r.wca_deg, r.true_heading_deg, r.mag_heading_deg, r.ground_speed_kt,
               r.ete_min, r.fuel_usg)
    if not r.feasible:
        assert r.infeasible_reason
        assert all(x is None for x in derived)
        # It really is infeasible: crosswind > TAS or no progress along track.
        xw = abs(ws * math.sin(math.radians(wd - tc)))
        assert xw > v * (1 - 1e-9) or ws * math.cos(math.radians(wd - tc)) >= \
            math.sqrt(max(v * v - xw * xw, 0.0)) - 1e-6
        return
    assert all(math.isfinite(x) for x in derived)
    assert 0 <= r.true_heading_deg < 360
    assert 0 <= r.mag_heading_deg < 360
    assert -90 <= r.wca_deg <= 90
    assert 0 < r.ground_speed_kt <= v + ws + 1e-9
    assert r.ete_min > 0
    assert r.fuel_usg >= 0
    # Wind triangle: air vector (TAS along TH) + wind vector (blowing TOWARDS
    # wd + 180) == ground vector (GS along TC).
    hn, he = _unit(r.true_heading_deg)
    wn, we = _unit(wd)
    gn, ge = _unit(tc)
    tol = 1e-6 * (v + ws + 1)
    assert v * hn - ws * wn == pytest.approx(r.ground_speed_kt * gn, abs=tol)
    assert v * he - ws * we == pytest.approx(r.ground_speed_kt * ge, abs=tol)


@SETTINGS
@given(courses=st.lists(angle, min_size=1, max_size=6), v=tas, wd=angle, ws=wind, b=burn)
def test_navlog_totals_finite_or_none(courses, v, wd, ws, b):
    legs = [Leg(from_wp="A", to_wp="B", true_course_deg=c, distance_nm=10) for c in courses]
    nav = compute_navlog(legs, v, wd, ws, 0, b)
    if nav.feasible:
        assert math.isfinite(nav.total_ete_min)
        assert math.isfinite(nav.total_fuel_usg)
        assert nav.total_ete_min == pytest.approx(sum(r.ete_min for r in nav.legs))
    else:
        assert nav.total_ete_min is None
        assert nav.total_fuel_usg is None
    assert isinstance(hours_to_hhmm(nav.total_time_h), str)


@SETTINGS
@given(trip=st.floats(min_value=0, max_value=20), altn=st.floats(min_value=0, max_value=5),
       res=st.floats(min_value=0, max_value=2), extra=st.floats(min_value=0, max_value=50),
       b=burn, usable=st.floats(min_value=1, max_value=200))
def test_fuel_table_is_consistent(trip, altn, res, extra, b, usable):
    f = compute_fuel(b, usable, trip, altn, res, extra, default_reserve_time_h=0.5)
    assert all(math.isfinite(r.usg) for r in f.rows)
    assert f.row("Minimum").usg == pytest.approx(
        f.row("Trip").usg + f.row("Alternate").usg + f.row("Reserve").usg)
    assert f.block_usg == pytest.approx(f.row("Minimum").usg + extra)
    assert (f.flag == Flag.NOGO) == (f.block_usg > usable + 1e-6)
    if f.flag != Flag.NOGO:
        assert (f.flag == Flag.CAUTION) == (res < 0.5 - 1e-9)


# --- W&B ----------------------------------------------------------------------

def _aircraft(env=None) -> Aircraft:
    return Aircraft(
        registration="HB-TST", type="test", empty_weight_lb=1450.0, empty_arm_in=87.0,
        mtow_lb=2325.0, fuel_burn_gph=9.0, usable_fuel_usg=48.0, fuel_arm_in=95.0,
        stations=[Station(name="front_seats", arm_in=80.5),
                  Station(name="rear_seats", arm_in=118.1),
                  Station(name="baggage", arm_in=142.8, max_weight_lb=200.0)],
        cg_envelope=env or CGEnvelope(
            vertices=[(1600, 83.0), (1950, 83.0), (2325, 87.0), (2325, 93.0), (1600, 93.0)]),
    )


AC = _aircraft()
load = st.floats(min_value=0, max_value=1000, allow_nan=False)
fuel = st.floats(min_value=0, max_value=60, allow_nan=False)


@SETTINGS
@given(f=load, r=load, bg=load, fu=fuel)
def test_wb_cg_between_extreme_arms(f, r, bg, fu):
    res = compute_weight_balance(AC, {"front_seats": f, "rear_seats": r, "baggage": bg}, fu)
    arms = [row.arm_in for row in res.rows if row.weight_lb > 0]
    assert math.isfinite(res.cg_in)
    assert min(arms) - 1e-9 <= res.cg_in <= max(arms) + 1e-9
    assert res.total_weight_lb == pytest.approx(1450 + f + r + bg + usg_to_lb(fu))


@SETTINGS
@given(f=load, r=load, bg=load, fu=fuel, station=st.sampled_from(
    ["front_seats", "rear_seats", "baggage"]), more=st.floats(min_value=0, max_value=500))
def test_wb_adding_weight_never_clears_overweight(f, r, bg, fu, station, more):
    loads = {"front_seats": f, "rear_seats": r, "baggage": bg}
    res = compute_weight_balance(AC, loads, fu)
    assume(not res.within_mtow)
    assert res.flag == Flag.NOGO
    heavier = dict(loads, **{station: loads[station] + more})
    res2 = compute_weight_balance(AC, heavier, fu)
    assert not res2.within_mtow
    assert res2.flag == Flag.NOGO
    res3 = compute_weight_balance(AC, loads, fu + 10)
    assert res3.flag == Flag.NOGO


@SETTINGS
@given(x=st.floats(min_value=0, max_value=1e6, allow_nan=False))
def test_kg_lb_round_trip(x):
    assert lb_to_kg(kg_to_lb(x)) == pytest.approx(x, rel=1e-12, abs=1e-12)
    assert kg_to_lb(lb_to_kg(x)) == pytest.approx(x, rel=1e-12, abs=1e-12)


@st.composite
def trapezoid(draw):
    """CG-envelope-like convex quadrilateral: light/heavy weight edges vertical."""
    w1 = draw(st.floats(min_value=1000, max_value=2000))
    w2 = w1 + draw(st.floats(min_value=50, max_value=1500))
    f1 = draw(st.floats(min_value=70, max_value=90))
    f2 = draw(st.floats(min_value=70, max_value=90))
    a1 = f1 + draw(st.floats(min_value=1, max_value=20))
    a2 = f2 + draw(st.floats(min_value=1, max_value=20))
    return [(w1, f1), (w2, f2), (w2, a2), (w1, a1)]


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


@SETTINGS
@given(verts=trapezoid(), px=st.floats(min_value=800, max_value=4000),
       py=st.floats(min_value=60, max_value=120))
def test_point_in_polygon_matches_half_planes(verts, px, py):
    env = CGEnvelope(vertices=verts)
    n = len(verts)
    crosses = [_cross(verts[i], verts[(i + 1) % n], (px, py)) for i in range(n)]
    # Skip points numerically on an edge (either answer is defensible there,
    # and the engine counts "on the limit" as inside).
    assume(all(abs(c) > 1e-6 for c in crosses))
    expected = all(c > 0 for c in crosses) or all(c < 0 for c in crosses)
    assert point_in_polygon(px, py, env) is expected


@SETTINGS
@given(verts=trapezoid(), weights=st.lists(st.floats(min_value=0.01, max_value=1), min_size=4,
                                           max_size=4))
def test_convex_combination_is_inside(verts, weights):
    s = sum(weights)
    px = sum(w * v[0] for w, v in zip(weights, verts)) / s
    py = sum(w * v[1] for w, v in zip(weights, verts)) / s
    assert point_in_polygon(px, py, CGEnvelope(vertices=verts))


# --- performance -----------------------------------------------------------------

@SETTINGS
@given(pa=st.floats(allow_nan=True, allow_infinity=True),
       oat=st.floats(allow_nan=True, allow_infinity=True))
def test_table_lookup_finite_or_none(pa, oat):
    out = table_lookup([0, 2000, 4000], [-10, 10, 30],
                       [[300, 320, 340], [340, 360, 380], [380, 400, 420]], pa, oat)
    assert out is None or (math.isfinite(out) and 300 <= out <= 420)


# --- models ---------------------------------------------------------------------

bad_number = st.one_of(st.just(float("nan")), st.just(float("inf")), st.just(float("-inf")),
                       st.floats(max_value=-1e-6, min_value=-1e9))


@SETTINGS
@given(value=bad_number, field=st.sampled_from(
    ["fuel_usg", "extra_fuel_usg", "load", "wind_speed_kt", "cruise_tas_kt", "distance_nm"]))
def test_flight_request_rejects_bad_values(value, field):
    d = demo_flight().model_dump(mode="json")
    if field == "load":
        d["load_lb"]["front_seats"] = value
    elif field in ("wind_speed_kt", "cruise_tas_kt"):
        d["route"][field] = value
    elif field == "distance_nm":
        d["route"]["legs"][0]["distance_nm"] = value
    else:
        d[field] = value
    with pytest.raises(ValidationError):
        FlightRequest.model_validate(d)


@SETTINGS
@given(value=bad_number, field=st.sampled_from(
    ["empty_weight_lb", "mtow_lb", "fuel_burn_gph", "usable_fuel_usg", "avgas_lb_per_usg"]))
def test_aircraft_rejects_bad_values(value, field):
    d = AC.model_dump()
    d[field] = value
    with pytest.raises(ValidationError):
        Aircraft.model_validate(d)


@SETTINGS
@given(value=st.sampled_from([float("nan"), float("inf"), float("-inf")]),
       field=st.sampled_from(["empty_arm_in", "fuel_arm_in"]))
def test_aircraft_rejects_non_finite_arms(value, field):
    d = AC.model_dump()
    d[field] = value
    with pytest.raises(ValidationError):
        Aircraft.model_validate(d)
