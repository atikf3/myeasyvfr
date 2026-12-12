"""Top-level endpoints of app.main: /briefing*, /route/import, profile resolution.

All outbound HTTP (aviationweather.gov, skybriefing DABS) is mocked with respx;
the process-wide TTL cache is cleared around every test so nothing leaks.
"""

import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import respx

from app.demo import demo_flight
from app.ingest.cache import shared_cache
from app.ingest.dabs import DABS_TODAY_URL, DABS_TOMORROW_URL
from app.ingest.weather_avwx import AVWX_BASE

ROOT = Path(__file__).resolve().parents[2]
FPLS = ROOT / "backend" / "tests" / "fixtures"
PDF = (Path(__file__).parent / "fixtures" / "dabs_sample.pdf").read_bytes()

METARS = [
    {"icaoId": "LSGS", "rawOb": "METAR LSGS 270920Z 25005KT 9999 FEW050 08/03 Q1018",
     "obsTime": 1795857600, "wdir": 250, "wspd": 5, "clouds": [{"cover": "FEW", "base": 5000}],
     "altim": 1018, "temp": 8, "dewp": 3, "fltCat": "VFR", "elev": 482},
    {"icaoId": "LSGG", "rawOb": "METAR LSGG 270920Z 24008KT 9999 FEW040 08/03 Q1018",
     "obsTime": 1795857600, "wdir": 240, "wspd": 8, "clouds": [{"cover": "FEW", "base": 4000}],
     "altim": 1018, "temp": 8, "dewp": 3, "fltCat": "VFR", "elev": 430},
]


TAFS = [{"icaoId": "LSGG", "rawTAF": "TAF LSGG 270800Z 2709/2809 24008KT CAVOK",
         "issueTime": "2026-11-27T08:00:00Z", "validTimeFrom": 1795849200,
         "validTimeTo": 1795935600}]


@pytest.fixture(autouse=True)
def _clean_cache():
    shared_cache.clear()
    yield
    shared_cache.clear()


@pytest.fixture
def mock_net(monkeypatch):
    # The committed fixture PDF is dated 2026-06-19; pretend it is the bulletin
    # for the demo flight's day so the date check (tested separately) passes.
    from app import main as main_mod
    day = main_mod._etd_swiss_date(demo_flight())
    monkeypatch.setattr("app.ingest.dabs.parse_bulletin_date", lambda _t: day)
    with respx.mock(assert_all_called=False) as m:
        m.get(f"{AVWX_BASE}/metar").respond(200, json=METARS)
        # non-empty: empty lists are (by design) never cached
        m.get(f"{AVWX_BASE}/taf").respond(200, json=TAFS)
        m.get(DABS_TODAY_URL).respond(200, content=PDF,
                                      headers={"content-type": "application/pdf"})
        m.get(DABS_TOMORROW_URL).respond(200, content=PDF,
                                         headers={"content-type": "application/pdf"})
        yield m


def _flight(**changes) -> dict:
    f = demo_flight().model_dump(mode="json")
    f.update(changes)
    return f


def _section(body: dict, title_part: str) -> dict:
    return next(s for s in body["sections"] if title_part.lower() in s["title"].lower())


# ── health + simple briefing endpoints ───────────────────────────────────────

async def test_healthz(client):
    r = await client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["engine"]["configured"] == "python"
    assert body["engine"]["active"] == "python"
    assert body["engine"]["fell_back"] is False


async def test_post_briefing_json(client, mock_net):
    r = await client.post("/briefing", json=_flight())
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["overall"] in {"OK", "INCOMPLETE", "CAUTION", "NOGO"}
    assert b["sections"]
    assert b["disclaimer"]
    assert b["demo_data"] is True  # community HB-OJI profile is unverified
    assert b["flight"]["route"]["departure"] == "LSGL"
    assert _section(b, "weather")["available"] is True
    assert mock_net.calls.call_count >= 3  # metar + taf + dabs


