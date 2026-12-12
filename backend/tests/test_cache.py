"""TTL cache wrappers (METAR/TAF/DABS) and the `refresh` query parameter."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app import main as main_mod
from app.assemble.briefing import _dabs_source
from app.db.session import get_session
from app.ingest.cache import CachedDabsProvider, CachedWeatherProvider, TTLCache
from app.ingest.dabs import DabsResult
from app.models.weather import MetarDecoded


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 27, 8, 0, tzinfo=UTC)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


def _metar(icao="LSGL"):
    return MetarDecoded(icao=icao, raw="x", visibility_km=20, wind_dir_deg=270,
                        wind_speed_kt=5, clouds=[], qnh_hpa=1018)


class CountingWeather:
    def __init__(self, metars=None):
        self.m_calls = 0
        self._metars = [_metar()] if metars is None else metars

    async def metars(self, icaos):
        self.m_calls += 1
        await asyncio.sleep(0)
        return list(self._metars)

    async def tafs(self, icaos):
        return []


class CountingDabs:
    which = "today"

    def __init__(self, available=True):
        self.calls = 0
        self.available = available

    async def fetch(self):
        self.calls += 1
        return DabsResult(areas=[], available=self.available,
                          source="skybriefing.com DABS (today) · 0 area(s) · checked 08:00Z")


async def test_weather_cached_within_ttl_and_expires():
    clock, inner = Clock(), CountingWeather()
    p = CachedWeatherProvider(inner, cache=TTLCache(clock), metar_ttl_s=300)
    first = await p.metars(["LSGL", "LSGG"])
    assert first.from_cache is False
    assert first.fetched_at == clock.now
    clock.advance(minutes=4)
    second = await p.metars(["LSGG", "LSGL"])  # same set, different order
    assert second.from_cache is True
    assert inner.m_calls == 1
    assert second.fetched_at == first.fetched_at
    clock.advance(minutes=2)
    third = await p.metars(["LSGL", "LSGG"])
    assert third.from_cache is False
    assert inner.m_calls == 2


async def test_different_icao_sets_have_separate_keys():
    inner = CountingWeather()
    p = CachedWeatherProvider(inner, cache=TTLCache(Clock()))
    await p.metars(["LSGL"])
    await p.metars(["LSGL", "LSGG"])
    assert inner.m_calls == 2


async def test_unavailable_results_are_not_cached():
    inner = CountingWeather(metars=[])
    p = CachedWeatherProvider(inner, cache=TTLCache(Clock()))
    await p.metars(["LSGL"])
    await p.metars(["LSGL"])
    assert inner.m_calls == 2
    dabs = CountingDabs(available=False)
    d = CachedDabsProvider(dabs, cache=TTLCache(Clock()))
    await d.fetch()
    await d.fetch()
    assert dabs.calls == 2


async def test_dabs_ttl_is_fifteen_minutes():
    clock, inner = Clock(), CountingDabs()
    d = CachedDabsProvider(inner, cache=TTLCache(clock))
    await d.fetch()
    clock.advance(minutes=14)
    assert (await d.fetch()).from_cache is True
    clock.advance(minutes=2)
    assert (await d.fetch()).from_cache is False
    assert inner.calls == 2


async def test_refresh_bypasses_cache_and_updates_it():
    clock, inner = Clock(), CountingWeather()
    cache = TTLCache(clock)
    await CachedWeatherProvider(inner, cache=cache).metars(["LSGL"])
    clock.advance(minutes=1)
    r = await CachedWeatherProvider(inner, cache=cache, refresh=True).metars(["LSGL"])
    assert r.from_cache is False
    assert inner.m_calls == 2
    later = await CachedWeatherProvider(inner, cache=cache).metars(["LSGL"])
    assert later.from_cache is True
    assert later.fetched_at == r.fetched_at


async def test_concurrent_requests_share_one_fetch():
    class Slow(CountingDabs):
        async def fetch(self):
            await asyncio.sleep(0.1)
            return await super().fetch()

    inner = Slow()
    d = CachedDabsProvider(inner, cache=TTLCache(Clock()))
    results = await asyncio.gather(*(d.fetch() for _ in range(5)))
    assert inner.calls == 1
    assert all(r.available for r in results)


async def test_failed_fetch_propagates_and_is_not_cached():
    cache = TTLCache(Clock())
    calls = 0

    async def boom():
        nonlocal calls
        calls += 1
        raise RuntimeError("x")

    for _ in range(2):
        with pytest.raises(RuntimeError):
            await cache.get_or_fetch("k", 60, boom)
    assert calls == 2


def test_dabs_source_states_age():
    now = datetime.now(UTC)
    src = "skybriefing.com DABS (today) · 0 area(s) · checked 08:00Z"
    live = DabsResult(available=True, source=src, fetched_at=now, from_cache=False)
    assert _dabs_source(live).endswith(f"fetched {now:%H:%MZ} (live)")
    assert "checked" not in _dabs_source(live)
    old = DabsResult(available=True, source=src,
                     fetched_at=now - timedelta(minutes=4), from_cache=True)
    assert "(cached, 4 min old)" in _dabs_source(old)


# --- endpoint: refresh query param ------------------------------------------

@pytest.fixture
async def api_client(tmp_path, monkeypatch):
    from sqlalchemy.ext.asyncio import (
        AsyncSession,
        async_sessionmaker,
        create_async_engine,
    )
    from sqlmodel import SQLModel

    from app.db import models  # noqa: F401
    from app.ingest import cache as cache_mod

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'c.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _override():
        async with factory() as s:
            yield s

    cache_mod.shared_cache.clear()
    inner_w, inner_d = CountingWeather(), CountingDabs()
    monkeypatch.setattr(main_mod, "_weather_inner", inner_w)
    monkeypatch.setattr(main_mod, "SkyBriefingDabsProvider", lambda which="today", **_kw: inner_d)
    main_mod.app.dependency_overrides[get_session] = _override
    transport = httpx.ASGITransport(app=main_mod.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        c.inner_w, c.inner_d = inner_w, inner_d
        yield c
    main_mod.app.dependency_overrides.clear()
    cache_mod.shared_cache.clear()
    await engine.dispose()


def _section(resp, prefix):
    return next(s for s in resp.json()["sections"] if s["title"].startswith(prefix))


async def test_refresh_query_param_bypasses_cache(api_client):
    c = api_client
    r1 = await c.get("/briefing/demo")
    assert r1.status_code == 200
    assert "(live)" in _section(r1, "Weather")["source"]
    r2 = await c.get("/briefing/demo")
    assert "(cached," in _section(r2, "Weather")["source"]
    assert c.inner_w.m_calls == 1
    assert c.inner_d.calls == 1
    r3 = await c.get("/briefing/demo?refresh=true")
    assert r3.status_code == 200
    assert c.inner_w.m_calls == 2
    assert c.inner_d.calls == 2
    assert "(live)" in _section(r3, "DABS")["source"]
