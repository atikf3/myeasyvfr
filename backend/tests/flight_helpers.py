"""Shared test helper: a demo flight that is always in daylight.

``demo_flight()`` departs two hours from now, so since the Timetable checks
daylight (day VFR only) any test that asserts a non-NOGO verdict would flip
with the clock. Pin the ETD to 10:00 UTC today: mid-morning to early afternoon
local time in every season, so the 30 min flight is never near twilight.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.demo import demo_flight
from app.models.flight import FlightRequest


def daytime_etd() -> datetime:
    """10:00 UTC today: the ETD of :func:`daytime_demo_flight`. Weather
    fixtures that must cover the flight window are built around it (see
    ``taf_fixtures.covering_taf``), not around the wall clock."""
    return datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)


def daytime_demo_flight() -> FlightRequest:
    return demo_flight().model_copy(update={"etd_local": daytime_etd()})