async def test_briefing_uses_cache_then_refresh_bypasses(client, mock_net):
    await client.post("/briefing", json=_flight())
    n = mock_net.calls.call_count
    await client.post("/briefing", json=_flight())
    assert mock_net.calls.call_count == n  # served from cache
    await client.post("/briefing?refresh=true", json=_flight())
    assert mock_net.calls.call_count > n


async def test_briefing_weather_outage_degrades_not_fails(client, mock_net):
    mock_net.get(f"{AVWX_BASE}/metar").respond(503)
    mock_net.get(DABS_TODAY_URL).respond(500)
    r = await client.post("/briefing", json=_flight())
    assert r.status_code == 200
    b = r.json()
    assert _section(b, "weather")["available"] is False
    assert b["overall"] != "OK"


async def test_briefing_validation_error_is_422(client, mock_net):
    bad = _flight()
    del bad["route"]
    assert (await client.post("/briefing", json=bad)).status_code == 422


async def test_unknown_aircraft_and_minima_are_404(client, mock_net):
    r = await client.post("/briefing", json=_flight(aircraft_profile_id="nope"))
    assert r.status_code == 404
    r = await client.post("/briefing", json=_flight(minima_profile_id="nope"))
    assert r.status_code == 404


async def test_briefing_html(client, mock_net):
    r = await client.post("/briefing.html", json=_flight())
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "<html" in r.text.lower()
    assert "LSGL" in r.text
    assert "DEMO DATA" in r.text


async def test_briefing_html_checked_items_accepted(client, mock_net):
    r = await client.post("/briefing.html?checked=a&checked=b", json=_flight())
    assert r.status_code == 200


async def test_demo_json_and_html(client, mock_net):
    r = await client.get("/briefing/demo")
    assert r.status_code == 200
    b = r.json()
    assert b["flight"]["aircraft_profile_id"] == "hboji-community"
    assert b["flight"]["route"]["destination"] == "LSGS"
    h = await client.get("/briefing/demo.html")
    assert h.status_code == 200
    assert h.headers["content-type"].startswith("text/html")
    assert "LSGS" in h.text


async def test_demo_refresh_flag(client, mock_net):
    await client.get("/briefing/demo")
    n = mock_net.calls.call_count
    await client.get("/briefing/demo?refresh=true")
    assert mock_net.calls.call_count > n


# ── PDF ──────────────────────────────────────────────────────────────────────

def _weasyprint_ok() -> bool:
    try:
        from weasyprint import HTML  # noqa: F401
    except OSError:
        if os.getenv("MYEASYVFR_REQUIRE_PDF"):
            raise
        return False
    return True


async def test_briefing_pdf(client, mock_net):
    if not _weasyprint_ok():
        pytest.skip("WeasyPrint native libraries unavailable")
    r = await client.post("/briefing.pdf", json=_flight())
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == "inline; filename=vfr-briefing.pdf"
    assert r.content.startswith(b"%PDF-")


async def test_briefing_pdf_unavailable_is_503(client, mock_net, monkeypatch):
    from app import main
    from app.render.pdf import PdfUnavailable

    def boom(*_a, **_k):
        raise PdfUnavailable("no pango")

    monkeypatch.setattr(main, "render_pdf", boom)
    r = await client.post("/briefing.pdf", json=_flight())
    assert r.status_code == 503
    assert "no pango" in r.json()["detail"]
    assert "/briefing.html" in r.json()["detail"]


# ── DABS bulletin selection ──────────────────────────────────────────────────

