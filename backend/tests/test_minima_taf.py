"""TAF over the flight window and METAR representativeness (spec 6.4, 7.1, 9).

Audit bugs fixed here:
  1. the TAF was never evaluated (trend hard-coded to None, an "n/a" INFO row
     that worst() ignored), so a TEMPO thunderstorm over the flight read OK;
  2. the weather was judged against "now", not the ETD, so a flight tomorrow
     read OK on today's fresh METAR.

Policy under test (minima.py, "flight window and TAF"): prevailing forecast
(BASE / FM / state after a BECMG) below minima -> NOGO; TEMPO / PROB below
minima -> CAUTION (never lower); TAF missing / undecoded / not covering the
window, or unknown window -> INCOMPLETE; METAR more than 2 h from the ETD ->
context (INFO), INCOMPLETE unless a TAF covers the window.
"""

from datetime import UTC, datetime, timedelta

import pytest

from app.assemble.sections.weather import build_weather_section, etd_utc, flight_times
from app.demo import demo_flight
from app.engine.minima import (
    ETA_ASSUMED_NOTE,
    TEMPORARY_NOTE,
    evaluate,
    flight_window,
)
from app.ingest.weather_avwx import decode_taf
from app.models.account import MinimaProfile, Visibility
from app.models.briefing import Flag
from app.models.weather import MetarDecoded, TafDecoded

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
ETD = NOW + timedelta(minutes=30)  # 1230Z
ETA = NOW + timedelta(hours=1, minutes=30)  # 1330Z
NAIVE_1330 = datetime(2026, 11, 28, 13, 30, tzinfo=UTC).replace(tzinfo=None)

STUDENT = {
    "visibility_min_km": 10,
    "ceiling_min_ft_agl": 1500,
    "wind_max_kt": 20,
    "crosswind_max_kt": 12,
    "gust_spread_max_kt": 10,
    "phenomena_nogo": ["TS", "TSRA", "GR", "FZFG", "FC"],
    "phenomena_caution": ["FG", "BR", "RA", "SHRA"],
    "bands": {"ceiling_caution_ft_agl": 2500, "wind_caution_kt": 15,
              "crosswind_caution_kt": 8},
}
GOOD = "24005KT 9999 FEW040"


def _taf(body: str, icao: str = "LSGG", validity: str = "2806/2912") -> TafDecoded:
    return decode_taf({"icaoId": icao,
                       "rawTAF": f"TAF {icao} 280500Z {validity} {body}",
                       "issueTime": "2026-11-28T05:00:00Z"})


def _metar(icao: str = "LSGG", observed: datetime = NOW, **kw) -> MetarDecoded:
    fields = dict(icao=icao, raw="x", observed=observed, visibility_km=10,  # noqa: C408
                  wind_dir_deg=240, wind_speed_kt=5, clouds=[], clouds_reported=True,
                  qnh_hpa=1018)
    fields.update(kw)
    return MetarDecoded(**fields)


def _eval(tafs, metars=None, roles=None, etd=ETD, eta=ETA, now=NOW, **kw):
    return evaluate(metars if metars is not None else [_metar()], STUDENT, tafs=tafs,
                    roles=roles or {"LSGG": "dest"}, now=now, etd=etd, eta=eta, **kw)


def _taf_rows(res, icao="LSGG"):
    return [r for r in res.rows if r.label.startswith(f"{icao} (") and " TAF" in r.label]


def _row(res, contains):
    return next(r for r in res.rows if contains in r.label)


# --- bug 1: the TAF is evaluated over the window -----------------------------------

def test_regression_tempo_thunderstorm_over_window_is_not_ok():
    """The audit probe: TEMPO 1500 +TSRA BKN005CB over the flight read OK."""
    res = _eval([_taf(f"{GOOD} TEMPO 2812/2816 1500 +TSRA BKN005CB")])
    row = _row(res, "TAF TEMPO 2812/2816")
    assert row.flag == Flag.CAUTION
    assert res.overall == Flag.CAUTION
    assert "wx TSRA" in row.value
    assert "vis 1.5 km" in row.value
    assert "ceiling 500 ft" in row.value
    assert row.note == TEMPORARY_NOTE


def test_good_taf_covering_window_is_one_ok_row():
    res = _eval([_taf(GOOD)])
    rows = _taf_rows(res)
    assert len(rows) == 1
    assert rows[0].value == "within minima"
    assert rows[0].threshold == "281230Z–281330Z"
    assert res.overall == Flag.OK


