"""Concurrent source fetching and source/freshness labelling."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime

from ..ingest.dabs import DabsResult
from ..ingest.skybriefing import NotamResult


def _fmt_time(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


def _now_z() -> str:
    return datetime.now(UTC).strftime("%H:%MZ")


async def _safe(coro, default):
    """Await a provider call; a raising provider degrades to its own
    "unavailable" default without affecting the other sources."""
    try:
        return await coro
    except Exception:  # noqa: BLE001 - providers must never break the briefing
        return default


async def _fetch_sources(weather_provider, dabs_provider, notam_provider, icaos):
    """Fetch METAR, TAF, DABS and NOTAM concurrently."""
    return await asyncio.gather(
        _safe(weather_provider.metars(icaos), []),
        _safe(weather_provider.tafs(icaos), []),
        _safe(
            dabs_provider.fetch(),
            DabsResult(available=False,
                       source="DABS source unavailable (provider error) — verify manually."),
        ),
        _safe(
            notam_provider.notams(icaos),
            NotamResult(available=False,
                        source="NOTAM source unavailable (provider error) — check manually."),
        ),
    )


def _freshness(fetched_at: datetime | None, from_cache: bool, *, fallback: str) -> str:
    """'fetched 08:15Z (cached, 4 min old)' / 'fetched 08:19Z (live)'."""
    if fetched_at is None:
        return fallback
    stamp = fetched_at.astimezone(UTC).strftime("%H:%MZ")
    if not from_cache:
        return f"fetched {stamp} (live)"
    age_min = max(0, int((datetime.now(UTC) - fetched_at).total_seconds() // 60))
    return f"fetched {stamp} (cached, {age_min} min old)"


def _dabs_source(dabs: DabsResult) -> str | None:
    if not dabs.available or dabs.fetched_at is None or not dabs.source:
        return dabs.source
    base = re.sub(r" · checked \d{2}:\d{2}Z$", "", dabs.source)
    return f"{base} · {_freshness(dabs.fetched_at, dabs.from_cache, fallback='')}"
