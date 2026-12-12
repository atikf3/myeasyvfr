"""Concurrent source fetching, provider-failure isolation, manual NOTAM confirmation."""

import asyncio
import time
from datetime import UTC, datetime, timedelta

import pytest
from flight_helpers import daytime_demo_flight as demo_flight
from flight_helpers import daytime_etd

from app.assemble.briefing import assemble_briefing
from app.config_loader import get_aircraft_profile, get_minima_profile
from app.ingest.dabs import DabsResult
from app.ingest.skybriefing import NotamResult
from app.models.briefing import Flag
from app.models.weather import MetarDecoded
from app.render.pdf import render_html
from tests.taf_fixtures import covering_taf


def _good():
    return MetarDecoded(icao="LSGS", raw="x", visibility_km=20, wind_dir_deg=270,
                        wind_speed_kt=5, clouds=[], qnh_hpa=1018)


ROUTE = ("LSGL", "LSGS", "LSGG")  # demo dep / dest / altn


def _route_metars():
    """Fresh, good METARs for every route aerodrome: a route aerodrome without
    one (or a dep/dest without a TAF) is INCOMPLETE, so the weather section can
    only read OK with complete data."""
    now = datetime.now(UTC)
    return [_good().model_copy(update={"icao": i, "observed": now}) for i in ROUTE]


def _route_tafs():
    return [covering_taf(i, daytime_etd()) for i in ROUTE]


class FakeWeather:
    async def metars(self, icaos):
        return _route_metars()

    async def tafs(self, icaos):
        return _route_tafs()


class OkDabs:
    async def fetch(self):
        return DabsResult(areas=[], available=True, source="test fixture")


class OkNotam:
    async def notams(self, icaos):
        return NotamResult(notams=[], available=True, source="test fixture")


@pytest.fixture
def profiles():
    flight = demo_flight()
    return (flight, get_aircraft_profile(flight.aircraft_profile_id),
            get_minima_profile(flight.minima_profile_id))


# --- parallel fetching -------------------------------------------------------

class SlowWeather(FakeWeather):
    async def metars(self, icaos):
        await asyncio.sleep(0.2)
        return _route_metars()

    async def tafs(self, icaos):
        await asyncio.sleep(0.2)
        return _route_tafs()


class SlowDabs(OkDabs):
    async def fetch(self):
        await asyncio.sleep(0.2)
        return await super().fetch()


class SlowNotam(OkNotam):
    async def notams(self, icaos):
        await asyncio.sleep(0.2)
        return await super().notams(icaos)


async def test_sources_are_fetched_concurrently(profiles):
    flight, ac, minima = profiles
    ac = ac.model_copy(update={"verified": True})
    t0 = time.perf_counter()
    b = await assemble_briefing(flight, ac, minima, weather_provider=SlowWeather(),
                                dabs_provider=SlowDabs(), notam_provider=SlowNotam())
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.6, elapsed  # sequential would take >= 0.8 s
    # HB-OJI has no AFM performance tables: Performance is INCOMPLETE (owner decision),
    # so it is the only thing keeping an otherwise clean briefing from OK.
    assert [s.title for s in b.sections if s.flag == Flag.INCOMPLETE] == ["Performance"]
    assert b.overall == Flag.INCOMPLETE


class BoomDabs:
    async def fetch(self):
        raise RuntimeError("boom")


async def test_raising_provider_only_affects_its_own_section(profiles):
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=FakeWeather(),
                                dabs_provider=BoomDabs(), notam_provider=OkNotam())
    sec = {s.title: s for s in b.sections}
    dabs = sec["DABS (airspace restrictions)"]
    assert dabs.flag == Flag.INCOMPLETE
    assert dabs.available is False
    assert sec["Weather & VFR minima"].available is True
    assert sec["Weather & VFR minima"].flag != Flag.INCOMPLETE
    assert sec["NOTAM"].flag == Flag.INFO
    assert sec["NOTAM"].available is True


# --- manual NOTAM confirmation ----------------------------------------------

def _notam(b):
    return next(s for s in b.sections if s.title == "NOTAM")


async def _brief(profiles, when, etd=None, **kw):
    flight, ac, minima = profiles
    ac = ac.model_copy(update={"verified": True})  # unverified profiles never read OK
    update = {"notam_confirmed_at": when}
    if etd is not None:
        update["etd_local"] = etd
    flight = flight.model_copy(update=update)
    return await assemble_briefing(flight, ac, minima, weather_provider=FakeWeather(),
                                   dabs_provider=OkDabs(), **kw)


async def test_fresh_confirmation_makes_notam_info(profiles):
    when = datetime.now(UTC) - timedelta(minutes=30)
    b = await _brief(profiles, when)
    n = _notam(b)
    assert n.flag == Flag.INFO
    assert n.available is False
    row = n.items[0]
    assert row["value"] == "checked manually by the pilot"
    assert "the tool did not retrieve NOTAMs" in row["note"]
    assert when.strftime("%H:%MZ") in row["note"]
    # HB-OJI has no AFM performance tables: Performance is INCOMPLETE (owner decision),
    # so it is the only thing keeping an otherwise clean briefing from OK.
    assert [s.title for s in b.sections if s.flag == Flag.INCOMPLETE] == ["Performance"]
    assert b.overall == Flag.INCOMPLETE
    # Only Performance (no AFM tables) is listed as not checked; NOTAM is not.
    assert "Not checked: Performance —" in render_html(b)


async def test_expired_confirmation_is_ignored(profiles):
    when = datetime.now(UTC) - timedelta(hours=7)
    b = await _brief(profiles, when)
    n = _notam(b)
    assert n.flag == Flag.INCOMPLETE
    assert "expired (older than 6 h)" in n.items[0]["note"]
    assert when.strftime("%H:%MZ") in n.items[0]["note"]
    assert b.overall == Flag.INCOMPLETE
    assert "Not checked: NOTAM" in render_html(b)


async def test_confirmation_just_inside_window_counts(profiles):
    now = datetime.now(UTC)
    when = now - timedelta(hours=5, minutes=59)
    # ETD = now keeps the check within 6 h before departure as well.
    assert _notam(await _brief(profiles, when, etd=now)).flag == Flag.INFO


async def test_confirmation_must_be_within_6h_before_etd(profiles):
    """A check done now must not cover a flight in 3 days."""
    now = datetime.now(UTC)
    n = _notam(await _brief(profiles, now, etd=now + timedelta(days=3)))
    assert n.flag == Flag.INCOMPLETE
    assert "before the ETD" in n.items[0]["note"]


async def test_confirmation_6h_before_etd_still_counts(profiles):
    now = datetime.now(UTC)
    when = now - timedelta(minutes=10)
    etd = when + timedelta(hours=5, minutes=50)
    assert _notam(await _brief(profiles, when, etd=etd)).flag == Flag.INFO


async def test_future_confirmation_is_ignored(profiles):
    when = datetime.now(UTC) + timedelta(hours=1)
    b = await _brief(profiles, when)
    assert _notam(b).flag == Flag.INCOMPLETE
    assert b.overall == Flag.INCOMPLETE


async def test_confirmation_has_no_effect_when_notams_available(profiles):
    when = datetime.now(UTC) - timedelta(minutes=30)
    n = _notam(await _brief(profiles, when, notam_provider=OkNotam()))
    assert n.available is True
    assert n.items[0]["value"] == "none returned"
