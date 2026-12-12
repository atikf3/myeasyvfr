"""Minima / GO-NO-GO engine tests (spec section 6.4): explainable, banded flags."""

import math
from datetime import UTC, datetime, timedelta

import pytest

from app.engine.minima import evaluate, evaluate_station, wx_components
from app.models.briefing import Flag
from app.models.weather import CloudLayer, MetarDecoded
from tests.taf_fixtures import make_taf

THRESHOLDS = {
    "visibility_min_km": 10,
    "ceiling_min_ft_agl": 1500,
    "wind_max_kt": 20,
    "crosswind_max_kt": 12,
    "gust_spread_max_kt": 10,
    "phenomena_nogo": ["TS", "FZRA", "FG"],
    "phenomena_caution": ["BR", "RA"],
    "bands": {
        "visibility_caution_km": 15,
        "ceiling_caution_ft_agl": 2500,
        "wind_caution_kt": 15,
        "crosswind_caution_kt": 8,
    },
}


def _metar(**kw) -> MetarDecoded:
    base = dict(icao="LSGL", raw="TEST", visibility_km=20, clouds=[],  # noqa: C408
                wind_dir_deg=270, wind_speed_kt=5, phenomena=[])
    base.update(kw)
    return MetarDecoded(**base)


def _flag_for(rows, label_contains):
    return next(r.flag for r in rows if label_contains in r.label)


def test_good_weather_all_ok():
    rows = evaluate_station(_metar(), THRESHOLDS)
    assert _flag_for(rows, "visibility") == Flag.OK
    assert _flag_for(rows, "wind") == Flag.OK


def test_low_visibility_nogo():
    rows = evaluate_station(_metar(visibility_km=8), THRESHOLDS)
    assert _flag_for(rows, "visibility") == Flag.NOGO


def test_visibility_caution_band():
    rows = evaluate_station(_metar(visibility_km=12), THRESHOLDS)
    assert _flag_for(rows, "visibility") == Flag.CAUTION


def test_low_ceiling_nogo():
    rows = evaluate_station(
        _metar(clouds=[CloudLayer(cover="OVC", base_ft_agl=1000)]), THRESHOLDS
    )
    assert _flag_for(rows, "ceiling") == Flag.NOGO


def test_ceiling_caution_band():
    rows = evaluate_station(
        _metar(clouds=[CloudLayer(cover="BKN", base_ft_agl=2000)]), THRESHOLDS
    )
    assert _flag_for(rows, "ceiling") == Flag.CAUTION


def test_few_scattered_not_a_ceiling():
    rows = evaluate_station(
        _metar(clouds=[CloudLayer(cover="SCT", base_ft_agl=800)]), THRESHOLDS
    )
    assert _flag_for(rows, "ceiling") == Flag.OK


def test_high_wind_nogo():
    rows = evaluate_station(_metar(wind_speed_kt=25), THRESHOLDS)
    assert _flag_for(rows, "wind") == Flag.NOGO


def test_wind_caution_band():
    rows = evaluate_station(_metar(wind_speed_kt=17), THRESHOLDS)
    assert _flag_for(rows, "wind") == Flag.CAUTION


def test_gust_spread_nogo():
    rows = evaluate_station(_metar(wind_speed_kt=10, wind_gust_kt=25), THRESHOLDS)
    assert _flag_for(rows, "gust spread") == Flag.NOGO


def test_nogo_phenomena():
    rows = evaluate_station(_metar(phenomena=["TS"]), THRESHOLDS)
    assert _flag_for(rows, "phenomena") == Flag.NOGO


def test_caution_phenomena():
    rows = evaluate_station(_metar(phenomena=["BR"]), THRESHOLDS)
    assert _flag_for(rows, "phenomena") == Flag.CAUTION


def test_qnh_is_info_only():
    rows = evaluate_station(_metar(qnh_hpa=1013), THRESHOLDS)
    assert _flag_for(rows, "QNH") == Flag.INFO


def test_rows_are_explainable():
    rows = evaluate_station(_metar(visibility_km=8), THRESHOLDS)
    vis = next(r for r in rows if "visibility" in r.label)
    assert vis.value
    assert vis.threshold  # value + threshold both present


# --- top-level evaluate ------------------------------------------------------

def test_overall_is_worst_flag():
    metars = [_metar(), _metar(icao="LSGG", visibility_km=8)]
    res = evaluate(metars, THRESHOLDS)
    assert res.overall == Flag.NOGO