def test_dabs_bulletin_selection():
    from datetime import date

    from app.ingest.dabs import SkyBriefingDabsProvider, UnpublishedDabsProvider
    from app.main import _dabs_provider_for

    f = demo_flight()
    today = date(2026, 6, 19)

    def pick(delta_days):
        etd = datetime(2026, 6, 19, 9, 0) + timedelta(days=delta_days)  # noqa: DTZ001 - etd_local is naive local time
        return _dabs_provider_for(f.model_copy(update={"etd_local": etd}), today=today)

    p0, p1 = pick(0), pick(1)
    assert isinstance(p0, SkyBriefingDabsProvider)
    assert p0.which == "today"
    assert p0.expected_date == date(2026, 6, 19)
    assert isinstance(p1, SkyBriefingDabsProvider)
    assert p1.which == "tomorrow"
    assert p1.expected_date == date(2026, 6, 20)
    assert pick(-2).which == "today"  # past: date check will refuse it
    # >= 2 days ahead: no bulletin exists yet, never tomorrow's.
    assert isinstance(pick(2), UnpublishedDabsProvider)
    assert isinstance(pick(5), UnpublishedDabsProvider)


async def test_far_future_etd_dabs_incomplete_not_tomorrows_bulletin(client):
    far = datetime.now() + timedelta(days=4)  # noqa: DTZ005 - etd_local is naive local time
    with respx.mock(assert_all_called=False) as m:
        m.get(url__regex=r".*aviationweather.*").respond(200, json=[])
        today_route = m.get(DABS_TODAY_URL).respond(200, content=b"x")
        tomorrow_route = m.get(DABS_TOMORROW_URL).respond(200, content=b"x")
        r = await client.post("/briefing", json=_flight(etd_local=far.isoformat()))
    assert r.status_code == 200
    sec = _section(r.json(), "DABS")
    assert sec["available"] is False
    assert sec["flag"] == "INCOMPLETE"
    assert "not yet published" in sec["source"]
    assert not today_route.called
    assert not tomorrow_route.called


async def test_route_import_rejects_oversized_upload(client):
    big = b"<gpx>" + b"x" * 1_100_000
    r = await client.post("/route/import", files={"file": ("big.gpx", big)})
    assert r.status_code == 413



async def test_future_etd_fetches_tomorrow_bulletin(client, mock_net, monkeypatch):
    from app import main as main_mod
    tomorrow = datetime.now(main_mod._CH_TZ) + timedelta(days=1)
    monkeypatch.setattr("app.ingest.dabs.parse_bulletin_date", lambda _t: tomorrow.date())
    etd = tomorrow.replace(tzinfo=None, microsecond=0).isoformat()
    mock_net.get(DABS_TODAY_URL).respond(500)
    r = await client.post("/briefing", json=_flight(etd_local=etd, use_utc=False))
    assert r.status_code == 200
    urls = [str(c.request.url) for c in mock_net.calls]
    assert DABS_TOMORROW_URL in urls
    assert DABS_TODAY_URL not in urls


# ── aircraft_override and private-profile resolution ─────────────────────────

async def test_aircraft_override_is_unverified_customised_copy(client, mock_net):
    from app.config_loader import get_aircraft_profile

    ac = get_aircraft_profile("hboji-community").aircraft.model_dump(mode="json")
    ac["registration"] = "HB-XYZ"
    r = await client.post("/briefing", json=_flight(aircraft_override=ac))
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["demo_data"] is True
    assert "HB-XYZ" in b["aircraft_label"]
    text = str(b["sections"])
    assert "Customized from hboji-community" in text
    assert "unverified" in text


async def test_private_profile_resolution(client, register, mock_net):
    from app.config_loader import get_aircraft_profile

    alice = await register("alice@example.com")
    bob = await register("bob@example.com")
    ac = get_aircraft_profile("hboji-community").aircraft.model_dump(mode="json")
    ac["registration"] = "HB-PRV"
    pid = (await client.post("/profiles/aircraft", json={"aircraft": ac},
                             headers=alice)).json()["id"]
    flight = _flight(aircraft_profile_id=pid)

    ok = await client.post("/briefing", json=flight, headers=alice)
    assert ok.status_code == 200, ok.text
    assert "HB-PRV" in ok.json()["aircraft_label"]
    assert ok.json()["demo_data"] is True  # private profiles start unverified

    assert (await client.post("/briefing", json=flight, headers=bob)).status_code == 403
    assert (await client.post("/briefing", json=flight)).status_code == 403
    # a garbage token degrades to anonymous, not a 500
    bad = await client.post("/briefing", json=flight, headers={"Authorization": "Bearer junk"})
    assert bad.status_code == 403
    # the same profile is also refused on the HTML endpoint
    assert (await client.post("/briefing.html", json=flight, headers=bob)).status_code == 403


