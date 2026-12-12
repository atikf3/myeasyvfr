"""Fuel engine tests (spec section 12.4): reproduce the club table, 30min@9gph=4.5USG."""

import math

import pytest

from app.engine.fuel import compute_fuel, hours_to_hhmm
from app.models.briefing import Flag


def test_reserve_30min_at_9gph_is_4_5_usg():
    # Spec sanity check (section 6.2).
    res = compute_fuel(burn_gph=9.0, usable_fuel_usg=48, trip_time_h=1.0)
    assert res.row("Reserve").usg == pytest.approx(4.5)


def test_table_formulas():
    res = compute_fuel(
        burn_gph=9.0,
        usable_fuel_usg=48,
        trip_time_h=2.0,
        alternate_time_h=0.5,
        reserve_time_h=0.5,
        extra_usg=3.0,
    )
    assert res.row("Trip").usg == pytest.approx(18.0)
    assert res.row("Alternate").usg == pytest.approx(4.5)
    assert res.row("Reserve").usg == pytest.approx(4.5)
    assert res.row("Minimum").usg == pytest.approx(27.0)
    assert res.row("Extra").usg == pytest.approx(3.0)
    assert res.row("Block").usg == pytest.approx(30.0)
    assert res.block_usg == pytest.approx(30.0)


def test_block_within_usable_is_ok():
    res = compute_fuel(burn_gph=9.0, usable_fuel_usg=48, trip_time_h=2.0)
    assert res.sufficient
    assert res.flag == Flag.OK


def test_block_exceeds_usable_is_nogo():
    res = compute_fuel(burn_gph=9.0, usable_fuel_usg=10, trip_time_h=2.0, extra_usg=5)
    assert not res.sufficient
    assert res.flag == Flag.NOGO


def test_negative_extra_clamped_to_zero():
    res = compute_fuel(burn_gph=9.0, usable_fuel_usg=48, trip_time_h=1.0, extra_usg=-5)
    assert res.row("Extra").usg == 0.0


def test_hhmm_formatting():
    assert hours_to_hhmm(0.5) == "0.30"
    assert hours_to_hhmm(1.5) == "1.30"
    assert hours_to_hhmm(2.25) == "2.15"
    assert hours_to_hhmm(1.0) == "1.00"


def test_subnormal_burn_never_reads_ok_with_infinite_time():
    # Found by the Rust differential soak: burn 5e-324 passed "> 0" validation,
    # extra / burn overflowed to inf, and the table read OK with block time inf.
    r = compute_fuel(burn_gph=5e-324, usable_fuel_usg=48.0, trip_time_h=1.0,
                     extra_usg=5.0)
    assert r.flag == Flag.NOGO
    assert r.invalid_inputs
    assert all(math.isfinite(x) for x in (r.block_usg, r.block_time_h))


def test_overflowing_trip_time_is_nogo_not_inf():
    r = compute_fuel(burn_gph=1e308, usable_fuel_usg=48.0, trip_time_h=10.0)
    assert r.flag == Flag.NOGO
    assert "trip (not finite)" in r.invalid_inputs
