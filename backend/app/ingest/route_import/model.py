"""Shapes for an imported route, and the bridge to the engine's Route/Leg.

An EFB file yields ordered waypoints (lat/lon + identifier). From those we
derive the leg geometry the nav-log engine needs. The result also carries a
ready-to-merge ``route_patch`` so the frontend can drop it straight onto the
existing ``FlightRequest.route`` form.
"""

from __future__ import annotations

import re
from itertools import pairwise

from pydantic import BaseModel

from .geo import haversine_nm, initial_bearing_deg, mag_var_deg

# A bare "46.59905N / 6.61642E"-style identifier carries no name — these are
# anonymous EFB turn points, relabelled TP1, TP2… for a readable nav log.
_COORD_IDENT = re.compile(r"^\s*\d{1,3}(\.\d+)?\s*[NS]\b", re.IGNORECASE)


class ImportedWaypoint(BaseModel):
    name: str  # cleaned label (ICAO/named fix kept; coordinate idents -> TPn)
    raw_ident: str  # original identifier from the file
    lat: float
    lon: float
    is_airport: bool = False


class ImportedLeg(BaseModel):
    from_wp: str
    to_wp: str
    true_course_deg: float
    distance_nm: float
    # Waypoint coordinates, populated by EFB import; None for manually-typed legs.
    from_lat: float | None = None
    from_lon: float | None = None
    to_lat: float | None = None
    to_lon: float | None = None


class ImportedRoute(BaseModel):
    """Parsed EFB route + derived nav geometry."""

    source: str  # human label, e.g. "ForeFlight / Garmin FPL"
    name: str | None = None  # route name from the file, if any
    waypoints: list[ImportedWaypoint]
    legs: list[ImportedLeg]
    departure: str | None = None
    destination: str | None = None
    mag_var_deg: float | None = None  # WEST +, EAST − (None if WMM unavailable)
    cruise_altitude_ft: float | None = None
    total_distance_nm: float = 0.0
    tail_number: str | None = None  # aircraft registration from the file, if any


def _clean_idents(
    waypoints: list[tuple[str, float, float, bool]],
) -> list[ImportedWaypoint]:
    """Turn raw (ident, lat, lon, is_airport) tuples into named waypoints."""
    out: list[ImportedWaypoint] = []
    tp = 0
    for ident, lat, lon, is_airport in waypoints:
        raw = ident.strip()
        if not raw or _COORD_IDENT.match(raw):
            tp += 1
            name = f"TP{tp}"
        else:
            name = raw
        out.append(
            ImportedWaypoint(
                name=name, raw_ident=raw, lat=lat, lon=lon, is_airport=is_airport
            )
        )
    return out


def build_route(
    source: str,
    raw_waypoints: list[tuple[str, float, float, bool]],
    *,
    name: str | None = None,
    cruise_altitude_ft: float | None = None,
    tail_number: str | None = None,
) -> ImportedRoute:
    """Assemble an :class:`ImportedRoute` from ordered raw waypoints.

    ``raw_waypoints`` is an ordered list of ``(identifier, lat, lon, is_airport)``.
    Legs, distances, true courses, total distance and mag-var (at the route
    midpoint) are all derived here.
    """
    wps = _clean_idents(raw_waypoints)

    legs: list[ImportedLeg] = []
    total = 0.0
    for a, b in pairwise(wps):
        dist = haversine_nm(a.lat, a.lon, b.lat, b.lon)
        if dist <= 0:
            continue  # drop duplicate/coincident points
        total += dist
        legs.append(
            ImportedLeg(
                from_wp=a.name,
                to_wp=b.name,
                true_course_deg=round(initial_bearing_deg(a.lat, a.lon, b.lat, b.lon), 1),
                distance_nm=round(dist, 1),
                from_lat=a.lat,
                from_lon=a.lon,
                to_lat=b.lat,
                to_lon=b.lon,
            )
        )

    airports = [w for w in wps if w.is_airport]
    departure: str | None = None
    destination: str | None = None
    if wps:
        departure = airports[0].name if airports else wps[0].name
        destination = airports[-1].name if len(airports) > 1 else wps[-1].name

    mv = None
    if wps:
        mid = wps[len(wps) // 2]
        mv = mag_var_deg(mid.lat, mid.lon, altitude_ft=cruise_altitude_ft or 0.0)

    return ImportedRoute(
        source=source,
        name=name,
        waypoints=wps,
        legs=legs,
        departure=departure,
        destination=destination,
        mag_var_deg=mv,
        cruise_altitude_ft=cruise_altitude_ft,
        total_distance_nm=round(total, 1),
        tail_number=tail_number,
    )