async def test_override_on_private_profile_still_requires_ownership(client, register, mock_net):
    from app.config_loader import get_aircraft_profile

    alice = await register("alice@example.com")
    bob = await register("bob@example.com")
    ac = get_aircraft_profile("hboji-community").aircraft.model_dump(mode="json")
    pid = (await client.post("/profiles/aircraft", json={"aircraft": ac},
                             headers=alice)).json()["id"]
    r = await client.post(
        "/briefing", json=_flight(aircraft_profile_id=pid, aircraft_override=ac), headers=bob
    )
    assert r.status_code == 403


# ── route import ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["ForeFlight.fpl", "ForeFlight-etd.fpl", "ForeFlightNew.fpl"])
async def test_route_import_real_fpl_files(client, name):
    data = (FPLS / name).read_bytes()
    r = await client.post("/route/import", files={"file": (name, data)})
    assert r.status_code == 200, r.text
    body = r.json()
    wps = body["waypoints"]
    assert len(wps) >= 2
    assert body["total_distance_nm"] > 0
    patch = body["route_patch"]
    assert patch["departure"] == wps[0]["name"] if "name" in wps[0] else patch["departure"]
    assert len(patch["legs"]) == len(wps) - 1
    assert all(leg["distance_nm"] > 0 and 0 <= leg["true_course_deg"] <= 360
               for leg in patch["legs"])
    assert isinstance(body["mag_var_available"], bool)
    assert ("mag_var_deg" in patch) == body["mag_var_available"]


async def test_route_import_patch_is_usable_in_a_briefing(client, mock_net):
    data = (FPLS / "ForeFlightNew.fpl").read_bytes()
    patch = (await client.post("/route/import", files={"file": ("a.fpl", data)})).json()["route_patch"]
    flight = _flight()
    flight["route"].update(patch)
    r = await client.post("/briefing", json=flight)
    assert r.status_code == 200, r.text


GPX = b"""<?xml version="1.0"?>
<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><rte><name>Test</name>
<rtept lat="46.5453" lon="6.6166"><name>LSGL</name></rtept>
<rtept lat="46.2196" lon="7.3267"><name>LSGS</name></rtept></rte></gpx>"""


async def test_route_import_gpx(client):
    r = await client.post("/route/import", files={"file": ("r.gpx", GPX)})
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Test"
    assert len(body["waypoints"]) == 2
    assert 30 < body["total_distance_nm"] < 40


async def test_route_import_unsupported_file_is_415(client):
    r = await client.post("/route/import", files={"file": ("notes.txt", b"hello world")})
    assert r.status_code == 415
    assert "Unrecognised route file" in r.json()["detail"]


async def test_route_import_empty_file_is_400(client):
    r = await client.post("/route/import", files={"file": ("x.fpl", b"")})
    assert r.status_code == 400


async def test_route_import_too_short_is_422(client):
    one_pt = b'<gpx><rte><rtept lat="46.5" lon="6.6"/></rte></gpx>'
    r = await client.post("/route/import", files={"file": ("r.gpx", one_pt)})
    assert r.status_code == 422
    assert "Could not parse" in r.json()["detail"]


async def test_route_import_malformed_xml_is_422(client):
    broken = b"<flight-plan><waypoint-table><waypoint>"
    r = await client.post("/route/import", files={"file": ("r.fpl", broken)})
    assert r.status_code == 422


async def test_route_import_without_file_is_422(client):
    assert (await client.post("/route/import")).status_code == 422
