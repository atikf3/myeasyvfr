"""Differential test: Python engine (source of truth) vs the Rust port.

The Rust crate lives in ``engine-rs/`` and is exposed to Python as the
``vfr_engine_py`` extension (build: see ``engine-rs/README.md``). Without the
extension this whole module is skipped, so the normal suite does not need a
Rust toolchain.

Every case feeds the same raw inputs to both engines and compares the results
field by field:
  * floats: within 1e-9 relative (1e-9 absolute for values near 0); in
    practice the two engines agree bit for bit, since they evaluate the same
    expressions in the same order with the same libm;
  * flags, booleans, ``None``, strings (row labels, infeasible reasons,
    overload messages, "H.MM" times) and list order: exactly.

The inputs where Python once produced inf/NaN, crashed or printed nonsense
(W&B and nav-log overflow, an invalid default reserve, negative or huge hours,
performance formulas outside their domain) now give the same safe result in
both engines (see the "pinned edge cases" section at the end and
``engine-rs/README.md``); there are no remaining divergences.
"""

from __future__ import annotations

import math
import os
from dataclasses import asdict

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from app.engine import performance as py_perf
from app.engine.fuel import compute_fuel, hours_to_hhmm
from app.engine.navlog import compute_leg, compute_navlog
from app.engine.units import kg_to_lb, lb_to_kg, usg_to_lb
from app.engine.weight_balance import compute_weight_balance, point_in_polygon
from app.models.aircraft import Aircraft, CGEnvelope, Station
from app.models.briefing import Flag, worst
from app.models.flight import Leg

# Skipped without the extension, except where VFR_REQUIRE_RS=1 (the CI "Rust
# engine" job), so a broken build can never pass as "skipped".
if os.environ.get("VFR_REQUIRE_RS") == "1":
    import vfr_engine_py as rs
else:
    rs = pytest.importorskip("vfr_engine_py")

# Examples per function (>= 500); VFR_DIFF_EXAMPLES raises it for a longer soak.
N = int(os.environ.get("VFR_DIFF_EXAMPLES", "600"))
DIFF = settings(max_examples=N, deadline=None, database=None,
                suppress_health_check=[HealthCheck.too_slow])

# VFR_DIFF_EXACT=1 demands bit-identical floats (used to check the claim above).
EXACT = os.environ.get("VFR_DIFF_EXACT") == "1"
REL = 0.0 if EXACT else 1e-9
ABS = 0.0 if EXACT else 1e-9

NAN, INF = float("nan"), float("inf")


# --- comparison -------------------------------------------------------------------

def assert_same(py, r, path="result"):
    """Recursive structural equality with float tolerance."""
    if isinstance(py, bool) or isinstance(r, bool):
        assert py is r or py == r and type(py) is type(r), f"{path}: {py!r} != {r!r}"
    elif isinstance(py, float | int) and isinstance(r, float | int):
        assert math.isfinite(r), f"{path}: Rust returned non-finite {r!r}"
        assert math.isclose(py, r, rel_tol=REL, abs_tol=ABS), f"{path}: {py!r} != {r!r}"
    elif isinstance(py, dict):
        assert isinstance(r, dict), f"{path}: {r!r} is not a dict"
        assert set(py) == set(r), f"{path}: keys {sorted(py)} != {sorted(r)}"
        for k in py:
            assert_same(py[k], r[k], f"{path}.{k}")
    elif isinstance(py, list | tuple):
        assert isinstance(r, list | tuple), f"{path}: {r!r} is not a sequence"
        assert len(py) == len(r), f"{path}: length {len(py)} != {len(r)}"
        for i, (a, b) in enumerate(zip(py, r, strict=True)):
            assert_same(a, b, f"{path}[{i}]")
    else:
        assert py == r, f"{path}: {py!r} != {r!r}"


def py_leg_dict(res) -> dict:
    return asdict(res)


# --- strategies -------------------------------------------------------------------

def floats(lo, hi):
    return st.floats(min_value=lo, max_value=hi, allow_nan=False, allow_infinity=False)


BAD = st.sampled_from([NAN, INF, -INF, -1.0, -1e-9, 0.0, -0.0])


def mostly(valid, bad=BAD, bad_weight=1):
    """Valid values most of the time, invalid / edge values sometimes."""
    return st.one_of(*([valid] * 6), *([bad] * bad_weight))


