"""Differential test, phase 2: Python minima engine vs the Rust port.

``app.engine.minima`` (source of truth) and ``vfr_engine::minima`` (exposed by
the ``vfr_engine_py`` extension; build: see ``engine-rs/README.md``) receive
the same ``MetarDecoded`` / ``TafDecoded`` objects, threshold dicts, DABS hits
and NOTAMs. The full row lists must be identical: label, value text,
threshold text, flag, note and order, plus ``overall``, ``available`` and
``source``. Rows are strings, so there is no float tolerance here.

Hypothesis generates the awkward cases on purpose: ``None`` fields, NaN /
infinite / negative / ``-0.0`` / > 1e9 / wrongly typed thresholds, missing core
limits ("not evaluated"), int vs float limits (printed differently by Python),
invalid keys, compound and lower-case present-weather codes with intensity and
proximity prefixes, VRB and gusty winds, stale, future and undated METARs, naive
and aware datetimes, missing TAFs, duplicate stations and empty roles. TAFs come
with BASE/FM/BECMG/TEMPO/PROB groups (and unknown kinds, missing times, reversed
periods), against ETDs/ETAs before, inside and beyond their validity, so the
flight-window, TEMPO/PROB and METAR-representativeness rules are compared too.
The minima profiles in ``backend/app/config/minima`` are also replayed against
realistic METARs and decoded TAFs.

NaN/inf and negative readings are missing in both engines (INCOMPLETE), and both
reject and report wrongly typed thresholds: see
``test_nonfinite_readings_are_missing`` and
``test_wrongly_typed_thresholds_are_rejected_alike``. The remaining divergences
are pinned by the ``test_divergence_*`` cases and listed in ``engine-rs/README.md``.
"""

from __future__ import annotations

import os
from dataclasses import asdict
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.engine import minima as py
from app.ingest.weather_avwx import decode_taf
from app.models.briefing import Flag
from app.models.weather import CloudLayer, MetarDecoded, TafDecoded, TafGroup

# Skipped without the extension, except where VFR_REQUIRE_RS=1 (the CI "Rust
# engine" job), so a broken build can never pass as "skipped".
if os.environ.get("VFR_REQUIRE_RS") == "1":
    import vfr_engine_py as rs
else:
    rs = pytest.importorskip("vfr_engine_py")

# Examples per property (>= 600); VFR_DIFF_EXAMPLES raises it for a longer soak.
N = max(600, int(os.environ.get("VFR_DIFF_EXAMPLES", "600")))
DIFF = settings(max_examples=N, deadline=None, database=None,
                suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])

NAN, INF = float("nan"), float("inf")
REPO = Path(__file__).resolve().parents[2]


# --- comparison -------------------------------------------------------------------

def py_rows(rows) -> list[dict]:
    out = []
    for r in rows:
        d = asdict(r)
        d["flag"] = Flag(d["flag"]).value
        out.append(d)
    return out


def py_result(res) -> dict:
    return {"rows": py_rows(res.rows), "overall": res.overall.value,
            "available": res.available, "source": res.source}


def assert_rows_equal(p: list[dict], r: list[dict]):
    """Row by row, so a failure names the first differing row and field."""
    for i, (a, b) in enumerate(zip(p, r, strict=False)):
        assert a == b, f"row {i}: python {a!r} != rust {b!r}"
    assert len(p) == len(r), f"row count: python {len(p)} != rust {len(r)}"


def assert_same_result(p: dict, r: dict):
    assert_rows_equal(p["rows"], r["rows"])
    assert p == r


# --- strategies -------------------------------------------------------------------

ICAOS = ["LSGL", "LSGG", "LSMP", "LSZB", "LSGS"]
ROLES = ["dep", "dest", "altn", "", "enroute"]
DESCRIPTORS = ["MI", "BC", "PR", "DR", "BL", "SH", "TS", "FZ"]
PHENOMENA = ["RA", "SN", "DZ", "GR", "GS", "FG", "BR", "HZ", "FU", "SQ", "FC", "TS",
             "UP", "PL", "SG", "IC", "VA", "SS", "DS", "PO", "SA", "DU"]
