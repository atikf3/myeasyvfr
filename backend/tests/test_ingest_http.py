"""HTTP fetch paths of the DABS and weather providers, fully mocked with respx."""

from pathlib import Path

import httpx
import pytest
import respx

from app.ingest.dabs import DABS_TODAY_URL, DABS_TOMORROW_URL, SkyBriefingDabsProvider
from app.ingest.weather_avwx import AVWX_BASE, AviationWeatherProvider

PDF = (Path(__file__).parent / "fixtures" / "dabs_sample.pdf").read_bytes()


# ── DABS ─────────────────────────────────────────────────────────────────────

@respx.mock
async def test_dabs_success_parses_fixture():
    route = respx.get(DABS_TODAY_URL).respond(200, content=PDF,
                                              headers={"content-type": "application/pdf"})
    res = await SkyBriefingDabsProvider().fetch()
    assert route.called
    assert res.available is True
    assert len(res.areas) == 17
    assert "DABS (today" in res.source
    assert "17 area(s)" in res.source
    assert route.calls.last.request.headers["user-agent"].startswith("myEasyVFR")


@respx.mock
async def test_dabs_tomorrow_uses_tomorrow_url():
    today = respx.get(DABS_TODAY_URL).respond(500)
    tomorrow = respx.get(DABS_TOMORROW_URL).respond(
        200, content=PDF, headers={"content-type": "application/pdf"})
    res = await SkyBriefingDabsProvider(which="tomorrow").fetch()
    assert tomorrow.called
    assert not today.called
    assert res.available
    assert "(tomorrow" in res.source


@respx.mock
async def test_dabs_follows_redirect():
    respx.get(DABS_TODAY_URL).respond(302, headers={"location": "https://www.skybriefing.com/o/dabs"})
    respx.get("https://www.skybriefing.com/o/dabs").respond(
        200, content=PDF, headers={"content-type": "application/pdf"})
    res = await SkyBriefingDabsProvider().fetch()
    assert res.available
    assert len(res.areas) == 17


@respx.mock
async def test_dabs_pdf_magic_accepted_without_pdf_content_type():
    respx.get(DABS_TODAY_URL).respond(200, content=PDF,
                                      headers={"content-type": "application/octet-stream"})
    assert (await SkyBriefingDabsProvider().fetch()).available is True


@respx.mock
@pytest.mark.parametrize("status", [404, 500, 503])
async def test_dabs_http_error_is_unavailable(status):
    respx.get(DABS_TODAY_URL).respond(status)
    res = await SkyBriefingDabsProvider().fetch()
    assert res.available is False
    assert res.areas == []
    assert "unavailable" in res.source
    assert "HTTPStatusError" in res.source
    assert "verify manually" in res.source


