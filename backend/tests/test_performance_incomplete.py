"""Performance section: distances not computed -> INCOMPLETE (owner decision)."""

from __future__ import annotations

from app.assemble.sections.performance import _performance_section
from app.models.aircraft import AircraftPerformance, PerformanceTable
from app.models.briefing import Flag
from app.models.weather import MetarDecoded

# Synthetic grid for the tests, NOT real aircraft data.
_TABLE = PerformanceTable(
    weight_lb=2000, pressure_altitudes_ft=[0, 5000], temperatures_c=[0, 30],
    distances_m=[[300, 350], [400, 450]], source="test grid")
_PROFILE = type("P", (), {"source": None})()
_ROLES = {"LSGL": "dep", "LSGG": "dest"}


def _route():
    return type("R", (), {"departure": "LSGL", "destination": "LSGG"})()


def _metar(icao: str) -> MetarDecoded:
    return MetarDecoded(icao=icao, raw="x", elevation_ft=1411.0, qnh_hpa=1013.0, temp_c=15.0)


def _ac(table=_TABLE):
    return type("A", (), {"performance": AircraftPerformance(
        takeoff_distance_50ft=table, landing_distance_50ft=table)})()


def _section(ac, metars, weight=None):
    return _performance_section(ac, _PROFILE, _route(), metars, _ROLES,
                                takeoff_weight_lb=weight)


def _distance_rows(sec):
    return [i for i in sec.items if " dist. " in i["label"]]


def test_no_afm_tables_is_incomplete_not_info():
    sec = _section(type("A", (), {"performance": None})(), [_metar("LSGL"), _metar("LSGG")])
    assert sec.flag == Flag.INCOMPLETE
    assert all(r["flag"] == "INCOMPLETE" for r in _distance_rows(sec))
    assert "manually against the AFM" in _distance_rows(sec)[0]["note"]


def test_missing_metar_conditions_with_tables_is_incomplete():
    sec = _section(_ac(), [_metar("LSGL")])  # no METAR for the destination
    rows = _distance_rows(sec)
    assert sec.flag == Flag.INCOMPLETE
    assert rows[0]["value"].endswith(" m")
    assert rows[1]["value"] == "not computed"
    assert rows[1]["flag"] == "INCOMPLETE"


def test_all_computed_stays_info():
    sec = _section(_ac(), [_metar("LSGL"), _metar("LSGG")], weight=1900)
    assert sec.flag == Flag.INFO


def test_weight_below_table_uses_the_table_and_says_so():
    sec = _section(_ac(), [_metar("LSGL"), _metar("LSGG")], weight=1800)
    row = _distance_rows(sec)[0]
    assert row["value"].endswith(" m")
    assert "conservative" in row["note"]
    assert "1,800 lb" in row["note"]


def test_weight_equal_to_table_has_no_conservative_remark():
    sec = _section(_ac(), [_metar("LSGL"), _metar("LSGG")], weight=2000)
    assert "conservative" not in _distance_rows(sec)[0]["note"]


def test_weight_above_table_is_incomplete():
    sec = _section(_ac(), [_metar("LSGL"), _metar("LSGG")], weight=2001)
    rows = _distance_rows(sec)
    assert sec.flag == Flag.INCOMPLETE
    assert rows[0]["value"] == "weight beyond AFM table"
    assert rows[1]["value"] == "weight beyond AFM table"


def test_outside_table_remains_caution():
    hot = MetarDecoded(icao="LSGG", raw="x", elevation_ft=1411.0, qnh_hpa=1013.0, temp_c=45.0)
    sec = _section(_ac(), [_metar("LSGL"), hot])
    assert sec.flag == Flag.CAUTION
