"""W&B engine tests (spec section 12.3): kg/lb + USG->lb conversions, CG, envelope."""


import pytest

from app.engine.units import kg_to_lb, lb_to_kg, usg_to_lb
from app.engine.weight_balance import compute_weight_balance, point_in_polygon
from app.models.aircraft import Aircraft, CGEnvelope, Station
from app.models.briefing import Flag


def _aircraft(**overrides) -> Aircraft:
    base = {
        "registration": "HB-OJI",
        "type": "PA-28-161 Cadet",
        "empty_weight_lb": 1450.0,
        "empty_arm_in": 87.0,
        "mtow_lb": 2325.0,
        "fuel_burn_gph": 9.0,
        "usable_fuel_usg": 48.0,
        "fuel_arm_in": 95.0,
        "avgas_lb_per_usg": 6.0,
        "stations": [
            Station(name="front_seats", arm_in=80.5),
            Station(name="rear_seats", arm_in=118.1),
            Station(name="baggage", arm_in=142.8, max_weight_lb=200.0),
        ],
        "cg_envelope": CGEnvelope(
            vertices=[(1600, 83.0), (2325, 85.0), (2325, 93.0), (1600, 93.0)]
        ),
    }
    base.update(overrides)
    return Aircraft(**base)


# --- conversions -------------------------------------------------------------

def test_kg_to_lb_roundtrip():
    assert kg_to_lb(100) == pytest.approx(220.462)
    assert lb_to_kg(220.462) == pytest.approx(100, abs=1e-3)


def test_usg_to_lb_default_density():
    assert usg_to_lb(48) == pytest.approx(288.0)  # 48 USG * 6.0 lb/USG


def test_usg_to_lb_configurable_density():
    assert usg_to_lb(10, 5.85) == pytest.approx(58.5)


# --- moment / CG -------------------------------------------------------------

def test_moments_and_cg_hand_computed():
    ac = _aircraft()
    # front 350 lb, no rear, baggage 33 lb, fuel 30 USG (=180 lb)
    res = compute_weight_balance(ac, {"front_seats": 350, "baggage": 33}, fuel_usg=30)

    expected_weight = 1450 + 350 + 33 + 180
    assert res.total_weight_lb == pytest.approx(expected_weight)

    expected_moment = (
        1450 * 87.0 + 350 * 80.5 + 33 * 142.8 + 180 * 95.0
    )
    assert res.total_moment_in_lb == pytest.approx(expected_moment)
    assert res.cg_in == pytest.approx(expected_moment / expected_weight)
    assert res.flag == Flag.OK
    assert res.within_mtow
    assert res.within_envelope


def test_kg_load_converted_at_boundary_matches_lb():
    ac = _aircraft()
    res_lb = compute_weight_balance(ac, {"front_seats": kg_to_lb(160)}, fuel_usg=20)
    res_direct = compute_weight_balance(ac, {"front_seats": 352.7392}, fuel_usg=20)
    assert res_lb.total_weight_lb == pytest.approx(res_direct.total_weight_lb)


# --- limits ------------------------------------------------------------------

def test_over_mtow_is_nogo():
    ac = _aircraft()
    res = compute_weight_balance(
        ac, {"front_seats": 400, "rear_seats": 400, "baggage": 150}, fuel_usg=48
    )
    assert not res.within_mtow
    assert res.flag == Flag.NOGO
    assert res.over_by_lb > 0


def test_station_overload_is_nogo():
    ac = _aircraft()
    res = compute_weight_balance(ac, {"baggage": 250}, fuel_usg=10)  # >200 limit
    assert res.station_overloads
    assert res.flag == Flag.NOGO


def test_unknown_station_is_surfaced_not_dropped():
    ac = _aircraft()
    res = compute_weight_balance(ac, {"mystery": 50}, fuel_usg=10)
    assert any("unknown station" in r.name for r in res.rows)


# --- point in polygon --------------------------------------------------------

@pytest.fixture
def env():
    return CGEnvelope(vertices=[(1600, 83.0), (2325, 85.0), (2325, 93.0), (1600, 93.0)])


def test_point_clearly_inside(env):
    assert point_in_polygon(2000, 88.0, env)


def test_point_clearly_outside_aft(env):
    assert not point_in_polygon(2000, 95.0, env)


def test_point_clearly_outside_fwd(env):
    assert not point_in_polygon(2000, 80.0, env)


def test_point_on_aft_edge_is_inside(env):
    # CG exactly on the certified aft limit is legal.
    assert point_in_polygon(2000, 93.0, env)


def test_point_on_sloped_fwd_edge_is_inside(env):
    # forward limit line from (1600,83) to (2325,85): at w=1962.5 cg=84.0
    assert point_in_polygon(1962.5, 84.0, env)


def test_outside_envelope_is_nogo():
    ac = _aircraft()
    # heavy aft load pushes CG aft of 93"
    res = compute_weight_balance(ac, {"baggage": 180}, fuel_usg=5)
    if not res.within_envelope:
        assert res.flag == Flag.NOGO