def test_base_forecast_below_minima_is_nogo():
    res = _eval([_taf("24005KT 4000 BR BKN008")])
    row = _row(res, "TAF BASE 2806/2912")
    assert row.flag == Flag.NOGO
    assert row.value == "vis 4 km; ceiling 800 ft; wx BR"
    assert row.threshold == "vis ≥ 10 km; ceiling ≥ 1500 ft AGL; no significant wx"
    assert res.overall == Flag.NOGO


def test_fm_group_inside_window_is_nogo():
    res = _eval([_taf(f"{GOOD} FM281300 25025G38KT 3000 SHRA BKN010")])
    row = _row(res, "TAF FM281300")
    assert row.flag == Flag.NOGO
    assert res.overall == Flag.NOGO


def test_fm_group_after_eta_is_not_evaluated():
    res = _eval([_taf(f"{GOOD} FM281600 25025G38KT 3000 SHRA BKN010")])
    assert not any("FM281600" in r.label for r in res.rows)
    assert res.overall == Flag.OK


def test_base_ending_at_fm_before_etd_is_not_evaluated():
    res = _eval([_taf(f"0300 FG VV001 FM281100 {GOOD}")])
    assert not any("BASE" in r.label for r in res.rows)
    assert res.overall == Flag.OK


def test_becmg_completed_before_window_sets_the_new_state():
    res = _eval([_taf(f"{GOOD} BECMG 2809/2811 4000 BR BKN008")])
    row = _row(res, "TAF BECMG 2809/2811")
    assert row.flag == Flag.NOGO
    assert not any("TAF BASE" in r.label for r in res.rows)


def test_improving_becmg_before_window_clears_the_old_state():
    res = _eval([_taf(f"24005KT 2000 BR OVC004 BECMG 2809/2811 {GOOD} NSW")])
    assert res.overall == Flag.OK


def test_becmg_during_window_evaluates_old_and_new_state():
    res = _eval([_taf(f"{GOOD} BECMG 2813/2815 3000 RA BKN010")])
    assert _row(res, "TAF BECMG 2813/2815").flag == Flag.NOGO
    assert len(_taf_rows(res)) == 1  # the old (good) state passes silently
    res = _eval([_taf(f"4000 BR BKN008 BECMG 2813/2815 {GOOD}")])
    assert _row(res, "TAF BASE 2806/2912").flag == Flag.NOGO


def test_becmg_after_eta_is_not_evaluated():
    res = _eval([_taf(f"{GOOD} BECMG 2815/2817 3000 RA BKN010")])
    assert res.overall == Flag.OK


@pytest.mark.parametrize("group", ["PROB30 2812/2814", "PROB40 TEMPO 2812/2814",
                                   "TEMPO 2812/2814"])
def test_temporary_nogo_conditions_are_caution(group):
    res = _eval([_taf(f"{GOOD} {group} 0500 FZFG")])
    row = _row(res, f"TAF {group}")
    assert row.flag == Flag.CAUTION
    assert res.overall == Flag.CAUTION


def test_temporary_caution_conditions_stay_caution():
    res = _eval([_taf(f"{GOOD} TEMPO 2812/2814 -RA")])
    row = _row(res, "TAF TEMPO 2812/2814")
    assert row.flag == Flag.CAUTION
    assert row.note is None


def test_tempo_states_only_what_changes():
    """A TEMPO with only wind: visibility and sky are unchanged, not unknown."""
    res = _eval([_taf(f"{GOOD} TEMPO 2812/2814 24016KT")])
    row = _row(res, "TAF TEMPO 2812/2814")
    assert row.value.startswith("wind 240°/16 kt")
    assert "n/a" not in row.value


# --- window edges --------------------------------------------------------------------

def test_tempo_ending_exactly_at_etd_is_outside_the_window():
    res = _eval([_taf(f"{GOOD} TEMPO 2810/2812 0500 FZFG")], etd=NOW)
    assert res.overall == Flag.OK


def test_tempo_starting_exactly_at_eta_is_inside_the_window():
    res = _eval([_taf(f"{GOOD} TEMPO 2813/2815 0500 FZFG")], eta=NOW + timedelta(hours=1))
    assert res.overall == Flag.CAUTION


def test_eta_unknown_assumes_etd_plus_one_hour():
    window = flight_window(ETD, None)
    assert window is not None
    assert window.end == ETD + timedelta(hours=1)
    assert window.eta_assumed
    res = _eval([_taf(f"{GOOD} TEMPO 2813/2815 0500 FZFG")], eta=None)
    row = _row(res, "TAF TEMPO 2813/2815")
    assert row.note.endswith(ETA_ASSUMED_NOTE)
    res = _eval([_taf(f"{GOOD} TEMPO 2814/2815 0500 FZFG")], eta=None)
    assert res.overall == Flag.OK