PROFILE_CODES = ["TS", "TSRA", "GR", "GS", "FZRA", "FZDZ", "FZFG", "FC", "SS", "DS", "VA",
                 "FG", "BR", "RA", "SHRA", "SN", "SHSN", "DZ", "FU", "HZ"]
ODD_ALPHABET = "+-ABCDEFGRSTVZ \u00df\ufb01\u00e9\t\x1c\u3000"

finite = st.floats(allow_nan=False, allow_infinity=False)


def reading(lo, hi):
    """Mostly realistic, sometimes any finite float (huge, subnormal, -0.0)."""
    return st.one_of(st.none(), st.floats(lo, hi), st.floats(lo, hi).map(round),
                     st.just(0.0), st.just(-0.0), finite)


wx_code = st.one_of(
    st.builds(lambda i, p, d, ph, pad: pad + i + p + d + "".join(ph) + pad,
              st.sampled_from(["", "+", "-", "+-", "--"]),
              st.sampled_from(["", "VC", "RE", "VCRE", "REVC"]),
              st.sampled_from(["", *DESCRIPTORS]),
              st.lists(st.sampled_from(PHENOMENA), max_size=3),
              st.sampled_from(["", " ", "\t", "\u3000", "\x1c"])),
    st.sampled_from(PHENOMENA + DESCRIPTORS).map(str.lower),
    st.text(alphabet=ODD_ALPHABET, max_size=7),
)

cloud = st.builds(
    CloudLayer,
    cover=st.sampled_from(["FEW", "SCT", "BKN", "OVC", "OVX", "VV", "SKC", "bkn", ""]),
    base_ft_agl=st.one_of(st.none(), st.integers(-500, 30_000),
                          st.sampled_from([0, 1499, 1500, 1501, 2500]),
                          st.integers(-(2**63), 2**63 - 1)),
)

# Naive on purpose: each example re-attaches one of TZS (or none).
BASE_NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC).replace(tzinfo=None)
# Year 1 .. 9999 (one day of margin so a +/- offset cannot overflow).
FAR_MIN = datetime(1, 1, 2, tzinfo=UTC).replace(tzinfo=None)
FAR_MAX = datetime(9999, 12, 30, tzinfo=UTC).replace(tzinfo=None)
TZS = [None, UTC, timezone(timedelta(hours=2)), timezone(timedelta(hours=-5, minutes=-30))]


@st.composite
def instant(draw, base: datetime):
    """A datetime near ``base`` (minutes to days away) or anywhere, naive or aware."""
    tz = draw(st.sampled_from(TZS))
    far = draw(st.integers(0, 9))
    if far == 0:
        dt = draw(st.datetimes(min_value=FAR_MIN, max_value=FAR_MAX))
    else:
        dt = base + timedelta(minutes=draw(st.one_of(
            st.integers(-200, 200), st.integers(-20_000, 20_000),
            st.sampled_from([-11, -10, -9, 0, 89, 90, 91, 59.5, 60.5, 119.5])))
            + draw(st.integers(0, 59)) / 60)
    return dt.replace(tzinfo=tz)


@st.composite
def metar(draw, base: datetime | None = None):
    base = base or BASE_NOW
    gust = draw(st.one_of(st.none(), st.just(0.0), st.floats(0, 60), finite))
    return MetarDecoded(
        icao=draw(st.sampled_from(ICAOS)),
        raw=draw(st.one_of(st.just("LSGG 281150Z 24012G25KT 9999 BKN030 08/02 Q1021"),
                           st.text(alphabet=" \t\x1c\u3000\u200bA", max_size=4))),
        observed=draw(st.one_of(st.none(), instant(base))),
        wind_dir_deg=draw(reading(0, 360)),
        wind_speed_kt=draw(reading(0, 40)),
        wind_gust_kt=gust,
        wind_variable=draw(st.booleans()),
        visibility_km=draw(reading(0, 20)),
        clouds=draw(st.lists(cloud, max_size=4)),
        clouds_reported=draw(st.sampled_from([None, True, False])),
        phenomena=draw(st.lists(wx_code, max_size=4)),
        qnh_hpa=draw(reading(950, 1050)),
    )