def test_unavailable_weather_is_incomplete_not_fake_ok():
    res = evaluate([], THRESHOLDS, available=False)
    assert res.overall == Flag.INCOMPLETE
    assert not res.available
    assert "manually" in res.rows[0].note


def test_dabs_hit_flagged():
    res = evaluate(
        [_metar()],
        THRESHOLDS,
        dabs_hits=[{"area": "LS-R7", "summary": "active 0800-1600Z", "flag": "CAUTION"}],
    )
    assert any("DABS" in r.label for r in res.rows)
    assert res.overall == Flag.CAUTION


# --- audit regressions (v0.17.2) --------------------------------------------

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


def _row(rows, label_contains):
    return next(r for r in rows if label_contains in r.label)


# Bug 2: vertical visibility and unknown ceiling bases.

def test_vertical_visibility_is_a_ceiling():
    rows = evaluate_station(_metar(clouds=[CloudLayer(cover="VV", base_ft_agl=200)]), THRESHOLDS)
    row = _row(rows, "ceiling")
    assert row.flag == Flag.NOGO
    assert "200 ft" in row.value


def test_aviationweather_ovx_is_a_ceiling():
    rows = evaluate_station(_metar(clouds=[CloudLayer(cover="OVX", base_ft_agl=100)]), THRESHOLDS)
    assert _flag_for(rows, "ceiling") == Flag.NOGO


@pytest.mark.parametrize("cover", ["BKN", "OVC", "OVX", "VV"])
def test_ceiling_layer_without_base_is_incomplete_not_ok(cover):
    rows = evaluate_station(_metar(clouds=[CloudLayer(cover=cover, base_ft_agl=None)]), THRESHOLDS)
    assert _flag_for(rows, "ceiling") == Flag.INCOMPLETE


def test_known_low_ceiling_still_nogo_with_unknown_layer():
    clouds = [CloudLayer(cover="BKN", base_ft_agl=800), CloudLayer(cover="OVC")]
    rows = evaluate_station(_metar(clouds=clouds), THRESHOLDS)
    assert _flag_for(rows, "ceiling") == Flag.NOGO


def test_sky_condition_not_reported_is_incomplete():
    rows = evaluate_station(_metar(clouds=[], clouds_reported=False), THRESHOLDS)
    assert _flag_for(rows, "ceiling") == Flag.INCOMPLETE


# Bug 3: missing data is INCOMPLETE, never INFO/OK.

# A TAF caps visibility at 10 km (9999), so a TAF never clears the 15 km
# caution band of THRESHOLDS: the TAF-backed tests drop that band.
NO_VIS_BAND = {**THRESHOLDS, "bands": {k: v for k, v in THRESHOLDS["bands"].items()
                                       if k != "visibility_caution_km"}}


def test_missing_departure_metar_with_good_destination_is_not_ok():
    res = evaluate([_metar(icao="LSGS", observed=NOW)], NO_VIS_BAND,
                   roles={"LSGL": "dep", "LSGS": "dest"},
                   tafs=[make_taf("LSGS", "VRB03KT 9999 SKC", around=NOW)], now=NOW)
    assert _row(res.rows, "LSGL (dep) METAR").flag == Flag.INCOMPLETE
    assert res.overall == Flag.INCOMPLETE


def test_empty_metar_is_incomplete():
    res = evaluate([MetarDecoded(icao="LSGS", raw="")], THRESHOLDS)
    assert res.overall == Flag.INCOMPLETE
    assert res.rows[0].value == "empty report"


def test_missing_visibility_and_wind_are_incomplete_rows():
    rows = evaluate_station(_metar(visibility_km=None, wind_speed_kt=None, wind_dir_deg=None),
                            THRESHOLDS)
    assert _flag_for(rows, "visibility") == Flag.INCOMPLETE
    assert _row(rows, "wind").flag == Flag.INCOMPLETE


def test_incomplete_beats_ok_but_not_caution():
    rows = evaluate_station(_metar(visibility_km=None), THRESHOLDS)
    res = evaluate([_metar(visibility_km=None)], THRESHOLDS)
    assert any(r.flag == Flag.INCOMPLETE for r in rows)
    assert res.overall == Flag.INCOMPLETE
    res = evaluate([_metar(visibility_km=None, phenomena=["BR"])], THRESHOLDS)
    assert res.overall == Flag.CAUTION


# Bug 4: compound present-weather codes.

