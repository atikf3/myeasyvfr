"""Characterization tests pinning behaviour of functions refactored for Sonar
S3776 (cognitive complexity). Expected values were recorded against the
pre-refactor code (and a randomised old-vs-new differential run), so they pin
the existing output, not a re-interpretation of it."""

import pytest

from app.assemble.geo import _foreign_idents
from app.assemble.sections import dabs as dabs_section
from app.assemble.sections import performance as perf_section
from app.assemble.sections import route as route_section
from app.config_loader import validate_document
from app.engine import minima
from app.ingest.dabs import DabsArea, DabsResult
from app.ingest.route_import.garmin_fpl import parse_garmin_fpl
from app.models.aircraft import AircraftPerformance, PerformanceTable
from app.models.briefing import Flag
from app.models.flight import Leg, Route
from app.models.weather import CloudLayer, MetarDecoded


def _route(dep="LSGL", dst="LSGG", alt=None, legs=()):
    # Route now requires >= 1 leg (v0.17.2). These section-level tests pin
    # behaviour that does not depend on legs (or on having none), so build a
    # valid route and then swap the legs in unvalidated.
    r = Route(departure=dep, destination=dst, alternate=alt,
              legs=[Leg(from_wp=dep, to_wp=dst, true_course_deg=0, distance_nm=1)],
              cruise_tas_kt=100, cruise_altitude_ft=4500, wind_dir_deg=0, wind_speed_kt=0)
    return r.model_copy(update={"legs": list(legs)})


def _leg(a=(None, None), b=(None, None), frm="W1", to="W2"):
    return Leg(from_wp=frm, to_wp=to, true_course_deg=10, distance_nm=5,
               from_lat=a[0], from_lon=a[1], to_lat=b[0], to_lon=b[1])


# --- minima ------------------------------------------------------------------

THRESHOLDS = {
    "visibility_min_km": 5, "ceiling_min_ft_agl": 2500, "wind_max_kt": 25,
    "gust_spread_max_kt": 10, "phenomena_nogo": ["TS"], "phenomena_caution": ["RA"],
    "bands": {"visibility_caution_km": 8, "ceiling_caution_ft_agl": 3000, "wind_caution_kt": 20},
}


def test_station_rows_full_order_and_flags():
    m = MetarDecoded(
        icao="LSGG", raw="x", wind_dir_deg=240, wind_speed_kt=22, wind_gust_kt=35,
        visibility_km=6, clouds=[CloudLayer(cover="BKN", base_ft_agl=2800)],
        phenomena=["RA", "BR"], qnh_hpa=1013.4,
    )
    rows = minima.evaluate_station(m, THRESHOLDS, "dep")
    assert [(r.label, r.value, r.threshold, r.flag) for r in rows] == [
        ("LSGG (dep) visibility", "6 km", "≥ 5 km", Flag.CAUTION),
        ("LSGG (dep) ceiling", "2800 ft", "≥ 2500 ft AGL", Flag.CAUTION),
        ("LSGG (dep) wind", "240°/22 kt", "≤ 25 kt", Flag.CAUTION),
        ("LSGG (dep) gust spread", "13 kt (G35)", "≤ 10 kt", Flag.NOGO),
        ("LSGG (dep) crosswind", "not evaluated", "no limit in profile", Flag.INCOMPLETE),
        ("LSGG (dep) phenomena", "RA", "no significant wx", Flag.CAUTION),
        ("LSGG (dep) QNH", "1013 hPa", "info", Flag.INFO),
    ]


def test_station_rows_missing_data():
    rows = minima.evaluate_station(MetarDecoded(icao="LSGL", raw="x"), THRESHOLDS)
    assert [(r.label, r.value, r.threshold, r.flag) for r in rows] == [
        ("LSGL visibility", "n/a", "≥ 5 km", Flag.INCOMPLETE),
        ("LSGL ceiling", "no BKN/OVC", "≥ 2500 ft AGL", Flag.OK),
        ("LSGL wind", "n/a", "≤ 25 kt", Flag.INCOMPLETE),
    ]
    # Missing data is INCOMPLETE (verify manually), never INFO.
    # No thresholds at all: every core check is an explicit "not evaluated" row.
    rows = minima.evaluate_station(MetarDecoded(icao="LSGL", raw="x", wind_speed_kt=5), {})
    no_limit = ("not evaluated", "no limit in profile", Flag.INCOMPLETE)
    assert [(r.label, r.value, r.threshold, r.flag) for r in rows] == [
        ("LSGL visibility", *no_limit),
        ("LSGL ceiling", *no_limit),
        ("LSGL wind", *no_limit),
        ("LSGL gust spread", *no_limit),
    ]


def test_station_phenomena_nogo_beats_caution_and_info_fallback():
    m = MetarDecoded(icao="LSGL", raw="x", visibility_km=10, phenomena=["TS", "RA"])
    row = next(r for r in minima.evaluate_station(m, THRESHOLDS) if "phenomena" in r.label)
    assert (row.value, row.flag) == ("TS", Flag.NOGO)
    m = MetarDecoded(icao="LSGL", raw="x", visibility_km=10, phenomena=["BR", "HZ"])
    row = next(r for r in minima.evaluate_station(m, THRESHOLDS) if "phenomena" in r.label)
    assert (row.value, row.flag) == ("BR, HZ", Flag.INFO)