# Thresholds: ints and floats (printed differently by str()), invalid values.
limit_value = st.one_of(
    st.integers(-5, 40_000),
    st.floats(-5, 40_000),
    st.sampled_from([0, 0.0, -0.0, 8, 10, 12, 15, 20, 1500, 2500, 1500.0, 12.5, 1e16, 1e-5,
                     NAN, INF, -INF, -1, -0.5]),
    st.integers(-(2**63), 2**63 - 1),
    st.floats(),
    # The 1e9 upper bound, ints beyond 64 bits, and wrongly typed values (all
    # rejected by the strict validator).
    st.sampled_from([10**9, 10**9 + 1, 1e9, 1e9 + 1, 2**70, -(2**70), True, False, "10",
                     None, [10], {"x": 1}]),
)
code_list = st.one_of(
    st.lists(st.one_of(st.sampled_from(PROFILE_CODES),
                       st.sampled_from(PROFILE_CODES).map(str.lower),
                       st.sampled_from(["\u00df", "\ufb01", "", "T"])), max_size=8),
    st.tuples(st.sampled_from(PROFILE_CODES)).map(list),
    st.none(),
    st.just("TS"),  # a bare string: rejected (not a list)
    st.just(("TS", "GR")),  # a tuple: rejected
    st.just(["TS", 5]),  # a non-string element: rejected
)
bands = st.fixed_dictionaries({}, optional={
    "visibility_caution_km": st.one_of(limit_value, st.none()),
    "ceiling_caution_ft_agl": st.one_of(limit_value, st.none()),
    "wind_caution_kt": st.one_of(limit_value, st.none()),
    "crosswind_caution_kt": st.one_of(limit_value, st.none()),
    "gust_spread_caution_kt": limit_value,
    "zz_unknown_band": limit_value,
})
known = st.fixed_dictionaries({}, optional={
    "visibility_min_km": st.one_of(limit_value, st.none()),
    "ceiling_min_ft_agl": st.one_of(limit_value, st.none()),
    "wind_max_kt": st.one_of(limit_value, st.none()),
    "crosswind_max_kt": st.one_of(limit_value, st.none()),
    "gust_spread_max_kt": st.one_of(limit_value, st.none()),
    "metar_max_age_min": limit_value,
    "phenomena_nogo": code_list,
    "phenomena_caution": code_list,
    "bands": st.one_of(bands, st.sampled_from([-1, -0.5, NAN, -INF, 5, None, "x", [1]]),
                       st.just({7: 3, 8: NAN})),  # non-string band keys
})
extra = st.dictionaries(
    st.sampled_from(["qnh", "foo", "Alpha", "zeta", "x_y", "notes"]),
    st.one_of(limit_value, st.just("info"), st.booleans(), st.none(),
              st.lists(st.integers(), max_size=2), st.just({"nested": NAN})),
    max_size=3,
)


def near(*values, lo=0, hi=40):
    """Profile-like limits: typical values (int or float) or close to them."""
    return st.one_of(st.sampled_from(values), st.sampled_from(values).map(float),
                     st.integers(lo, hi), st.floats(lo, hi))