angle = st.one_of(floats(0, 360), st.sampled_from([0.0, 90.0, 180.0, 270.0, 360.0]))
tas = mostly(st.one_of(floats(1, 400), st.sampled_from([50.0, 100.0])))
wind = mostly(st.one_of(floats(0, 400), st.sampled_from([0.0, 50.0, 100.0])))
dist = mostly(floats(0.01, 2000))
magvar = mostly(floats(-180, 180), bad=st.sampled_from([NAN, INF, -INF]))
burn = mostly(floats(0, 50))
angle_or_bad = mostly(angle, bad=st.sampled_from([NAN, INF, -INF]))


# --- units + flags ----------------------------------------------------------------

@DIFF
@given(x=floats(0, 1e6), density=floats(0.1, 10))
def test_units(x, density):
    assert_same(kg_to_lb(x), rs.kg_to_lb(x))
    assert_same(lb_to_kg(x), rs.lb_to_kg(x))
    assert_same(usg_to_lb(x), rs.usg_to_lb(x))
    assert_same(usg_to_lb(x, density), rs.usg_to_lb(x, density))


@DIFF
@given(flags=st.lists(st.sampled_from(list(Flag)), max_size=8))
def test_flag_worst_and_severity(flags):
    assert rs.flag_worst([f.value for f in flags]) == worst(flags).value
    for f in flags:
        assert rs.flag_severity(f.value) == f.severity


# --- nav log ----------------------------------------------------------------------

@DIFF
@given(tc=angle_or_bad, d=dist, v=tas, wd=angle_or_bad, ws=wind, mv=magvar, b=burn,
       tie=st.sampled_from([None, "head", "cross", "equal"]))
def test_compute_leg(tc, d, v, wd, ws, mv, b, tie):
    # Steer some cases onto the feasibility boundaries.
    if tie and all(math.isfinite(x) for x in (tc, v)) and v > 0:
        if tie == "head":
            wd, ws = tc, v  # headwind == TAS -> GS 0
        elif tie == "cross":
            wd, ws = (tc + 90.0) % 360.0, v  # crosswind == TAS
        else:
            ws = v
    leg = Leg.model_construct(from_wp="A", to_wp="B", true_course_deg=tc, distance_nm=d)
    py = py_leg_dict(compute_leg(leg, v, wd, ws, mv, b))
    r = rs.compute_leg("A", "B", tc, d, v, wd, ws, mv, b)
    # Course and distance are echoes of the (possibly invalid) raw input.
    for key, raw in (("true_course_deg", tc), ("distance_nm", d)):
        for out in (py, r):
            echoed = out.pop(key)
            assert echoed == raw or (math.isnan(echoed) and math.isnan(raw))
    assert_same(py, r)


@DIFF
@given(legs=st.lists(st.tuples(angle, floats(0.01, 500)), min_size=1, max_size=8),
       v=tas, wd=angle_or_bad, ws=wind, mv=magvar, b=burn)
def test_compute_navlog(legs, v, wd, ws, mv, b):
    models = [Leg(from_wp=f"W{i}", to_wp=f"W{i + 1}", true_course_deg=tc, distance_nm=d)
              for i, (tc, d) in enumerate(legs)]
    nav = compute_navlog(models, v, wd, ws, mv, b)
    r = rs.compute_navlog([(m.from_wp, m.to_wp, m.true_course_deg, m.distance_nm)
                           for m in models], v, wd, ws, mv, b)
    py = {
        "legs": [py_leg_dict(x) for x in nav.legs],
        "total_distance_nm": nav.total_distance_nm,
        "total_ete_min": nav.total_ete_min,
        "total_fuel_usg": nav.total_fuel_usg,
        "total_time_h": nav.total_time_h,
        "feasible": nav.feasible,
    }
    assert_same(py, r)
    assert isinstance(rs.hours_to_hhmm(r["total_time_h"]), str)


# --- fuel -------------------------------------------------------------------------

# Finite inputs whose results overflow: both engines give the zeroed NOGO
# table with "<quantity> (not finite)" reasons (Python fix ebf8c82).
HUGE_OR_SUBNORMAL = st.sampled_from([5e-324, 2.225073858507e-311, 1e-307, 1e308, 1.7e308])


def fuel_arg(valid):
    return st.one_of(*([valid] * 8), st.none(), BAD, st.sampled_from([-3.0]))


