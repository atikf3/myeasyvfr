"""Realistic decoded TAFs for tests: a raw TAF built around a reference time
and run through the real decoder, so fixtures exercise the same path as live
data (a hand-built ``TafDecoded(raw="TAF")`` has no groups and now reads
"not decoded", INCOMPLETE)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.ingest.weather_avwx import decode_taf
from app.models.weather import TafDecoded

GOOD_BODY = "24008KT 9999 SCT040"


def taf_raw(icao: str, start: datetime, body: str = GOOD_BODY, hours: int = 30) -> str:
    """``TAF ICAO ddhhmmZ ddhh/ddhh body`` valid ``hours`` from ``start``."""
    end = start + timedelta(hours=hours)
    return f"TAF {icao} {start:%d%H%M}Z {start:%d%H}/{end:%d%H} {body}"


def make_taf(icao: str, body: str = GOOD_BODY, *, around: datetime | None = None,
             hours: int = 30, starts_before_h: int = 3) -> TafDecoded:
    """A decoded TAF starting ``starts_before_h`` hours before ``around``
    (default: now, UTC) and valid ``hours``. ``body`` may contain change
    groups; write their DDHH times with :func:`ddhh`."""
    ref = (around or datetime.now(UTC)).astimezone(UTC)
    start = ref.replace(minute=0, second=0, microsecond=0) - timedelta(hours=starts_before_h)
    return decode_taf({"icaoId": icao, "rawTAF": taf_raw(icao, start, body, hours),
                       "issueTime": start.isoformat()})


def covering_taf(icao: str, etd: datetime, body: str = GOOD_BODY) -> TafDecoded:
    """A decoded TAF that covers a flight departing at ``etd`` (and the next
    day) and was issued no later than now, whatever the wall-clock time: it
    starts 3 h before the earlier of now and ``etd`` and runs 30 h. Use it
    with a pinned ETD (``flight_helpers.daytime_etd``) — a TAF built around
    now alone stops covering a 10:00Z flight once the test runs after 13:00Z."""
    return make_taf(icao, body, around=min(datetime.now(UTC), etd.astimezone(UTC)))


def ddhh(dt: datetime) -> str:
    return f"{dt.astimezone(UTC):%d%H}"


def period(start: datetime, end: datetime) -> str:
    """A change-group period ``DDHH/DDHH``."""
    return f"{ddhh(start)}/{ddhh(end)}"