realistic = st.fixed_dictionaries({
    "visibility_min_km": near(1.5, 5, 8, 10, hi=20),
    "ceiling_min_ft_agl": near(1000, 1200, 1500, lo=0, hi=3000),
    "wind_max_kt": near(20, 25, 30),
    "crosswind_max_kt": near(12, 15, 17, hi=25),
    "gust_spread_max_kt": near(0, 10, 12, 15, hi=20),
    "metar_max_age_min": near(60, 90, lo=0, hi=240),
    "phenomena_nogo": st.just(["TS", "TSRA", "GR", "GS", "FZRA", "FZDZ", "FZFG", "FC", "SS",
                               "DS", "VA"]),
    "phenomena_caution": st.just(["FG", "BR", "RA", "SHRA", "SN", "SHSN", "DZ", "FU", "HZ"]),
    "bands": st.fixed_dictionaries({}, optional={
        "visibility_caution_km": near(8, 12, 15, hi=25),
        "ceiling_caution_ft_agl": near(1500, 2000, 2500, lo=0, hi=4000),
        "wind_caution_kt": near(15, 20, 25),
        "crosswind_caution_kt": near(8, 12, 14, hi=25),
        "gust_spread_caution_kt": near(5, 8, 10, hi=20),
    }),
})


@st.composite
def thresholds(draw):
    """Half profile-like (with a few keys knocked out or made wild), half wild;
    rarely not a dict at all (reported as an invalid ``thresholds``)."""
    if draw(st.integers(0, 49)) == 0:
        return draw(st.sampled_from([None, [], "student", 5]))
    if draw(st.booleans()):
        out = draw(realistic)
        for key in draw(st.lists(st.sampled_from(sorted(out)), max_size=3, unique=True)):
            if draw(st.booleans()):
                del out[key]
            else:
                out.update({k: v for k, v in draw(known).items() if k == key})
        return out
    out = draw(extra)
    out.update(draw(known))
    if draw(st.integers(0, 9)) == 0:
        out[7] = NAN  # a non-string top-level key: neither read nor rejected
    return out


@st.composite
def near_instant(draw, base: datetime):
    """A datetime within about a day of ``base`` (never near the datetime
    range limits), naive or aware."""
    minutes = draw(st.one_of(st.integers(-1500, 1500),
                             st.sampled_from([-120, -60, 0, 60, 119, 120, 121])))
    return (base + timedelta(minutes=minutes)).replace(tzinfo=draw(st.sampled_from(TZS)))


@st.composite
def taf_group(draw, base: datetime, kind: str | None = None):
    m = draw(metar(base))
    start = draw(near_instant(base))
    if draw(st.integers(0, 29)) == 0:
        start = None
    length = draw(st.one_of(st.sampled_from([0, 30, 60, 120, 360, 1440]),
                            st.integers(-60, 2000)))
    end = None if start is None or draw(st.integers(0, 29)) == 0 else (
        start + timedelta(minutes=length))
    kinds = ["BASE", "FM", "FM", "BECMG", "BECMG", "BECMG", "TEMPO", "TEMPO", "TEMPO",
             "PROB", "PROB"]
    if draw(st.integers(0, 19)) == 0:
        kinds = ["XX", "tempo", ""]  # unknown kind: the TAF is "not decoded"
    return TafGroup(
        kind=kind or draw(st.sampled_from(kinds)),
        label=draw(st.sampled_from(["", "TEMPO 2814/2818", "FM281500", "BASE 2812/2912"])),
        valid_from=start, valid_to=end,
        wind_dir_deg=m.wind_dir_deg, wind_speed_kt=m.wind_speed_kt,
        wind_gust_kt=m.wind_gust_kt, wind_variable=m.wind_variable,
        visibility_km=m.visibility_km, clouds=m.clouds,
        clouds_reported=draw(st.sampled_from([None, True, False])),
        phenomena=m.phenomena, phenomena_reported=draw(st.booleans()),
    )


