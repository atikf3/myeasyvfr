"""In-process TTL cache for live data sources (METAR, TAF, DABS).

Why: every briefing request re-fetched weather and the DABS PDF. METAR/TAF
change on a minutes scale and DABS is published a few times a day, so a short
cache cuts latency and upstream load without hiding staleness: every cached
value carries its fetch time, and the briefing's provenance string states the
age (spec section 9: sources and timestamps on every section).

Rules:
  * Failed / "unavailable" results are NEVER cached (they are retried on the
    next request), so an outage cannot be pinned for the length of a TTL.
  * Concurrent requests for the same key share one in-flight fetch.
  * ``refresh=True`` bypasses the cache read for that request, fetches live
    and updates the cache on success.
  * The cache is per process (not shared between workers) and non-persistent.

The wrappers keep the plain provider protocols, so ``assemble_briefing`` stays
provider-agnostic. Freshness travels on the returned objects: ``FreshList``
(a ``list`` subclass) for METAR/TAF and the ``fetched_at`` / ``from_cache``
fields on ``DabsResult``.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from ..models.weather import MetarDecoded, TafDecoded
from .dabs import DabsProvider, DabsResult
from .weather_avwx import WeatherProvider


def _env_seconds(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


# Named TTLs (seconds). Overridable via environment for ops/testing.
DABS_TTL_S = _env_seconds("VFR_CACHE_DABS_TTL_S", 15 * 60)
METAR_TTL_S = _env_seconds("VFR_CACHE_METAR_TTL_S", 5 * 60)
TAF_TTL_S = _env_seconds("VFR_CACHE_TAF_TTL_S", 5 * 60)


def utcnow() -> datetime:
    return datetime.now(UTC)


class FreshList(list):
    """A list carrying when it was fetched and whether it came from the cache."""

    fetched_at: datetime | None = None
    from_cache: bool = False

    def __init__(self, items=(), *, fetched_at: datetime | None = None,
                 from_cache: bool = False) -> None:
        super().__init__(items)
        self.fetched_at = fetched_at
        self.from_cache = from_cache


@dataclass
class Fetched[T]:
    value: T
    fetched_at: datetime
    from_cache: bool


MAX_CACHE_ENTRIES = 256

_ICAO_RE = re.compile(r"^[A-Z]{4}$")


def normalise_icaos(icaos: list[str]) -> list[str]:
    """Upper-cased, de-duplicated, sorted 4-letter ICAO codes; anything else is
    dropped so arbitrary strings neither reach the upstream API nor become
    cache keys."""
    out = {i.strip().upper() for i in icaos if isinstance(i, str)}
    return sorted(i for i in out if _ICAO_RE.match(i))


class TTLCache:
    """Async TTL cache with single-flight fetches (bounded to ``max_entries``)."""

    def __init__(self, clock: Callable[[], datetime] = utcnow,
                 max_entries: int = MAX_CACHE_ENTRIES) -> None:
        self._clock = clock
        self.max_entries = max_entries
        self._entries: dict[str, tuple[object, datetime, float]] = {}
        self._inflight: dict[str, asyncio.Task] = {}

    def clear(self) -> None:
        self._entries.clear()
        self._inflight.clear()

    def _store(self, key: str, value: object, fetched_at: datetime, ttl_s: float) -> None:
        self._entries.pop(key, None)
        if len(self._entries) >= self.max_entries:
            now = self._clock()
            for k in [k for k, (_v, at, ttl) in self._entries.items()
                      if (now - at).total_seconds() >= ttl]:
                del self._entries[k]
        while len(self._entries) >= self.max_entries:
            del self._entries[next(iter(self._entries))]  # oldest insertion
        self._entries[key] = (value, fetched_at, ttl_s)

    async def get_or_fetch[T](
        self,
        key: str,
        ttl_s: float,
        fetch: Callable[[], Awaitable[T]],
        *,
        cacheable: Callable[[T], bool] = lambda _v: True,
        refresh: bool = False,
    ) -> Fetched[T]:
        now = self._clock()
        if not refresh:
            entry = self._entries.get(key)
            if entry is not None:
                value, fetched_at, ttl = entry
                if (now - fetched_at).total_seconds() < ttl:
                    return Fetched(value, fetched_at, True)  # type: ignore[arg-type]
                del self._entries[key]
            task = self._inflight.get(key)
            if task is not None:
                return await asyncio.shield(task)

        async def _run() -> Fetched[T]:
            value = await fetch()
            fetched_at = self._clock()
            if cacheable(value):
                self._store(key, value, fetched_at, ttl_s)
            return Fetched(value, fetched_at, False)

        task = asyncio.ensure_future(_run())
        self._inflight[key] = task

        def _done(t: asyncio.Task, key=key) -> None:
            if self._inflight.get(key) is t:
                del self._inflight[key]
            if not t.cancelled():
                t.exception()  # mark retrieved; awaiters still see it

        task.add_done_callback(_done)
        return await asyncio.shield(task)


# Process-wide cache shared by the default providers.
shared_cache = TTLCache()


def _icao_key(icaos: list[str]) -> str:
    return ",".join(normalise_icaos(icaos))


class CachedWeatherProvider:
    """Caches METAR and TAF lists per sorted ICAO set. Empty list = failure or
    no data, and is not cached."""

    def __init__(self, inner: WeatherProvider, *, cache: TTLCache = shared_cache,
                 refresh: bool = False, metar_ttl_s: float | None = None,
                 taf_ttl_s: float | None = None) -> None:
        self.inner = inner
        self.cache = cache
        self.refresh = refresh
        self.metar_ttl_s = METAR_TTL_S if metar_ttl_s is None else metar_ttl_s
        self.taf_ttl_s = TAF_TTL_S if taf_ttl_s is None else taf_ttl_s

    async def metars(self, icaos: list[str]) -> list[MetarDecoded]:
        icaos = normalise_icaos(icaos)
        if not icaos:
            return FreshList()
        r = await self.cache.get_or_fetch(
            f"metar:{_icao_key(icaos)}", self.metar_ttl_s,
            lambda: self.inner.metars(icaos),
            cacheable=bool, refresh=self.refresh,
        )
        return FreshList(r.value, fetched_at=r.fetched_at, from_cache=r.from_cache)

    async def tafs(self, icaos: list[str]) -> list[TafDecoded]:
        icaos = normalise_icaos(icaos)
        if not icaos:
            return FreshList()
        r = await self.cache.get_or_fetch(
            f"taf:{_icao_key(icaos)}", self.taf_ttl_s,
            lambda: self.inner.tafs(icaos),
            cacheable=bool, refresh=self.refresh,
        )
        return FreshList(r.value, fetched_at=r.fetched_at, from_cache=r.from_cache)


class CachedDabsProvider:
    """Caches the DABS result (single key per bulletin: today / tomorrow)."""

    def __init__(self, inner: DabsProvider, *, cache: TTLCache = shared_cache,
                 refresh: bool = False, ttl_s: float | None = None) -> None:
        self.inner = inner
        self.cache = cache
        self.refresh = refresh
        self.ttl_s = DABS_TTL_S if ttl_s is None else ttl_s

    async def fetch(self) -> DabsResult:
        r: Fetched[DabsResult] = await self.cache.get_or_fetch(
            f"dabs:{getattr(self.inner, 'cache_key', None) or getattr(self.inner, 'which', 'default')}",
            self.ttl_s,
            self.inner.fetch,
            cacheable=lambda d: d.available, refresh=self.refresh,
        )
        out = dataclasses.replace(r.value, fetched_at=r.fetched_at, from_cache=r.from_cache)
        return cast(DabsResult, out)
