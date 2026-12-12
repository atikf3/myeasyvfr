"""Performance engine: ISA pressure/density altitude and AFM table lookup."""

import pytest
from pydantic import ValidationError

from app.engine.performance import (
    density_altitude_ft,
    isa_temp_c,
    pressure_altitude_ft,
    table_lookup,
)
from app.models.aircraft import PerformanceTable


def test_pressure_altitude_equals_elevation_at_standard_pressure():
    assert pressure_altitude_ft(0, 1013.25) == pytest.approx(0, abs=0.5)
    assert pressure_altitude_ft(2041, 1013.25) == pytest.approx(2041, abs=1)


def test_pressure_altitude_rises_about_27ft_per_hpa_below_standard():
    per_hpa = pressure_altitude_ft(0, 1003.25) / 10
    assert 26 < per_hpa < 29
    assert pressure_altitude_ft(1585, 1023.25) < 1585  # high pressure: PA below elevation


def test_density_altitude_equals_pressure_altitude_at_isa_temperature():
    for pa in (0, 2000, 5000, 8000):
        assert density_altitude_ft(pa, isa_temp_c(pa)) == pytest.approx(pa, abs=40)


def test_density_altitude_follows_the_120ft_per_degree_rule_of_thumb():
    pa = 5000
    dev = 20  # ISA +20
    da = density_altitude_ft(pa, isa_temp_c(pa) + dev)
    assert (da - pa) / dev == pytest.approx(120, rel=0.10)
    assert density_altitude_ft(pa, isa_temp_c(pa) - 10) < pa  # cold day: below PA


GRID = {"pressure_altitudes_ft": [0, 2000, 4000], "temperatures_c": [0, 20, 40],
        "values": [[400, 450, 500], [450, 500, 560], [500, 560, 630]]}


def test_table_lookup_exact_on_grid_and_bilinear_between():
    assert table_lookup(**GRID, pressure_altitude=2000, oat_c=20) == 500
    assert table_lookup(**GRID, pressure_altitude=0, oat_c=0) == 400
    assert table_lookup(**GRID, pressure_altitude=4000, oat_c=40) == 630
    # centre of the lower-left cell: mean of its four corners
    assert table_lookup(**GRID, pressure_altitude=1000, oat_c=10) == pytest.approx(450)


@pytest.mark.parametrize("pa, oat", [(-100, 10), (4001, 10), (1000, -1), (1000, 41)])
def test_table_lookup_never_extrapolates(pa, oat):
    assert table_lookup(**GRID, pressure_altitude=pa, oat_c=oat) is None


def test_performance_table_rejects_malformed_grids():
    good = {"weight_lb": 2325, "pressure_altitudes_ft": [0, 2000], "temperatures_c": [0, 20],
            "distances_m": [[400, 450], [450, 500]], "source": "test"}
    PerformanceTable(**good)
    with pytest.raises(ValidationError):
        PerformanceTable(**{**good, "temperatures_c": [20, 0]})  # not ascending
    with pytest.raises(ValidationError):
        PerformanceTable(**{**good, "distances_m": [[400, 450]]})  # missing row
    with pytest.raises(ValidationError):
        PerformanceTable(**{**good, "distances_m": [[400], [450, 500]]})  # short row