@st.composite
def taf(draw, base: datetime | None = None, icaos=None):
    """Mostly a TAF with a BASE group over a validity around ``base`` plus
    change groups; sometimes undecoded, unbounded or with odd groups."""
    base = base or BASE_NOW
    if draw(st.booleans()):  # a typical 24-30 h TAF around base
        tz = draw(st.sampled_from(TZS))
        valid_from = (base - timedelta(hours=draw(st.integers(0, 6)))).replace(tzinfo=tz)
        valid_to = valid_from + timedelta(hours=draw(st.sampled_from([24, 30, 9, 2])))
    else:
        valid_from = draw(st.one_of(near_instant(base), near_instant(base),
                                    near_instant(base), st.none()))
        valid_to = draw(st.one_of(near_instant(base + timedelta(hours=12)),
                                  near_instant(base + timedelta(hours=12)),
                                  near_instant(base), st.none()))
    groups = []
    if draw(st.integers(0, 9)):
        head = draw(taf_group(base, "BASE"))
        groups.append(head.model_copy(update={"valid_from": valid_from or head.valid_from,
                                              "valid_to": valid_to or head.valid_to}))
    groups += draw(st.lists(taf_group(base), max_size=4))
    return TafDecoded(icao=draw(icaos or st.sampled_from(ICAOS)), raw="", valid_from=valid_from,
                      valid_to=valid_to, groups=groups)


flag_value = st.sampled_from([f.value for f in Flag] + list(Flag))
text = st.text(alphabet="AB12/ -\u3000\t", max_size=6)
dabs_hit = st.fixed_dictionaries({}, optional={
    "area": st.one_of(text, st.none(), st.integers(-3, 3)),
    "summary": text, "flag": flag_value, "note": st.one_of(st.none(), text)})
notam = st.fixed_dictionaries({}, optional={
    "id": st.one_of(text, st.none(), st.integers(0, 99)), "summary": text, "flag": flag_value})


reference_now = st.one_of(st.none(),
                          st.sampled_from(TZS).map(lambda tz: BASE_NOW.replace(tzinfo=tz)))


@st.composite
def flight_times(draw, base: datetime):
    """(etd, eta): unknown, near the TAF validity, or anywhere."""
    etd = draw(st.one_of(st.none(), near_instant(base), near_instant(base),
                         instant(base)))
    eta = draw(st.one_of(
        st.none(),
        near_instant(base),
        st.integers(-30, 600).map(lambda m: None if etd is None else etd + timedelta(minutes=m)),
    ))
    return etd, eta


@st.composite
def evaluate_args(draw):
    now = draw(reference_now)
    base = (now or BASE_NOW).replace(tzinfo=None)
    etd, eta = draw(flight_times(base))
    roles = draw(st.one_of(
        st.none(),
        st.dictionaries(st.sampled_from(ICAOS), st.sampled_from(ROLES), max_size=4),
        st.permutations(ICAOS[:3]).map(lambda i: dict(zip(i, ["dep", "dest", "altn"],
                                                          strict=True))),
    ))
    taf_icaos = st.sampled_from(sorted(roles or {}) or ICAOS) | st.sampled_from(ICAOS)
    return dict(  # noqa: C408
        metars=draw(st.lists(metar(base), max_size=4)),
        thresholds=draw(thresholds()),
        tafs=draw(st.one_of(st.none(), st.lists(taf(base, taf_icaos), max_size=4))),
        dabs_hits=draw(st.one_of(st.none(), st.lists(dabs_hit, max_size=2))),
        notams=draw(st.one_of(st.none(), st.lists(notam, max_size=2))),
        roles=roles,
        available=draw(st.sampled_from([True, True, True, False])),
        source=draw(st.sampled_from([None, "aviationweather.gov"])),
        now=now,
        etd=etd,
        eta=eta,
        metar_representative_min=draw(st.sampled_from([120, 60, 90.5, 0, 240.0])),
    )


# --- properties -------------------------------------------------------------------

@DIFF
@given(args=evaluate_args())
def test_evaluate(args):
    p = py_result(py.evaluate(**args))
    r = rs.minima_evaluate(**args)
    assert_same_result(p, r)


@DIFF
@given(m=metar(), t=thresholds(), role=st.sampled_from([None, *ROLES]),
       now=reference_now,
       taf_missing=st.booleans())
def test_evaluate_station(m, t, role, now, taf_missing):
    p = py_rows(py.evaluate_station(m, t, role, now=now, taf_missing=taf_missing))
    r = rs.minima_evaluate_station(m, t, role, now=now, taf_missing=taf_missing)
    assert_rows_equal(p, r)