def py_fuel_dict(f) -> dict:
    return {
        "rows": [{"label": r.label, "time_h": r.time_h, "usg": r.usg,
                  "time_hhmm": r.time_hhmm} for r in f.rows],
        "block_usg": f.block_usg,
        "block_time_h": f.block_time_h,
        "usable_fuel_usg": f.usable_fuel_usg,
        "sufficient": f.sufficient,
        "flag": f.flag.value,
        "reserve_below_default": f.reserve_below_default,
        "default_reserve_time_h": f.default_reserve_time_h,
        "default_reserve_invalid": f.default_reserve_invalid,
        "invalid_inputs": f.invalid_inputs,
    }


@DIFF
@given(b=fuel_arg(st.one_of(floats(0, 50), HUGE_OR_SUBNORMAL)),
       usable=fuel_arg(floats(0, 200)),
       trip=fuel_arg(st.one_of(floats(0, 20), HUGE_OR_SUBNORMAL)), altn=fuel_arg(floats(0, 5)),
       res=fuel_arg(st.one_of(floats(0, 2), st.sampled_from([0.5, 0.5 - 1e-9, 0.5 - 2e-9]))),
       extra=fuel_arg(floats(0, 50)),
       default=st.one_of(st.none(), floats(0, 2), st.just(0.5),
                         st.sampled_from([NAN, -1.0, INF, -INF])))
def test_compute_fuel(b, usable, trip, altn, res, extra, default):
    py = compute_fuel(b, usable, trip, altn, res, extra, default_reserve_time_h=default)
    r = rs.compute_fuel(b, usable, trip, altn, res, extra, default)
    assert_same(py_fuel_dict(py), r)


@DIFF
@given(h=st.one_of(st.none(), st.sampled_from([NAN, INF, -INF, -0.0, -1.5, 1e6, 1e6 + 1.0,
                                               1e300, 1.7e308]),
                   floats(-100, 0), floats(0, 1e6), floats(0, 1e308),
                   st.integers(0, 10_000).map(lambda k: k / 120.0),  # half-minute ties
                   st.integers(0, 10_000).map(lambda k: (k + 0.5) / 60.0)))
def test_hours_to_hhmm(h):
    assert rs.hours_to_hhmm(h) == hours_to_hhmm(h)


# --- weight & balance -------------------------------------------------------------

@st.composite
def trapezoid(draw):
    w1 = draw(floats(1000, 2000))
    w2 = w1 + draw(floats(50, 1500))
    f1, f2 = draw(floats(70, 90)), draw(floats(70, 90))
    a1, a2 = f1 + draw(floats(1, 20)), f2 + draw(floats(1, 20))
    return [(w1, f1), (w2, f2), (w2, a2), (w1, a1)]


STATION_NAMES = ["front_seats", "rear_seats", "baggage", "baggage_2", "pilot"]
UNKNOWN_NAMES = ["bagage", "Front_seats", "x", "zz"]


@st.composite
def aircraft(draw):
    names = draw(st.lists(st.sampled_from(STATION_NAMES), unique=True, max_size=5))
    stations = [Station(name=n, arm_in=draw(floats(-50, 200)),
                        max_weight_lb=draw(st.one_of(st.none(), floats(0, 400))))
                for n in names]
    env = draw(trapezoid())
    return Aircraft(
        registration="HB-TST", type="test",
        empty_weight_lb=draw(floats(500, 2000)), empty_arm_in=draw(floats(70, 100)),
        mtow_lb=draw(floats(1000, 3500)), fuel_burn_gph=9.0,
        usable_fuel_usg=48.0, fuel_arm_in=draw(floats(-20, 150)),
        avgas_lb_per_usg=draw(st.one_of(st.just(6.0), floats(5, 7))),
        stations=stations, cg_envelope=CGEnvelope(vertices=env),
    )


load_value = st.one_of(*([floats(0, 1500)] * 6), BAD, st.just(0.0))


@st.composite
def wb_case(draw):
    ac = draw(aircraft())
    keys = draw(st.lists(st.sampled_from(STATION_NAMES + UNKNOWN_NAMES), unique=True,
                         max_size=6))
    loads = {k: draw(load_value) for k in keys}
    fuel = draw(st.one_of(*([floats(0, 80)] * 6), BAD, st.sampled_from([1e308, 1.7e308])))
    return ac, loads, fuel


