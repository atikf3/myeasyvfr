"""Section 3: weather (METAR/TAF evaluated against the minima profile)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ...engine import backend as engine
from ...models.account import MinimaProfile
from ...models.briefing import BriefingSection
from ...models.flight import FlightRequest
from ..constants import UNAVAILABLE_SOURCE_FLAG
from ..links import _links
from ..sources import _freshness, _now_z

_CH_TZ = ZoneInfo("Europe/Zurich")


def etd_utc(flight: FlightRequest) -> datetime:
    """The ETD as an aware UTC datetime. A naive ETD is UTC when the flight
    is planned in UTC, else Swiss local time."""
    etd = flight.etd_local
    if etd.tzinfo is None:
        etd = etd.replace(tzinfo=UTC if flight.use_utc else _CH_TZ)
    return etd.astimezone(UTC)


def flight_times(flight: FlightRequest, nav=None) -> tuple[datetime, datetime | None]:
    """(ETD, ETA) in UTC. ETA = ETD + nav-log total time; None when the nav
    log has no finite total (the engine then assumes ETD + 1 h and says so)."""
    etd = etd_utc(flight)
    ete = getattr(nav, "total_ete_min", None) if nav is not None else None
    if ete is None or not getattr(nav, "feasible", False):
        return etd, None
    return etd, etd + timedelta(minutes=ete)


def build_weather_section(
    metars,
    tafs,
    roles: dict[str, str],
    minima_profile: MinimaProfile,
    centre: tuple[float, float],
    now: datetime | None = None,
    *,
    flight: FlightRequest | None = None,
    nav=None,
) -> BriefingSection:
    """``now`` is the briefing reference time used for METAR staleness; it
    defaults to the current UTC time (the engine itself never reads the clock).
    ``flight`` (+ ``nav``) give the flight window ETD -> ETA that the METARs and
    TAFs are judged against; without a flight the window starts at ``now``."""
    wx_available = bool(metars)
    etd, eta = flight_times(flight, nav) if flight is not None else (None, None)
    wx = engine.evaluate(
        metars,
        minima_profile.thresholds,
        tafs=tafs,
        roles=roles,
        available=wx_available,
        source="aviationweather.gov",
        now=now or datetime.now(UTC),
        etd=etd,
        eta=eta,
    )
    return BriefingSection(
        title="Weather & VFR minima",
        flag=wx.overall if wx_available else UNAVAILABLE_SOURCE_FLAG,
        items=[
            {"label": r.label, "value": r.value, "threshold": r.threshold,
             "flag": (r.flag if wx_available else UNAVAILABLE_SOURCE_FLAG).value,
             "note": r.note}
            for r in wx.rows
        ],
        resources=_links("weather", centre),
        source=(
            f"aviationweather.gov · {len(metars)} station(s) · "
            + _freshness(
                getattr(metars, "fetched_at", None),
                getattr(metars, "from_cache", False),
                fallback=f"checked {_now_z()}",
            )
            if wx_available
            else "Weather source unavailable"
        ),
        available=wx_available,
        note=None if wx_available else "Verify METAR/TAF manually before flight.",
    )