@DIFF
@given(code=wx_code)
def test_wx_components(code):
    assert sorted(py.wx_components(code)) == rs.minima_wx_components(code)


@DIFF
@given(t=thresholds())
def test_rejected_thresholds(t):
    assert py.sanitize_thresholds(t)[1] == rs.minima_rejected_thresholds(t)


# --- replay: the real minima profiles against realistic METARs ----------------------

PROFILE_DIR = REPO / "backend" / "app" / "config" / "minima"
PROFILE_FILES = sorted(PROFILE_DIR.glob("*.yaml"))
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def _m(icao, raw, minutes_old=20, **kw):
    base = dict(icao=icao, raw=raw, observed=NOW - timedelta(minutes=minutes_old),  # noqa: C408
                clouds_reported=True)
    base.update(kw)
    return MetarDecoded(**base)


def L(cover, base=None):
    return CloudLayer(cover=cover, base_ft_agl=base)


SCENARIOS = {
    "cavok": [_m("LSGG", "LSGG 281150Z 24006KT CAVOK 08/02 Q1024", wind_dir_deg=240,
                 wind_speed_kt=6, visibility_km=10, qnh_hpa=1024)],
    "bise_gusty": [_m("LSGG", "LSGG 281150Z 05018G32KT 9999 FEW040 04/M03 Q1031",
                      wind_dir_deg=50, wind_speed_kt=18, wind_gust_kt=32, visibility_km=10,
                      clouds=[L("FEW", 4000)], qnh_hpa=1031)],
    "fog": [_m("LSMP", "LSMP 280720Z 00000KT 0300 FG VV001 01/01 Q1028", wind_dir_deg=0,
               wind_speed_kt=0, visibility_km=0.3, clouds=[L("VV", 100)], phenomena=["FG"],
               qnh_hpa=1028)],
    "obscured_ovx": [_m("LSZB", "LSZB 281150Z VRB02KT 0800 FZFG OVX 00/M00 Q1030",
                        wind_variable=True, wind_speed_kt=2, visibility_km=0.8,
                        clouds=[L("OVX", 0)], phenomena=["FZFG"], qnh_hpa=1030)],
    "low_bkn_rain": [_m("LSGG", "LSGG 281150Z 22014KT 6000 -RA BKN012 OVC025 09/08 Q1004",
                        wind_dir_deg=220, wind_speed_kt=14, visibility_km=6,
                        clouds=[L("BKN", 1200), L("OVC", 2500)], phenomena=["-RA"],
                        qnh_hpa=1004)],
    "thunder": [_m("LSZB", "LSZB 281150Z 25015G30KT 4000 +TSRAGR SCT020CB BKN030 Q1009",
                   wind_dir_deg=250, wind_speed_kt=15, wind_gust_kt=30, visibility_km=4,
                   clouds=[L("SCT", 2000), L("BKN", 3000)], phenomena=["+TSRAGR", "VCSH"],
                   qnh_hpa=1009)],
    "vrb_strong": [_m("LSMP", "LSMP 281150Z VRB16KT 9999 SCT045 Q1018", wind_variable=True,
                      wind_speed_kt=16, visibility_km=10, clouds=[L("SCT", 4500)],
                      qnh_hpa=1018)],
    "stale_no_sky": [_m("LSGG", "LSGG 280850Z 27008KT 9999 Q1020", minutes_old=190,
                        wind_dir_deg=270, wind_speed_kt=8, visibility_km=10,
                        clouds_reported=False, qnh_hpa=1020)],
    "bkn_no_base": [_m("LSGG", "LSGG 281150Z 30004KT 9999 BKN/// Q1019", wind_dir_deg=300,
                       wind_speed_kt=4, visibility_km=10, clouds=[L("BKN")], qnh_hpa=1019)],
    "future_undated": [_m("LSGG", "LSGG 281350Z 20005KT 9999 Q1015", minutes_old=-120,
                          wind_dir_deg=200, wind_speed_kt=5, visibility_km=10,
                          qnh_hpa=1015),
                       _m("LSMP", "LSMP 28....Z 20005KT 9999 Q1015", observed=None,
                          wind_dir_deg=200, wind_speed_kt=5, visibility_km=10,
                          qnh_hpa=1015)],
    "empty_report": [_m("LSGG", "   ", observed=None, clouds_reported=None)],
    "xwind_unknown": [_m("LSGG", "LSGG 281150Z 31011KT 9999 SCT050 Q1022", wind_dir_deg=310,
                         wind_speed_kt=11, visibility_km=10, clouds=[L("SCT", 5000)],
                         qnh_hpa=1022)],
}
ROUTE_ROLES = {"LSGL": "dep", "LSGG": "dest", "LSMP": "altn"}
def _taf(icao, body):
    return decode_taf({"icaoId": icao, "rawTAF": f"TAF {icao} 280500Z {body}",
                       "issueTime": "2026-11-28T05:00:00Z"})