@pytest.mark.parametrize("code,expected", [
    ("TSGR", Flag.NOGO), ("+TSRA", Flag.NOGO), ("VCTS", Flag.NOGO), ("TSSN", Flag.NOGO),
    ("FZFG", Flag.NOGO), ("BCFG", Flag.NOGO), ("MIFG", Flag.NOGO), ("PRFG", Flag.NOGO),
    ("SHRASN", Flag.CAUTION), ("-SHRA", Flag.CAUTION), ("RADZ", Flag.CAUTION),
])
def test_compound_wx_codes_match_profile_components(code, expected):
    # THRESHOLDS: nogo TS, FZRA, FG; caution BR, RA.
    rows = evaluate_station(_metar(phenomena=[code]), THRESHOLDS)
    assert _flag_for(rows, "phenomena") == expected


def test_student_profile_catches_hail_and_freezing_fog():
    student = {"phenomena_nogo": ["TS", "TSRA", "GR", "GS", "FZRA", "FZDZ", "FZFG"],
               "phenomena_caution": ["FG", "BR", "RA", "SHRA", "SN", "SHSN"]}
    for code in ("SHGR", "TSGR", "FZFG", "SHGS"):
        assert _flag_for(evaluate_station(_metar(phenomena=[code]), student),
                         "phenomena") == Flag.NOGO, code
    assert _flag_for(evaluate_station(_metar(phenomena=["SHRASN"]), student),
                     "phenomena") == Flag.CAUTION


def test_wx_components_decomposition():
    assert wx_components("+TSRAGR") == {"TSRAGR", "TS", "RA", "GR", "TSRA", "TSGR"}
    assert wx_components("VCTS") == {"TS"}
    assert wx_components("BR") == {"BR"}


# Bug 5: crosswind without runway data (none exists in the repo; never invented).

def test_crosswind_provably_within_limit_folds_into_wind_row():
    rows = evaluate_station(_metar(wind_speed_kt=6), THRESHOLDS, "dep")
    assert not any("crosswind" in r.label for r in rows)
    wind = _row(rows, "wind")
    assert wind.flag == Flag.OK
    assert "xwind ≤ 6 kt any rwy" in wind.value


def test_crosswind_possible_exceedance_is_incomplete():
    # 14 kt steady: under the wind limit, above the 12 kt crosswind limit.
    rows = evaluate_station(_metar(wind_speed_kt=14), THRESHOLDS, "dep")
    xw = _row(rows, "crosswind")
    assert xw.flag == Flag.INCOMPLETE
    assert "verify against runway in use (limit 12 kt)" in xw.note


def test_crosswind_uses_gust():
    rows = evaluate_station(_metar(wind_speed_kt=6, wind_gust_kt=14), THRESHOLDS, "dest")
    assert _row(rows, "crosswind").flag == Flag.INCOMPLETE


def test_vrb_wind_above_crosswind_limit_is_caution_and_shown_as_vrb():
    m = _metar(wind_dir_deg=None, wind_variable=True, wind_speed_kt=14)
    rows = evaluate_station(m, THRESHOLDS, "dep")
    assert _row(rows, "crosswind").flag == Flag.CAUTION
    assert _row(rows, "wind").value.startswith("VRB/14 kt")
    assert "0°" not in _row(rows, "wind").value


def test_no_crosswind_row_for_non_route_station():
    rows = evaluate_station(_metar(wind_speed_kt=14), THRESHOLDS)
    assert not any("crosswind" in r.label for r in rows)


# Bug 6: METAR staleness (reference time injected; engine stays pure).

def test_stale_metar_is_incomplete_with_age_shown():
    m = _metar(observed=NOW - timedelta(minutes=200))
    rows = evaluate_station(m, THRESHOLDS, "dest", now=NOW, taf_missing=False)
    row = _row(rows, "METAR/TAF")
    assert row.flag == Flag.INCOMPLETE
    assert "3 h 20 min" in row.value


def test_fresh_metar_adds_no_row_and_profile_threshold_applies():
    m = _metar(observed=NOW - timedelta(minutes=50))
    assert not any("METAR/TAF" in r.label for r in evaluate_station(m, THRESHOLDS, now=NOW))
    strict = {**THRESHOLDS, "metar_max_age_min": 30}
    assert _row(evaluate_station(m, strict, now=NOW), "METAR/TAF").flag == Flag.INCOMPLETE


def test_unknown_observation_time_is_incomplete_when_now_given():
    rows = evaluate_station(_metar(observed=None), THRESHOLDS, now=NOW)
    assert _row(rows, "METAR/TAF").value == "observation time unknown"


# Bug 7: missing TAF at dep/dest (since the TAF window fix: the TAF row).