def test_eta_before_etd_is_treated_as_unknown():
    window = flight_window(ETD, ETD - timedelta(minutes=5))
    assert window is not None
    assert window.eta_assumed


def test_without_etd_the_window_starts_at_now():
    window = flight_window(None, None, NOW)
    assert window is not None
    assert window.start == NOW


# --- INCOMPLETE, never INFO -------------------------------------------------------------

def test_taf_ending_before_eta_is_incomplete():
    res = _eval([_taf(GOOD, validity="2806/2813")])
    row = next(r for r in res.rows if r.label == "LSGG (dest) TAF")
    assert row.flag == Flag.INCOMPLETE
    assert row.value == "valid 280600Z–281300Z"
    assert res.overall == Flag.INCOMPLETE


def test_taf_starting_after_etd_is_incomplete():
    res = _eval([_taf(GOOD, validity="2813/2912")])
    assert res.overall == Flag.INCOMPLETE


def test_missing_alternate_taf_is_incomplete():
    """Owner decision: the alternate's TAF is required like dep/dest."""
    res = _eval([_taf(GOOD)], metars=[_metar(), _metar("LSGS")],
                roles={"LSGG": "dest", "LSGS": "altn"})
    row = _row(res, "LSGS (altn) TAF")
    assert row.value == "none issued"
    assert row.flag == Flag.INCOMPLETE
    assert res.overall == Flag.INCOMPLETE


def test_no_metar_and_no_taf_is_one_incomplete_row():
    res = _eval([_taf(GOOD)], roles={"LSGL": "dep", "LSGG": "dest"})
    row = _row(res, "LSGL (dep)")
    assert row.label == "LSGL (dep) METAR/TAF"
    assert row.flag == Flag.INCOMPLETE


def test_undecodable_taf_is_incomplete():
    res = _eval([TafDecoded(icao="LSGG", raw="TAF LSGG garbled")])
    row = _row(res, "LSGG (dest) TAF")
    assert row.value == "not decoded"
    assert row.flag == Flag.INCOMPLETE


def test_unknown_group_kind_is_not_decoded():
    taf = _taf(GOOD)
    taf.groups[0] = taf.groups[0].model_copy(update={"kind": "WHATEVER"})
    assert _row(_eval([taf]), "LSGG (dest) TAF").value == "not decoded"


def test_unknown_window_is_incomplete():
    res = _eval([_taf(GOOD)], etd=None, eta=None, now=None)
    row = _row(res, "LSGG (dest) TAF")
    assert row.value == "flight window unknown"
    assert row.flag == Flag.INCOMPLETE


def test_taf_of_a_non_route_station_is_ignored():
    res = _eval([_taf(GOOD), _taf("0300 FG", icao="LSZB")])
    assert not any("LSZB" in r.label for r in res.rows)


# --- bug 2: METAR vs ETD ------------------------------------------------------------------

def test_regression_etd_tomorrow_with_fresh_metar_is_not_ok():
    """The audit probe: ETD tomorrow + today's fresh METAR read OK."""
    etd = NOW + timedelta(days=1)
    res = _eval([], etd=etd, eta=etd + timedelta(hours=1))
    gap = _row(res, "LSGG (dest) METAR vs ETD")
    assert gap.flag == Flag.INCOMPLETE
    assert gap.value == "observed 24 h 00 min before ETD"
    assert gap.threshold == "≤ 2 h 00 min from ETD"
    assert _row(res, "LSGG (dest) visibility").flag == Flag.INFO
    assert res.overall == Flag.INCOMPLETE


def test_far_etd_with_covering_taf_uses_the_taf_verdict():
    etd = NOW + timedelta(hours=20)
    fog = _metar(visibility_km=0.3, phenomena=["FG"])
    res = _eval([_taf(GOOD)], metars=[fog], etd=etd, eta=etd + timedelta(hours=1))
    vis = _row(res, "LSGG (dest) visibility")
    assert vis.flag == Flag.INFO
    assert vis.note == "context only: observed 20 h 00 min before ETD"
    assert not any("vs ETD" in r.label for r in res.rows)
    assert res.overall == Flag.OK


def test_far_etd_with_bad_taf_is_nogo():
    etd = NOW + timedelta(hours=20)
    res = _eval([_taf("24005KT 3000 BR OVC006")], etd=etd, eta=etd + timedelta(hours=1))
    assert res.overall == Flag.NOGO