TAFS = [
    _taf("LSGG", "2806/2912 24008KT 9999 SCT040 BECMG 2811/2813 30018G30KT 6000 -RA BKN012 "
                 "TEMPO 2812/2816 2500 +TSRA BKN008CB PROB30 2813/2815 0800 FG"),
    _taf("LSZB", "2806/2906 VRB03KT CAVOK FM281300 25012KT 9999 FEW050"),
    _taf("LSMP", "2806/2812 05010KT 9999 BKN030"),  # ends before the later windows
]
# ETD/ETA: inside the TAFs, across LSMP's end, METAR far from ETD, ETA unknown.
WINDOWS = {
    "now-1h": (NOW, NOW + timedelta(hours=1)),
    "afternoon": (NOW + timedelta(hours=1, minutes=30), NOW + timedelta(hours=3)),
    "tomorrow": (NOW + timedelta(hours=20), NOW + timedelta(hours=21)),
    "eta-unknown": (NOW + timedelta(minutes=30), None),
}


def test_profile_files_found():
    names = {p.name for p in PROFILE_FILES}
    assert {"student.yaml", "ppl_standard.yaml", "ch_vfr_legal.yaml"} <= names


@pytest.mark.parametrize("profile", PROFILE_FILES, ids=lambda p: p.relative_to(REPO).as_posix())
@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
@pytest.mark.parametrize("roles", [ROUTE_ROLES, {"LSGG": "dep", "LSZB": "dest"}, None],
                         ids=["route", "dep-dest", "no-roles"])
@pytest.mark.parametrize("window", sorted(WINDOWS))
def test_replay_profiles(profile, scenario, roles, window):
    t = yaml.safe_load(profile.read_text())["thresholds"]
    etd, eta = WINDOWS[window]
    args = dict(metars=SCENARIOS[scenario], thresholds=t, tafs=TAFS, roles=roles,  # noqa: C408
                dabs_hits=[{"area": "LS-R4", "summary": "active 0800-1600Z"}],
                notams=[{"id": "A1234/26", "summary": "RWY 05 closed", "flag": "CAUTION"}],
                source="aviationweather.gov", now=NOW, etd=etd, eta=eta)
    assert_same_result(py_result(py.evaluate(**args)), rs.minima_evaluate(**args))


# --- edge cases that once diverged, and the remaining divergences ----------------------

STUDENT = yaml.safe_load((PROFILE_DIR / "student.yaml").read_text())["thresholds"]


READING_FIELDS = ("wind_dir_deg", "wind_speed_kt", "wind_gust_kt", "visibility_km", "qnh_hpa")
BAD_READINGS = (NAN, INF, -INF, -1.0, -0.0)