# --- geo ---------------------------------------------------------------------

def test_foreign_idents_order_and_dedup():
    legs = [
        _leg(a=(46.5, 6.6), b=(45.0, 6.6), frm="LSGL", to="FOO"),
        _leg(a=(46.5, 11.0), b=(None, 7.0), frm="BAR", to="BAZ"),
        _leg(a=(45.0, 6.6), b=(46.5, 6.6), frm="FOO", to="LSGL"),
    ]
    r = _route(dep="lfsb", dst="LSGG", alt="EDDM", legs=legs)
    assert _foreign_idents(r) == ["LFSB", "EDDM", "FOO", "BAR"]


# --- DABS section ------------------------------------------------------------

def test_dabs_section_fallback_to_aerodrome_points():
    near = DabsArea("A1", "0400 - 1800", "GND", "UNL", "rem", (46.55, 6.62), 1.0)
    far = DabsArea("A2", "0400 - 1800", "GND", "UNL", "far", (47.46, 8.55))
    nocentre = DabsArea("A3", "0400 - 1800", "GND", "UNL", "nc")
    sec = dabs_section.build_dabs_section(
        _route(), DabsResult(areas=[near, far, nocentre], available=True, source="s"))
    assert sec.flag == Flag.CAUTION
    # Manual route (no leg coordinates): the limitation is stated explicitly.
    assert [i["label"] for i in sec.items] == [
        "Proximity check limited", "⚠ A1", "A2", "? A3"]
    assert sec.items[0]["flag"] == "INFO"
    assert sec.items[1]["value"] == "0400 - 1800Z · GND–UNL · r 1.0 NM"
    assert sec.items[1]["note"].startswith("edge 0.")
    assert sec.items[2]["flag"] is None
    # No centre point -> cannot be proximity-checked -> manual check, not ignored.
    assert sec.items[3]["flag"] == "INCOMPLETE"


def test_dabs_section_no_reference_points_and_track_priority():
    area = DabsArea("A1", "0400 - 1800", "GND", "UNL", "rem", (46.55, 6.62))
    # Unknown aerodromes and no coordinates: no proximity possible -> not
    # checked, so INCOMPLETE (never silently INFO).
    sec = dabs_section.build_dabs_section(
        _route("LSXX", "LSYY"), DabsResult(areas=[area], available=True))
    assert sec.flag == Flag.INCOMPLETE
    # Track coordinates supersede aerodromes.
    leg = _leg(a=(46.5, 6.5), b=(46.6, 6.7))
    sec = dabs_section.build_dabs_section(
        _route("LSXX", "LSYY", legs=[leg]), DabsResult(areas=[area], available=True))
    assert sec.flag == Flag.CAUTION


def test_dabs_section_unavailable_and_empty_and_foreign():
    sec = dabs_section.build_dabs_section(_route("LSGL", "LIMC"), DabsResult(available=False))
    assert sec.available is False
    assert sec.items[1]["label"] == "DABS"
    assert sec.items[0]["label"] == "⚠ Out of DABS coverage"
    sec = dabs_section.build_dabs_section(_route(), DabsResult(available=True))
    assert sec.flag == Flag.OK
    assert sec.items[0]["value"] == "no active areas published"


# --- performance section -----------------------------------------------------

_TABLE = PerformanceTable(
    weight_lb=2000, pressure_altitudes_ft=[0, 5000], temperatures_c=[0, 30],
    distances_m=[[300, 350], [400, 450]], source="AFM fig")


def _metar(icao, temp):
    return MetarDecoded(icao=icao, raw="x", elevation_ft=1411.0, qnh_hpa=1013.0, temp_c=temp)


def test_performance_rows_table_lookup_outside_and_missing():
    ac = type("A", (), {"performance": AircraftPerformance(
        takeoff_distance_50ft=_TABLE, landing_distance_50ft=_TABLE)})()
    prof = type("P", (), {"source": None})()
    sec = perf_section._performance_section(
        ac, prof, _route("LSGL", "LSGG"),
        [_metar("LSGL", 15.0), _metar("LSGG", 45.0)], {"LSGL": "dep", "LSGG": "dest", "LSZH": "altn"})
    labels = [(i["label"], i["value"]) for i in sec.items]
    assert labels[0][0] == "LSGL (dep) density altitude"
    assert labels[0][1].endswith(" ft")
    assert labels[2] == ("LSZH (altn) density altitude", "not computed")
    assert labels[3][1].endswith(" m")
    assert labels[4] == ("Landing dist. 50 ft, LSGG", "outside AFM table")
    assert sec.items[4]["flag"] == "CAUTION"
    assert sec.flag == Flag.CAUTION
    assert sec.source.endswith("AFM tables: aircraft profile")

    # Aerodrome without conditions, and aircraft without tables.
    sec = perf_section._performance_section(ac, prof, _route("LSZH", "LSZH"), [], {})
    assert [i["value"] for i in sec.items] == ["not computed", "not computed"]
    assert sec.available is False
    ac = type("A", (), {"performance": None})()
    sec = perf_section._performance_section(ac, prof, _route(), [], {})
    assert [i["value"] for i in sec.items] == ["no AFM table in profile"] * 2


