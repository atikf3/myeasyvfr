"""ENGINE_BACKEND=rust / shadow with the real Rust extension, end to end.

The briefing endpoint must return identical JSON (and HTML) under ``python``
and ``rust`` for the demo flight and varied flights, without any call falling
back to Python, and ``shadow`` must report no mismatch. Skipped without the
extension (build: engine-rs/README.md), except where VFR_REQUIRE_RS=1 (the CI
"Rust engine" job), so a broken build can never pass as "skipped".
"""

from __future__ import annotations

import os

import pytest
import respx
from test_api_main import METARS, PDF, TAFS

from app.demo import demo_flight
from app.engine import backend
from app.engine.backend import Backend
from app.ingest.cache import shared_cache
from app.ingest.dabs import DABS_TODAY_URL, DABS_TOMORROW_URL
from app.ingest.weather_avwx import AVWX_BASE

if os.environ.get("VFR_REQUIRE_RS") == "1":
    import vfr_engine_py as rs
else:
    rs = pytest.importorskip("vfr_engine_py")

ATTEMPTS = 3  # the briefing text has minute-resolution clock stamps


def _metar(icao, raw, **kw):
    base = {"icaoId": icao, "rawOb": raw, "obsTime": 1795857600, "altim": 1018,
            "temp": 8, "dewp": 3, "fltCat": "VFR", "elev": 482}
    base.update(kw)
    return base


ROUGH_METARS = [
    _metar("LSGS", "METAR LSGS 270920Z 25018G32KT 4000 TSRA BKN012 OVC025 24/20 Q1003",
           wdir=250, wspd=18, wgst=32, visib="4000",
           clouds=[{"cover": "BKN", "base": 1200}, {"cover": "OVC", "base": 2500}],
           wxString="TSRA", altim=1003, temp=24, dewp=20, fltCat="MVFR"),
    _metar("LSGG", "METAR LSGG 270920Z VRB03KT 0800 FG VV002 02/02 Q1030",
           wdir="VRB", wspd=3, visib="0800", clouds=[{"cover": "OVX", "base": 200}],
           wxString="FG", altim=1030, temp=2, dewp=2, fltCat="LIFR", elev=430),
]

PERFORMANCE = {
    "takeoff_distance_50ft": {
        "weight_lb": 2325, "pressure_altitudes_ft": [0, 2000, 4000],
        "temperatures_c": [0, 15, 30],
        "distances_m": [[450, 490, 530], [520, 570, 620], [610, 670, 730]],
        "source": "TEST TABLE — not AFM data",
    },
    "landing_distance_50ft": {
        "weight_lb": 2325, "pressure_altitudes_ft": [0, 1000, 3000],
        "temperatures_c": [0, 10, 30],
        "distances_m": [[400, 410, 440], [420, 430, 465], [455, 470, 505]],
        "source": "TEST TABLE — not AFM data",
    },
}


def _flight(**changes) -> dict:
    f = demo_flight().model_dump(mode="json")
    for key, value in changes.items():
        if key.startswith("route."):
            f["route"][key.removeprefix("route.")] = value
        else:
            f[key] = value
    return f


def _hboji_override(**changes) -> dict:
    from app.config_loader import get_aircraft_profile

    ac = get_aircraft_profile("hboji-community").aircraft.model_dump(mode="json")
    ac.update(changes)
    return ac


FLIGHTS = {
    "demo": {},
    "headwind-not-flyable": {"route.wind_dir_deg": 132, "route.wind_speed_kt": 140},
    "strong-crosswind": {"route.wind_dir_deg": 40, "route.wind_speed_kt": 45,
                         "route.mag_var_deg": 3.5},
    "over-mtow": {"load_lb": {"front_seats": 520, "baggage": 120}, "fuel_usg": 48},
    "unknown-station": {"load_lb": {"front_seats": 340, "bagage": 30}},
    "low-fuel-and-short-reserve": {"fuel_usg": 5,
                                   "fuel_plan": {"reserve_time_h": 0.25, "extra_usg": 1.5,
                                                 "alternate_time_h": 0.4}},
    "legal-minima-no-alternate": {"minima_profile_id": "ch_vfr_legal",
                                  "route.alternate": None},
    "ppl-minima-override": {"minima_profile_id": "ppl_standard",
                            "minima_override": {"visibility_min_km": 9,
                                                "crosswind_max_kt": 8}},
    "afm-tables": {"aircraft_override": None},  # filled in below (needs config)
}