@pytest.mark.parametrize("field", READING_FIELDS)
@pytest.mark.parametrize("bad", BAD_READINGS, ids=repr)
def test_nonfinite_readings_are_missing(field, bad):
    """Since d17f4f1 Python's MetarDecoded turns NaN/inf (and a negative
    visibility, wind speed or gust) into None: INCOMPLETE, never OK. The Rust
    binding gets the *unvalidated* values (``model_construct``) and must reach
    the same rows on its own (``reading_or_missing``)."""
    fields = dict(icao="LSGG", raw="x", observed=NOW - timedelta(minutes=5),  # noqa: C408
                  wind_dir_deg=270.0, wind_speed_kt=5.0, wind_gust_kt=12.0,
                  visibility_km=10.0, qnh_hpa=1020.0, clouds=[], clouds_reported=True,
                  phenomena=[], wind_variable=False)
    fields[field] = bad
    validated = MetarDecoded(**fields)
    raw = MetarDecoded.model_construct(**fields)
    assert getattr(raw, field) is bad
    p = py_rows(py.evaluate_station(validated, STUDENT, "dep", now=NOW))
    r = rs.minima_evaluate_station(raw, STUDENT, "dep", now=NOW)
    assert_rows_equal(p, r)


def test_nan_visibility_reads_incomplete():
    m = MetarDecoded.model_construct(icao="LSGG", raw="x", observed=None, wind_dir_deg=270.0,
                                     wind_speed_kt=5.0, wind_gust_kt=None, wind_variable=False,
                                     visibility_km=NAN, clouds=[], clouds_reported=True,
                                     phenomena=[], qnh_hpa=None)
    vis = rs.minima_evaluate_station(m, STUDENT, "dep")[0]
    assert vis["value"] == "n/a"
    assert vis["flag"] == "INCOMPLETE"


WRONG_TYPES = [
    {"ceiling_min_ft_agl": True},       # a bool is not a number
    {"ceiling_min_ft_agl": "1500"},     # nor is a string
    {"wind_max_kt": 20, "bands": None},  # bands must be a dict
    {"metar_max_age_min": None},        # null for a known numeric key
    {"visibility_min_km": 2**70},       # beyond 1e9 (and beyond 64 bits)
    {"phenomena_nogo": "TS"},           # a code list must be a list of str
    {"phenomena_caution": ["BR", 3]},
    {"bands": {"wind_caution_kt": "15", 9: NAN}},
]


@pytest.mark.parametrize("t", WRONG_TYPES, ids=repr)
def test_wrongly_typed_thresholds_are_rejected_alike(t):
    """Since 9e0bc55 both engines reject a wrongly typed limit and report it
    in the INCOMPLETE "Minima profile" row (they used to diverge: Python used
    a bool as 0/1 or crashed, Rust raised ValueError)."""
    m = _m("LSGG", "x", visibility_km=10, wind_dir_deg=270, wind_speed_kt=5,
           wind_gust_kt=9, clouds=[L("BKN", 3000)], phenomena=["-RA"])
    args = dict(metars=[m], thresholds=t, roles={"LSGG": "dep"}, now=NOW)  # noqa: C408
    p = py_result(py.evaluate(**args))
    assert p["rows"][0]["label"] == "Minima profile"
    assert_same_result(p, rs.minima_evaluate(**args))


@pytest.mark.parametrize("t", [None, [], "student"], ids=repr)
def test_thresholds_not_a_dict(t):
    m = _m("LSGG", "x", visibility_km=10, wind_dir_deg=270, wind_speed_kt=5)
    p = py_result(py.evaluate([m], t))
    assert p["rows"][0]["value"] == "invalid value for thresholds"
    assert_same_result(p, rs.minima_evaluate([m], t))


def test_divergence_cloud_base_beyond_64_bits():
    """The one value the binding still refuses: Python keeps an unbounded int
    cloud base; Rust stores feet in i64."""
    m = _m("LSGG", "x", visibility_km=10, clouds=[L("BKN", 2**70)])
    rows = py.evaluate_station(m, STUDENT, None)
    assert rows[1].flag == Flag.OK
    with pytest.raises(OverflowError):
        rs.minima_evaluate_station(m, STUDENT, None)