@respx.mock
async def test_dabs_timeout_is_unavailable():
    respx.get(DABS_TODAY_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    res = await SkyBriefingDabsProvider().fetch()
    assert res.available is False
    assert res.areas == []
    assert "ConnectTimeout" in res.source


@respx.mock
async def test_dabs_connection_error_is_unavailable():
    respx.get(DABS_TODAY_URL).mock(side_effect=httpx.ConnectError("down"))
    res = await SkyBriefingDabsProvider().fetch()
    assert res.available is False
    assert "ConnectError" in res.source


@respx.mock
async def test_dabs_non_pdf_body_is_unavailable():
    respx.get(DABS_TODAY_URL).respond(200, content=b"<html>login</html>",
                                      headers={"content-type": "text/html"})
    res = await SkyBriefingDabsProvider().fetch()
    assert res.available is False
    assert "ValueError" in res.source


@respx.mock
async def test_dabs_corrupt_pdf_is_unavailable():
    respx.get(DABS_TODAY_URL).respond(200, content=b"%PDF-1.4 garbage",
                                      headers={"content-type": "application/pdf"})
    res = await SkyBriefingDabsProvider().fetch()
    assert res.available is False
    assert res.areas == []


# ── Weather ──────────────────────────────────────────────────────────────────

METAR_JSON = [{
    "icaoId": "LSGG", "rawOb": "METAR LSGG 270920Z 24008KT 9999 FEW040 08/03 Q1018",
    "obsTime": 1795857600, "wdir": 240, "wspd": 8, "visib": "6+",
    "clouds": [{"cover": "FEW", "base": 4000}], "altim": 1018, "temp": 8, "dewp": 3,
    "fltCat": "VFR", "elev": 430,
}]
TAF_JSON = [{
    "icaoId": "LSGG", "rawTAF": "TAF LSGG 270800Z 2709/2809 24008KT CAVOK",
    "issueTime": "2026-11-27T08:00:00Z", "validTimeFrom": 1795849200, "validTimeTo": 1795935600,
}]


@respx.mock
async def test_metars_success_decodes_and_sends_query():
    route = respx.get(f"{AVWX_BASE}/metar").respond(200, json=METAR_JSON)
    out = await AviationWeatherProvider().metars(["LSGG", "LSZB"])
    assert len(out) == 1
    m = out[0]
    assert m.icao == "LSGG"
    assert m.wind_dir_deg == 240
    assert m.wind_speed_kt == 8
    assert m.visibility_km == 10.0
    assert m.flight_category == "VFR"
    req = route.calls.last.request
    assert req.url.params["ids"] == "LSGG,LSZB"
    assert req.url.params["format"] == "json"
    assert req.headers["user-agent"].startswith("myEasyVFR")


@respx.mock
async def test_tafs_success_decodes():
    route = respx.get(f"{AVWX_BASE}/taf").respond(200, json=TAF_JSON)
    out = await AviationWeatherProvider().tafs(["LSGG"])
    assert route.called
    assert len(out) == 1
    assert out[0].icao == "LSGG"
    assert out[0].raw.startswith("TAF LSGG")
    assert out[0].valid_from is not None
    assert out[0].valid_to > out[0].valid_from


@respx.mock
async def test_custom_base_url_used():
    respx.get("https://wx.example.test/metar").respond(200, json=METAR_JSON)
    out = await AviationWeatherProvider(base_url="https://wx.example.test").metars(["LSGG"])
    assert len(out) == 1


@respx.mock
@pytest.mark.parametrize("status", [400, 429, 500, 503])
async def test_http_error_returns_empty(status):
    respx.get(f"{AVWX_BASE}/metar").respond(status)
    respx.get(f"{AVWX_BASE}/taf").respond(status)
    p = AviationWeatherProvider()
    assert await p.metars(["LSGG"]) == []
    assert await p.tafs(["LSGG"]) == []


@respx.mock
async def test_timeout_and_connect_error_return_empty():
    respx.get(f"{AVWX_BASE}/metar").mock(side_effect=httpx.ReadTimeout("slow"))
    respx.get(f"{AVWX_BASE}/taf").mock(side_effect=httpx.ConnectError("down"))
    p = AviationWeatherProvider()
    assert await p.metars(["LSGG"]) == []
    assert await p.tafs(["LSGG"]) == []


@respx.mock
async def test_invalid_json_returns_empty():
    respx.get(f"{AVWX_BASE}/metar").respond(200, content=b"not json")
    respx.get(f"{AVWX_BASE}/taf").respond(200, content=b"")
    p = AviationWeatherProvider()
    assert await p.metars(["LSGG"]) == []
    assert await p.tafs(["LSGG"]) == []


@respx.mock
async def test_non_list_json_returns_empty():
    respx.get(f"{AVWX_BASE}/metar").respond(200, json={"error": "nope"})
    assert await AviationWeatherProvider().metars(["LSGG"]) == []


@respx.mock
async def test_no_icaos_makes_no_request():
    route = respx.get(f"{AVWX_BASE}/metar").respond(200, json=METAR_JSON)
    assert await AviationWeatherProvider().metars([]) == []
    assert not route.called