def test_missing_taf_for_destination_is_incomplete():
    res = evaluate([_metar(icao="LSGS", observed=NOW)], THRESHOLDS,
                   roles={"LSGS": "dest"}, tafs=[], now=NOW)
    row = _row(res.rows, "LSGS (dest) TAF")
    assert row.value == "none issued"
    assert row.flag == Flag.INCOMPLETE
    assert res.overall == Flag.INCOMPLETE
    res = evaluate([_metar(icao="LSGS", observed=NOW)], NO_VIS_BAND,
                   roles={"LSGS": "dest"}, tafs=[make_taf("LSGS", "VRB03KT 9999 SKC", around=NOW)], now=NOW)
    assert res.overall == Flag.OK


# Bug 9: NaN / negative minima overrides are rejected engine-side.

@pytest.mark.parametrize("bad", [math.nan, math.inf, -1.0])
def test_non_finite_or_negative_threshold_is_rejected(bad):
    thresholds = {**THRESHOLDS, "visibility_min_km": bad}
    res = evaluate([_metar(visibility_km=0.5)], thresholds)
    assert _row(res.rows, "Minima profile").flag == Flag.INCOMPLETE
    assert "visibility_min_km" in res.rows[0].value
    assert res.overall != Flag.OK
    # The check itself is not silently passed either.
    assert _row(res.rows, "visibility").flag == Flag.INCOMPLETE


def test_nan_band_rejected():
    thresholds = {**THRESHOLDS, "bands": {**THRESHOLDS["bands"], "wind_caution_kt": math.nan}}
    res = evaluate([_metar()], thresholds)
    assert "wind_caution_kt" in _row(res.rows, "Minima profile").value


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_visibility_or_wind_is_incomplete_never_ok(bad):
    # Found by the Rust minima differential test: NaN fails every comparison,
    # so a NaN visibility or wind speed used to read OK.
    rows = evaluate_station(_metar(visibility_km=bad, wind_speed_kt=bad), THRESHOLDS)
    assert _flag_for(rows, "visibility") == Flag.INCOMPLETE
    assert _row(rows, "wind").flag == Flag.INCOMPLETE
    assert evaluate([_metar(visibility_km=bad)], THRESHOLDS).overall != Flag.OK


def test_negative_visibility_or_wind_is_treated_as_missing():
    m = MetarDecoded(icao="LSGL", raw="x", visibility_km=-1, wind_speed_kt=-5, wind_gust_kt=-2)
    assert m.visibility_km is None
    assert m.wind_speed_kt is None
    assert m.wind_gust_kt is None


# --- policy: missing limit -> explicit INCOMPLETE row; 0 is a real limit -----

def _without(*keys):
    return {k: v for k, v in THRESHOLDS.items() if k not in keys}


@pytest.mark.parametrize(("key", "label"), [
    ("visibility_min_km", "visibility"),
    ("ceiling_min_ft_agl", "ceiling"),
    ("wind_max_kt", "wind"),
    ("crosswind_max_kt", "crosswind"),
    ("gust_spread_max_kt", "gust spread"),
])
def test_missing_limit_gives_explicit_incomplete_row(key, label):
    rows = evaluate_station(_metar(), _without(key), "dep")
    matching = [r for r in rows if r.label == f"LSGL (dep) {label}"]
    assert len(matching) == 1
    row = matching[0]
    assert row.flag == Flag.INCOMPLETE
    assert row.value == "not evaluated"
    assert row.threshold == "no limit in profile"


def test_missing_crosswind_limit_has_no_row_for_non_route_station():
    rows = evaluate_station(_metar(), _without("crosswind_max_kt"))
    assert [r for r in rows if "crosswind" in r.label] == []


def test_missing_gust_limit_row_even_without_gust_report():
    rows = evaluate_station(_metar(wind_gust_kt=None), _without("gust_spread_max_kt"))
    assert _flag_for(rows, "gust spread") == Flag.INCOMPLETE


def test_complete_profile_adds_no_not_evaluated_rows():
    rows = evaluate_station(_metar(), THRESHOLDS, "dep")
    assert [r for r in rows if r.value == "not evaluated"] == []


def test_crosswind_limit_without_wind_limit_and_no_wind_speed_is_incomplete():
    rows = evaluate_station(_metar(wind_speed_kt=None, wind_dir_deg=None),
                            _without("wind_max_kt"), "dep")
    wind_rows = [r for r in rows if r.label == "LSGL (dep) wind"]
    assert len(wind_rows) == 1
    assert wind_rows[0].flag == Flag.INCOMPLETE
    assert wind_rows[0].value == "n/a"


