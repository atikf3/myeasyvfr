"""Briefing assembler (spec section 12.6).

Orchestrates the deterministic engine (Layer A) + data ingestion (Layer B/C) +
curated resource links into a Briefing, with sections ordered per the club
pre-flight protocol (spec section 1):

    timetable -> nav -> weather -> DABS -> NOTAM -> route briefing
    -> weight & balance -> performance -> documents
    -> flight announcement -> fuel

The engine never depends on a data source being available: weather/DABS/NOTAM
providers are injected and may return "unavailable", in which case that section
renders a clear "verify manually" state (spec section 9, guardrails).

Each section is built by its own module under `sections/`; helpers live in
`links`, `sources`, `geo` and `constants`. The private names below are
re-exported so existing imports from this module keep working.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime

from ..engine import backend as engine
from ..ingest.dabs import CH_AERODROMES, DabsProvider, StubDabsProvider
from ..ingest.skybriefing import NotamProvider, StubSkyBriefingProvider
from ..ingest.weather_avwx import AviationWeatherProvider, WeatherProvider
from ..models.account import AircraftProfile, MinimaProfile
from ..models.briefing import Briefing, BriefingSection, Flag, worst
from ..models.flight import FlightRequest
from .constants import (  # noqa: F401  (re-exported)
    DISCLAIMER,
    NOTAM_CONFIRMATION_FUTURE_TOLERANCE,
    NOTAM_CONFIRMATION_MAX_AGE,
    UNAVAILABLE_SOURCE_FLAG,
)
from .geo import (  # noqa: F401  (re-exported)
    _foreign_idents,
    _fuel_stop_hint,
    _in_switzerland,
    _intermediate_icao_candidates,
)
from .links import _CH_CENTRE, _is_placeholder_url, _links  # noqa: F401  (re-exported)
from .sections.admin import build_announcement_section, build_documents_section
from .sections.dabs import build_dabs_section
from .sections.fuel import build_fuel_section
from .sections.notam import _notam_section
from .sections.performance import _performance_section
from .sections.route import _radio_section, _route_briefing_section

# _navlog_table and _route_string are re-exported.
from .sections.timetable import (  # noqa: F401
    _navlog_table,
    _route_string,
    build_navlog_section,
    build_timetable_section,
)
from .sections.weather import build_weather_section
from .sections.weight_balance import build_weight_balance_section
from .sources import (  # noqa: F401  (re-exported)
    _dabs_source,
    _fetch_sources,
    _fmt_time,
    _freshness,
    _now_z,
    _safe,
)


def _apply_minima_override(flight: FlightRequest, minima_profile: MinimaProfile) -> MinimaProfile:
    """Merge per-key minima overrides from the flight request into the profile
    (same pattern as aircraft_override). Absent keys fall through to the
    profile default."""
    effective_thresholds: dict = dict(minima_profile.thresholds)
    if flight.minima_override:
        effective_thresholds.update(flight.minima_override)
        # Merge nested "bands" dict if the override contains flat band keys.
        bands: dict = dict(effective_thresholds.get("bands") or {})
        band_keys = {
            "visibility_caution_km", "ceiling_caution_ft_agl",
            "wind_caution_kt", "crosswind_caution_kt",
            "gust_spread_caution_kt",
        }
        for k in band_keys:
            if k in flight.minima_override:
                bands[k] = flight.minima_override[k]
        if bands:
            effective_thresholds["bands"] = bands
    # Rebuild a temporary profile so the minima engine sees merged thresholds.
    if flight.minima_override:
        minima_profile = minima_profile.model_copy(
            update={"thresholds": effective_thresholds}
        )
    return minima_profile


UNVERIFIED_ROW = "Aircraft profile not verified against AFM — demo data"


def _mark_unverified(sections: list[BriefingSection]) -> None:
    """Spec 9: an unverified profile can never read GO. Adds an explicit
    INCOMPLETE reason row to the W&B section; ``assemble_briefing`` floors the
    overall verdict at INCOMPLETE (CAUTION/NOGO still win)."""
    for i, sec in enumerate(sections):
        if sec.title != "Weight & Balance":
            continue
        row = {"label": "Profile verification", "value": UNVERIFIED_ROW,
               "flag": Flag.INCOMPLETE.value}
        sections[i] = sec.model_copy(update={"items": [*sec.items, row]})


def _takeoff_weight_lb(ac, flight: FlightRequest) -> float | None:
    """Actual take-off weight for the performance table lookup (None if undetermined)."""
    total = engine.compute_weight_balance(ac, flight.load_lb, flight.fuel_usg).total_weight_lb
    return total if isinstance(total, (int, float)) and math.isfinite(total) else None


async def assemble_briefing(
    flight: FlightRequest,
    aircraft_profile: AircraftProfile,
    minima_profile: MinimaProfile,
    *,
    weather_provider: WeatherProvider | None = None,
    dabs_provider: DabsProvider | None = None,
    notam_provider: NotamProvider | None = None,
) -> Briefing:
    weather_provider = weather_provider or AviationWeatherProvider()
    dabs_provider = dabs_provider or StubDabsProvider()
    notam_provider = notam_provider or StubSkyBriefingProvider()

    ac = aircraft_profile.aircraft
    route = flight.route
    sections: list[BriefingSection] = []

    # Map centre for templated chart/webcam links: the departure aerodrome if
    # we have its coordinates, else central Switzerland.
    centre = CH_AERODROMES.get(route.departure, _CH_CENTRE)
    minima_profile = _apply_minima_override(flight, minima_profile)

    # Nav log is computed first: it feeds the timetable and the fuel plan.
    nav = engine.compute_navlog(
        route.legs,
        tas_kt=route.cruise_tas_kt,
        wind_dir_deg=route.wind_dir_deg,
        wind_speed_kt=route.wind_speed_kt,
        mag_var_deg=route.mag_var_deg,
        burn_gph=ac.fuel_burn_gph,
    )

    icaos = route.icaos()
    roles = {
        route.departure: "dep",
        route.destination: "dest",
    }
    if route.alternate:
        roles.setdefault(route.alternate, "altn")
    metars, tafs, dabs, notam = await _fetch_sources(
        weather_provider, dabs_provider, notam_provider, icaos
    )

    sections.extend([
        build_timetable_section(flight, nav, minima_profile.thresholds),
        build_navlog_section(nav),
        build_weather_section(metars, tafs, roles, minima_profile, centre,
                              flight=flight, nav=nav),
        build_dabs_section(route, dabs),
        _notam_section(flight, notam, nav.total_ete_min),
        _route_briefing_section(route, centre),
        _radio_section(flight),
        build_weight_balance_section(ac, aircraft_profile, flight),
        _performance_section(ac, aircraft_profile, route, metars, roles,
                             takeoff_weight_lb=_takeoff_weight_lb(ac, flight)),
        build_documents_section(centre),
        build_announcement_section(),
        build_fuel_section(flight, ac, route, nav, minima_profile),
    ])

    demo = not aircraft_profile.verified
    if demo:
        _mark_unverified(sections)
    overall = worst([s.flag for s in sections])
    if demo and overall in (Flag.OK, Flag.INFO):
        overall = Flag.INCOMPLETE  # spec 9: never usable-for-flight while unverified
    return Briefing(
        flight=flight.model_dump(mode="json"),
        aircraft_label=f"{ac.registration} · {ac.type}",
        sections=sections,
        overall=overall,
        generated_at=datetime.now(UTC),
        disclaimer=DISCLAIMER,
        demo_data=demo,
    )