def test_etd_beyond_taf_validity_is_incomplete():
    etd = NOW + timedelta(days=2)
    res = _eval([_taf(GOOD)], etd=etd, eta=etd + timedelta(hours=1))
    assert _row(res, "LSGG (dest) TAF").flag == Flag.INCOMPLETE
    assert res.overall == Flag.INCOMPLETE


def test_etd_within_one_hour_keeps_the_metar_verdict():
    fog = _metar(visibility_km=0.3)
    res = _eval([_taf(GOOD)], metars=[fog])
    assert _row(res, "LSGG (dest) visibility").flag == Flag.NOGO
    assert res.overall == Flag.NOGO


@pytest.mark.parametrize(("minutes", "flag"), [(120, Flag.NOGO), (121, Flag.INFO)])
def test_representativeness_edge_at_two_hours(minutes, flag):
    fog = _metar(visibility_km=0.3)
    etd = NOW + timedelta(minutes=minutes)
    res = _eval([_taf(GOOD)], metars=[fog], etd=etd, eta=etd + timedelta(minutes=30))
    assert _row(res, "LSGG (dest) visibility").flag == flag


def test_representativeness_limit_is_configurable():
    fog = _metar(visibility_km=0.3)
    res = _eval([_taf(GOOD)], metars=[fog], metar_representative_min=20)
    assert _row(res, "LSGG (dest) visibility").flag == Flag.INFO


def test_unknown_observation_time_keeps_the_metar_verdict():
    fog = _metar(visibility_km=0.3, observed=None)
    res = _eval([_taf(GOOD)], metars=[fog], etd=NOW + timedelta(hours=5),
                eta=NOW + timedelta(hours=6))
    assert _row(res, "LSGG (dest) visibility").flag == Flag.NOGO


def test_missing_profile_limit_stays_incomplete_when_metar_is_context():
    thresholds = {k: v for k, v in STUDENT.items() if k != "wind_max_kt"}
    etd = NOW + timedelta(hours=6)
    res = evaluate([_metar()], thresholds, tafs=[_taf(GOOD)], roles={"LSGG": "dest"},
                   now=NOW, etd=etd, eta=etd + timedelta(hours=1))
    assert _row(res, "LSGG (dest) wind").flag == Flag.INCOMPLETE


def test_non_route_metar_far_from_etd_is_context_only():
    etd = NOW + timedelta(hours=6)
    res = _eval([_taf(GOOD)], metars=[_metar(), _metar("LSZB", visibility_km=0.3)],
                etd=etd, eta=etd + timedelta(hours=1))
    assert _row(res, "LSZB visibility").flag == Flag.INFO
    lszb_flags = {r.flag for r in res.rows if r.label.startswith("LSZB")}
    assert Flag.INCOMPLETE not in lszb_flags


# --- the weather section: ETD/ETA from the flight and the nav log ---------------------

class _Nav:
    def __init__(self, ete_min, feasible=True):
        self.total_ete_min, self.feasible = ete_min, feasible


def _flight(etd, use_utc=True):
    return demo_flight().model_copy(update={"etd_local": etd, "use_utc": use_utc})


def test_flight_times_eta_from_nav_log():
    etd, eta = flight_times(_flight(ETD), _Nav(42))
    assert etd == ETD
    assert eta == ETD + timedelta(minutes=42)


def test_flight_times_infeasible_nav_leaves_eta_unknown():
    assert flight_times(_flight(ETD), _Nav(None, feasible=False))[1] is None


def test_naive_local_etd_is_swiss_time():
    etd = etd_utc(_flight(NAIVE_1330, use_utc=False))
    assert etd == datetime(2026, 11, 28, 12, 30, tzinfo=UTC)  # CET = UTC+1


def test_naive_utc_etd():
    etd = etd_utc(_flight(NAIVE_1330))
    assert etd == datetime(2026, 11, 28, 13, 30, tzinfo=UTC)


def test_regression_section_etd_tomorrow_is_not_ok():
    """End to end through the section: today's METAR, flight tomorrow, no TAF."""
    profile = MinimaProfile(id="t", name="t", visibility=Visibility.COMMUNITY, owner_id=None,
                            thresholds=STUDENT)
    etd = NOW + timedelta(days=1)
    section = build_weather_section([_metar()], [], {"LSGG": "dest"}, profile, (46.5, 6.6),
                                    now=NOW, flight=_flight(etd), nav=_Nav(60))
    assert section.flag == Flag.INCOMPLETE
    assert "LSGG (dest) METAR vs ETD" in [i["label"] for i in section.items]