def _resolve(name: str) -> dict:
    if name == "afm-tables":
        return _flight(aircraft_override=_hboji_override(performance=PERFORMANCE))
    return _flight(**FLIGHTS[name])


@pytest.fixture(autouse=True)
def _restore_backend():
    reporter = backend._reporter
    yield
    backend.configure(Backend.PYTHON, reporter=reporter)


def _mock(metars):
    from app import main as main_mod

    day = main_mod._etd_swiss_date(demo_flight())
    m = respx.mock(assert_all_called=False)
    m.get(f"{AVWX_BASE}/metar").respond(200, json=metars)
    m.get(f"{AVWX_BASE}/taf").respond(200, json=TAFS)
    for url in (DABS_TODAY_URL, DABS_TOMORROW_URL):
        m.get(url).respond(200, content=PDF, headers={"content-type": "application/pdf"})
    return m, day


async def _brief(client, mode: Backend, path: str, flight: dict):
    backend.configure(mode, extension=rs if mode is not Backend.PYTHON else None)
    shared_cache.clear()  # every run fetches "live": same freshness text
    r = await client.post(path, json=flight)
    assert r.status_code == 200, r.text
    if path == "/briefing":
        body = r.json()
        body.pop("generated_at")
        return body
    return r.text


async def _identical_under_rust(client, path: str, flight: dict):
    """python, rust, python: a clock tick between the two Python runs (the
    only nondeterminism) retries the triple; otherwise rust must match."""
    for _ in range(ATTEMPTS):
        before = await _brief(client, Backend.PYTHON, path, flight)
        rust = await _brief(client, Backend.RUST, path, flight)
        status = backend.status()
        after = await _brief(client, Backend.PYTHON, path, flight)
        if before == after:
            assert status["active"] == "rust"
            assert status["fallback_functions"] == []
            return before, rust
    pytest.fail("clock kept ticking across the comparison")


@pytest.mark.parametrize("metars", [METARS, ROUGH_METARS], ids=["fair", "rough"])
@pytest.mark.parametrize("name", list(FLIGHTS))
async def test_briefing_json_identical_under_rust(client, monkeypatch, name, metars):
    m, day = _mock(metars)
    monkeypatch.setattr("app.ingest.dabs.parse_bulletin_date", lambda _t: day)
    with m:
        python, rust = await _identical_under_rust(client, "/briefing", _resolve(name))
    assert rust == python


async def test_briefing_html_identical_under_rust(client, monkeypatch):
    m, day = _mock(ROUGH_METARS)
    monkeypatch.setattr("app.ingest.dabs.parse_bulletin_date", lambda _t: day)
    with m:
        python, rust = await _identical_under_rust(client, "/briefing.html", _resolve("demo"))
    assert rust == python


async def test_varied_flights_cover_the_verdicts(client, monkeypatch):
    """Guard against a vacuous comparison: the flights above do reach NOGO,
    CAUTION and computed AFM distances."""
    m, day = _mock(ROUGH_METARS)
    monkeypatch.setattr("app.ingest.dabs.parse_bulletin_date", lambda _t: day)
    with m:
        over = await _brief(client, Backend.RUST, "/briefing", _resolve("over-mtow"))
        afm = await _brief(client, Backend.RUST, "/briefing", _resolve("afm-tables"))
    assert over["overall"] == "NOGO"
    perf = next(s for s in afm["sections"] if s["title"] == "Performance")
    assert any(i["value"].endswith(" m") for i in perf["items"])


@pytest.mark.parametrize("name", ["demo", "headwind-not-flyable", "over-mtow", "afm-tables"])
async def test_shadow_mode_reports_no_mismatch(client, monkeypatch, name):
    calls: list[tuple[str, str, str]] = []
    m, day = _mock(ROUGH_METARS)
    monkeypatch.setattr("app.ingest.dabs.parse_bulletin_date", lambda _t: day)
    with m:
        backend.configure(Backend.SHADOW, extension=rs,
                          reporter=lambda *args: calls.append(args))
        r = await client.post("/briefing", json=_resolve(name))
    assert r.status_code == 200, r.text
    assert calls == []
    assert backend.status()["active"] == "shadow"