def py_wb_dict(res) -> dict:
    return {
        "rows": [{"name": r.name, "weight_lb": r.weight_lb, "arm_in": r.arm_in,
                  "moment_in_lb": r.moment_in_lb} for r in res.rows],
        "total_weight_lb": res.total_weight_lb,
        "total_moment_in_lb": res.total_moment_in_lb,
        "cg_in": res.cg_in,
        "mtow_lb": res.mtow_lb,
        "within_mtow": res.within_mtow,
        "within_envelope": res.within_envelope,
        "station_overloads": res.station_overloads,
        "flag": res.flag.value,
        "unknown_stations": res.unknown_stations,
        "invalid_loads": res.invalid_loads,
        "cg_determined": res.cg_determined,
        "over_by_lb": res.over_by_lb,
    }


@DIFF
@given(case=wb_case())
def test_compute_weight_balance(case):
    ac, loads, fuel = case
    py = py_wb_dict(compute_weight_balance(ac, loads, fuel))
    r = rs.compute_weight_balance(ac.model_dump(), loads, fuel)
    assert_same(py, r)


@DIFF
@given(case=wb_case(), target=st.sampled_from(["mtow", "fwd", "aft"]),
       eps=st.sampled_from([0.0, 1e-7, -1e-7, 1e-5, -1e-5]))
def test_weight_balance_at_limits(case, target, eps):
    """Loads that land (almost) exactly on MTOW / an envelope edge."""
    ac, _, _ = case
    if target == "mtow":
        room = ac.mtow_lb - ac.empty_weight_lb + eps
        loads = {ac.stations[0].name: room} if ac.stations and room >= 0 else {}
        fuel = 0.0
    else:
        loads, fuel = {}, 0.0
        # Move the empty aircraft onto a vertex weight of the envelope (CG unchanged).
        w, _ = ac.cg_envelope.vertices[0 if target == "fwd" else 2]
        if ac.stations and w + eps > ac.empty_weight_lb:
            loads = {ac.stations[0].name: w + eps - ac.empty_weight_lb}
    py = py_wb_dict(compute_weight_balance(ac, loads, fuel))
    r = rs.compute_weight_balance(ac.model_dump(), loads, fuel)
    assert_same(py, r)


@st.composite
def boundary_point(draw, verts):
    """A vertex, an edge midpoint, a point just off an edge, or anywhere."""
    i = draw(st.integers(0, len(verts) - 1))
    (x1, y1), (x2, y2) = verts[i], verts[(i + 1) % len(verts)]
    t = draw(st.sampled_from([0.0, 0.5, 1.0, 0.25]))
    off = draw(st.sampled_from([0.0, 1e-10, -1e-10, 1e-6, -1e-6]))
    kind = draw(st.sampled_from(["edge", "free"]))
    if kind == "free":
        return draw(floats(800, 4000)), draw(floats(60, 120))
    return x1 + t * (x2 - x1) + off, y1 + t * (y2 - y1) + off


@DIFF
@given(data=st.data(), verts=trapezoid())
def test_point_in_polygon(data, verts):
    env = CGEnvelope(vertices=verts)
    px, py_ = data.draw(boundary_point(env.vertices))
    assert rs.point_in_polygon(px, py_, verts) is point_in_polygon(px, py_, env)


GRID = st.tuples(st.sampled_from([0.0, 1.0, 2.0, -1.0]), st.sampled_from([0.0, 1.0, 2.0]))


@DIFF
@given(raw=st.one_of(
    st.lists(GRID, max_size=8),
    trapezoid().map(lambda v: [*v, v[0]]),  # explicit closing vertex
    trapezoid().map(lambda v: [v[0], *v]),  # consecutive duplicate
    trapezoid().map(lambda v: [v[0], v[2], v[1], v[3]]),  # bow-tie
    st.lists(st.tuples(floats(-1e3, 1e3), floats(-1e3, 1e3)), min_size=3, max_size=6),
))
def test_cg_envelope_validation(raw):
    try:
        expected = [tuple(p) for p in CGEnvelope(vertices=raw).vertices]
    except ValidationError:
        expected = None
    try:
        got = [tuple(p) for p in rs.validate_cg_envelope(raw)]
    except ValueError:
        got = None
    assert got == expected


# --- performance ------------------------------------------------------------------