def test_missing_limits_make_overall_incomplete():
    result = evaluate([_metar()], _without("ceiling_min_ft_agl"))
    assert result.overall == Flag.INCOMPLETE


def test_gust_spread_zero_limit_means_no_gusts_allowed():
    thresholds = {**THRESHOLDS, "gust_spread_max_kt": 0}
    rows = evaluate_station(_metar(wind_speed_kt=10, wind_gust_kt=11), thresholds)
    assert _flag_for(rows, "gust spread") == Flag.NOGO


def test_gust_spread_zero_limit_steady_gust_equal_is_ok():
    thresholds = {**THRESHOLDS, "gust_spread_max_kt": 0}
    rows = evaluate_station(_metar(wind_speed_kt=10, wind_gust_kt=10), thresholds)
    assert _flag_for(rows, "gust spread") == Flag.OK


def test_gust_spread_zero_limit_without_gusts_has_no_row():
    thresholds = {**THRESHOLDS, "gust_spread_max_kt": 0}
    rows = evaluate_station(_metar(wind_gust_kt=None), thresholds)
    assert [r for r in rows if "gust" in r.label] == []


def test_zero_wind_limit_flags_any_wind():
    thresholds = {**_without("bands"), "wind_max_kt": 0}
    rows = evaluate_station(_metar(wind_speed_kt=1), thresholds)
    assert _flag_for(rows, "wind") == Flag.NOGO


def test_zero_ceiling_limit_is_a_real_limit():
    thresholds = {**_without("bands"), "ceiling_min_ft_agl": 0}
    rows = evaluate_station(_metar(clouds=[CloudLayer(cover="BKN", base_ft_agl=500)]), thresholds)
    row = next(r for r in rows if "ceiling" in r.label)
    assert row.flag == Flag.OK
    assert row.threshold == "≥ 0 ft AGL"


def test_zero_visibility_limit_is_a_real_limit():
    thresholds = {**_without("bands"), "visibility_min_km": 0}
    rows = evaluate_station(_metar(visibility_km=0.5), thresholds)
    row = next(r for r in rows if "visibility" in r.label)
    assert row.flag == Flag.OK
    assert row.threshold == "≥ 0 km"


def test_zero_crosswind_limit_is_not_dropped():
    thresholds = {**_without("bands"), "crosswind_max_kt": 0}
    rows = evaluate_station(_metar(wind_speed_kt=3), thresholds, "dest")
    assert _flag_for(rows, "crosswind") == Flag.INCOMPLETE


def _gust_caution_thresholds():
    return {**THRESHOLDS, "gust_spread_max_kt": 12,
            "bands": {**THRESHOLDS["bands"], "gust_spread_caution_kt": 8}}


@pytest.mark.parametrize(("spread", "expected"), [
    (8, Flag.OK),
    (9, Flag.CAUTION),
    (12, Flag.CAUTION),
    (13, Flag.NOGO),
])
def test_gust_spread_caution_band(spread, expected):
    rows = evaluate_station(_metar(wind_speed_kt=5, wind_gust_kt=5 + spread),
                            _gust_caution_thresholds())
    assert _flag_for(rows, "gust spread") == expected


def test_gust_spread_without_caution_band_is_unchanged():
    rows = evaluate_station(_metar(wind_speed_kt=5, wind_gust_kt=14), THRESHOLDS)
    assert _flag_for(rows, "gust spread") == Flag.OK


def test_gust_spread_caution_threshold_text_shows_band():
    rows = evaluate_station(_metar(wind_speed_kt=5, wind_gust_kt=14),
                            _gust_caution_thresholds())
    assert next(r.threshold for r in rows if "gust" in r.label) == "≤ 12 kt (caution > 8)"


def test_ppl_standard_9999_is_not_caution_but_8_to_10_km_is():
    # Reports cap visibility at 10 km (9999), so a 12 km band made every
    # report CAUTION under ppl_standard. The band is now 10 km.
    from app.config_loader import get_minima_profile

    t = get_minima_profile("ppl_standard").thresholds
    assert _flag_for(evaluate_station(_metar(visibility_km=10), t), "visibility") == Flag.OK
    assert _flag_for(evaluate_station(_metar(visibility_km=9), t), "visibility") == Flag.CAUTION
    assert _flag_for(evaluate_station(_metar(visibility_km=7), t), "visibility") == Flag.NOGO