# --- route briefing section --------------------------------------------------

_CLUBS = {
    "LSGL": {"club": {"name": "ACL"}, "sector_procedures": [
        {"phase": "departure", "label": "Dep", "description": "a  b\n c", "note": "n"},
        {"phase": "Arrival", "label": "", "description": "d"},
        {"phase": "special", "label": "S", "description": "e"}],
        "checklist": [{"item": "A", "url": "https://x.y/a", "kind": "tool"},
                      {"item": "A", "url": "https://x.y/b"},
                      {"item": "B", "url": "CONFIRM: later", "note": "nb"}]},
    "LSGG": {"sector_procedures": [], "checklist": None},
}


def test_route_briefing_procedures_checklist_and_not_on_file(monkeypatch):
    monkeypatch.setattr(route_section, "load_club_config", lambda icao: _CLUBS.get(icao, {}))
    sec = route_section._route_briefing_section(_route("LSGL", "LSGG"), (46.5, 6.6))
    rows = [(i["label"], i["value"], i.get("note")) for i in sec.items[4:]]
    assert rows == [
        ("LSGL departure: Dep", "a b c", "n"),
        ("LSGL special: S", "e", None),
        ("B", "link not yet configured", "nb"),
        ("Club procedures (LSGG)", "not on file",
         "LSGG has not supplied LSGG procedures yet — brief from the current VAC."),
    ]
    assert [(r.label, r.url) for r in sec.resources if r.label == "A"] == [("A", "https://x.y/a")]
    assert sec.source == (
        "Route summary · ACL, LSGG club config · verify against current documentation before flight")


def test_route_briefing_local_flight_gets_all_phases(monkeypatch):
    monkeypatch.setattr(route_section, "load_club_config", lambda icao: _CLUBS.get(icao, {}))
    sec = route_section._route_briefing_section(_route("LSGL", "LSGL"), (46.5, 6.6))
    labels = [i["label"] for i in sec.items[4:]]
    assert labels == ["LSGL departure: Dep", "LSGL arrival", "LSGL special: S", "B"]


# --- config validate_document ------------------------------------------------

def _err(kind, key, data):
    with pytest.raises((ValueError, KeyError)) as ei:
        validate_document(kind, key, data)
    return type(ei.value).__name__, str(ei.value)


def test_validate_document_errors():
    assert _err("aircraft", "x", [1]) == (
        "ValueError", "The document must be a YAML mapping (key: value pairs).")
    assert _err("bogus", "k", {}) == ("KeyError", "'bogus'")
    assert _err("links", "default", {"nope": []})[1].startswith("Unknown link section(s): nope.")
    assert _err("frequencies", "default", {"nope": []})[1] == (
        "Unknown section(s): nope. Use emergency, aerodromes, airspace.")
    assert _err("aircraft", "HB-OJI", {"verified": True, "verified_by": "me"})[1].startswith(
        "verified, verified_by can't be set by editing.")


# --- Garmin FPL --------------------------------------------------------------

def _fpl(route_xml="", alt="<altitude-ft>5000</altitude-ft>"):
    wp = ("<waypoint><identifier>{}</identifier><type>{}</type><lat>{}</lat><lon>{}</lon></waypoint>")
    table = (wp.format("LSGL", "AIRPORT", "46.5", "6.6") + wp.format("TP", "USER", "46.7", "7.0")
             + wp.format("LSZB", "AIRPORT", "46.9", "7.5") + wp.format("BAD", "AIRPORT", "x", "7")
             + "<waypoint><identifier>NOLAT</identifier><lon>7</lon></waypoint>")
    return (f"<flight-plan><flight-data>{alt}</flight-data><waypoint-table>{table}</waypoint-table>"
            f"{route_xml}</flight-plan>")


def _wp_names(imported):
    return [w.name for w in imported.waypoints]


def test_garmin_table_order_when_no_route_block():
    r = parse_garmin_fpl(_fpl())
    assert _wp_names(r) == ["LSGL", "TP", "LSZB"]
    assert r.cruise_altitude_ft == 5000


def test_garmin_route_order_skips_unknown_and_bad_altitude():
    route = ("<route>" + "".join(
        f"<route-point><waypoint-identifier>{i}</waypoint-identifier></route-point>"
        for i in ("LSZB", "ZZ", "TP", "LSGL")) + "</route>")
    r = parse_garmin_fpl(_fpl(route, alt="<altitude-ft>abc</altitude-ft>"))
    assert _wp_names(r) == ["LSZB", "TP", "LSGL"]
    assert r.cruise_altitude_ft is None


def test_garmin_too_few_waypoints():
    route = "<route><route-point><waypoint-identifier>TP</waypoint-identifier></route-point></route>"
    fpl = _fpl(route)
    with pytest.raises(ValueError, match="fewer than two usable waypoints"):
        parse_garmin_fpl(fpl)