@DIFF
@given(elev=floats(-1500, 15000), qnh=floats(900, 1100), oat=floats(-60, 60),
       pa=floats(-2000, 30000))
def test_isa_pressure_density_altitude(elev, qnh, oat, pa):
    assert_same(py_perf.isa_temp_c(pa), rs.isa_temp_c(pa))
    assert_same(py_perf.pressure_altitude_ft(elev, qnh), rs.pressure_altitude_ft(elev, qnh))
    assert_same(py_perf.density_altitude_ft(pa, oat), rs.density_altitude_ft(pa, oat))


@st.composite
def perf_table(draw):
    def axis(start, step_max):
        n = draw(st.integers(1, 5))
        steps = draw(st.lists(floats(1, step_max), min_size=n - 1, max_size=n - 1))
        out = [draw(start)]
        for s in steps:
            out.append(out[-1] + s)
        return out
    pas = axis(floats(-1000, 2000), 3000)
    temps = axis(floats(-30, 10), 25)
    vals = [[draw(floats(0, 2000)) for _ in temps] for _ in pas]
    return pas, temps, vals


@DIFF
@given(table=perf_table(), data=st.data())
def test_table_lookup(table, data):
    pas, temps, vals = table
    pick = st.one_of(st.sampled_from(pas), floats(pas[0] - 500, pas[-1] + 500),
                     st.sampled_from([NAN, INF, -INF]))
    pick_t = st.one_of(st.sampled_from(temps), floats(temps[0] - 10, temps[-1] + 10),
                       st.sampled_from([NAN, INF]))
    pa, oat = data.draw(pick), data.draw(pick_t)
    py = py_perf.table_lookup(pas, temps, vals, pa, oat)
    r = rs.table_lookup(pas, temps, vals, pa, oat)
    if py is None:
        assert r is None
    else:
        assert_same(py, r)


# --- pinned edge cases: both engines return the same safe result -----------------

@pytest.mark.parametrize("args, reasons", [
    ((1e308, 48.0, 10.0), ["trip (not finite)", "minimum (not finite)",
                           "block (not finite)"]),
    # Subnormal burn: extra / burn = inf. Python used to read OK here with an
    # infinite block time (found by the Rust differential soak; fixed ebf8c82).
    ((2.225073858507e-311, 1.0, 0.0, 0.0, 0.0, 1.0),
     ["extra_time (not finite)", "block_time (not finite)"]),
])
def test_fuel_overflow_is_nogo_in_both(args, reasons):
    py = compute_fuel(*args)
    r = rs.compute_fuel(*args)
    assert py.flag == Flag.NOGO
    assert py.invalid_inputs == reasons
    assert_same(py_fuel_dict(py), r)


def _hb_tst(**kw):
    return Aircraft(registration="HB-TST", type="t", empty_weight_lb=1450, empty_arm_in=87,
                    mtow_lb=2325, fuel_burn_gph=9, usable_fuel_usg=48, fuel_arm_in=95,
                    stations=kw.get("stations", []),
                    cg_envelope=CGEnvelope(vertices=[(1600, 83), (2325, 87),
                                                     (2325, 93), (1600, 93)]))


@pytest.mark.parametrize("loads, fuel", [({}, 1e308), ({}, 1.7e308)])
def test_wb_overflow_is_clean_nogo_in_both(loads, fuel):
    ac = _hb_tst()
    py = py_wb_dict(compute_weight_balance(ac, loads, fuel))
    r = rs.compute_weight_balance(ac.model_dump(), loads, fuel)
    assert py["flag"] == "NOGO"
    assert py["invalid_loads"] == ["total (not finite)"]
    assert py["total_weight_lb"] == 0.0
    assert py["cg_in"] == 0.0
    assert_same(py, r)


@pytest.mark.parametrize("default", [NAN, -1.0, INF, -INF])
def test_invalid_default_reserve_is_caution_in_both(default):
    py = compute_fuel(9, 48, 1.0, default_reserve_time_h=default)
    r = rs.compute_fuel(9, 48, 1.0, default_reserve_time_h=default)
    assert py.flag == Flag.CAUTION
    assert py.default_reserve_invalid
    assert not py.reserve_below_default
    assert py.default_reserve_time_h is None
    assert_same(py_fuel_dict(py), r)
    # Insufficient fuel stays NOGO.
    assert compute_fuel(9, 1, 1.0, default_reserve_time_h=default).flag == Flag.NOGO


@pytest.mark.parametrize("hours", [-1.5, -1e-9, 1e6 + 1.0, 1e300, 1.7e308, NAN, INF, -INF])
def test_hours_to_hhmm_unusable_renders_dash_in_both(hours):
    assert hours_to_hhmm(hours) == "—"
    assert rs.hours_to_hhmm(hours) == "—"


@pytest.mark.parametrize("elev, qnh, oat, pa", [
    (146000.0, 1013.25, 15.0, 0.0),      # elevation above the formula's ceiling
    (0.0, 1013.25, -273.15, 0.0),        # absolute zero: ZeroDivisionError in Python
    (0.0, 1013.25, -300.0, 0.0),         # below absolute zero
    (0.0, 1013.25, 15.0, 150000.0),      # pressure altitude above the ceiling
    (0.0, -1013.25, 15.0, 0.0),          # negative QNH
    (1e300, 1013.25, 15.0, 1e300),
    (NAN, 1013.25, NAN, NAN),
    (INF, INF, INF, INF),
])
def test_performance_outside_domain_is_none_in_both(elev, qnh, oat, pa):
    for py, r in (
        (py_perf.isa_temp_c(pa), rs.isa_temp_c(pa)),
        (py_perf.pressure_altitude_ft(elev, qnh), rs.pressure_altitude_ft(elev, qnh)),
        (py_perf.density_altitude_ft(pa, oat), rs.density_altitude_ft(pa, oat)),
    ):
        assert py is None or isinstance(py, float)
        assert (py is None) == (r is None)
        if py is not None:
            assert_same(py, r)


@pytest.mark.parametrize("dists", [[1.7e308, 1.7e308], [1e308] * 3])
def test_navlog_distance_overflow_matches(dists):
    # Every leg is flyable (TAS 1e300), but the distance sum is inf: the
    # distance and every total are None and the route is not flyable.
    legs = [Leg(from_wp="A", to_wp="B", true_course_deg=0, distance_nm=d) for d in dists]
    nav = compute_navlog(legs, 1e300, 0.0, 0.0, 0.0, 9.0)
    r = rs.compute_navlog([("A", "B", 0.0, d) for d in dists], 1e300, 0.0, 0.0, 0.0, 9.0)
    assert all(leg.feasible for leg in nav.legs)
    assert nav.total_distance_nm is None
    assert r["total_distance_nm"] is None
    assert nav.total_ete_min is None
    assert nav.total_fuel_usg is None
    assert r["total_ete_min"] is None
    assert r["total_fuel_usg"] is None
    assert not nav.feasible
    assert not r["feasible"]


def test_navlog_sum_overflow_matches():
    # Every leg finite, distance sum finite, but the ETE sum overflows: totals
    # None and the route is not flyable in both engines.
    legs = [Leg(from_wp="A", to_wp="B", true_course_deg=0, distance_nm=1e306)] * 2
    nav = compute_navlog(legs, 1.0, 0.0, 0.5, 0.0, 9.0)
    r = rs.compute_navlog([("A", "B", 0.0, 1e306)] * 2, 1.0, 0.0, 0.5, 0.0, 9.0)
    assert not nav.feasible
    assert nav.total_ete_min is None
    assert not r["feasible"]
    assert r["total_ete_min"] is None


WILD = st.one_of(st.floats(allow_nan=True, allow_infinity=True),
                st.sampled_from([NAN, INF, -INF, 0.0, -0.0, 1e300, -1e300]))


@DIFF
@given(elev=WILD,
       qnh=WILD,
       oat=st.one_of(WILD,
                     st.sampled_from([-273.15, -273.150000001])),
       pa=WILD)
def test_performance_whole_float_range(elev, qnh, oat, pa):
    """Never complex / NaN / inf / a raise: a finite float or None, same in both."""
    for py, r in (
        (py_perf.isa_temp_c(pa), rs.isa_temp_c(pa)),
        (py_perf.pressure_altitude_ft(elev, qnh), rs.pressure_altitude_ft(elev, qnh)),
        (py_perf.density_altitude_ft(pa, oat), rs.density_altitude_ft(pa, oat)),
    ):
        assert py is None or (isinstance(py, float) and math.isfinite(py))
        assert (py is None) == (r is None), (py, r)
        if py is not None:
            assert_same(py, r)
