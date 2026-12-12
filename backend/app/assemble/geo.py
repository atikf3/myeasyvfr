"""Route geography helpers: Swiss coverage and fuel-stop candidates."""

from __future__ import annotations

import re as _re


def _in_switzerland(lat, lon) -> bool:
    return 45.8 <= lat <= 47.9 and 5.9 <= lon <= 10.6


def _outside_switzerland(lat, lon) -> bool:
    """True only for a known coordinate pair outside the Swiss bounding box."""
    return lat is not None and lon is not None and not _in_switzerland(lat, lon)


def _foreign_idents(route) -> list[str]:
    """Distinct route idents that lie outside Switzerland.

    DABS (and our NOTAM substitute) cover Switzerland only, so any route point
    outside CH is uncovered and the DABS section must flag it rather than
    silently passing. Two complementary checks, in route order, deduped:

      * Named aerodromes by ICAO prefix: Swiss ICAOs start with "LS"; any
        dep/dest/alternate that does not is foreign (fallback for points with no
        coordinates).
      * Leg-endpoint coordinates: EFB-imported legs carry lat/lon, so any
        endpoint outside the Swiss bounding box is foreign even when it is a
        coordinate-only turn point with no ICAO.
    """
    candidates: list[str] = []

    for ic in route.icaos():
        code = (ic or "").strip().upper()
        if code and not code.startswith("LS"):
            candidates.append(code)

    for leg in route.legs:
        if _outside_switzerland(leg.from_lat, leg.from_lon):
            candidates.append(leg.from_wp)
        if _outside_switzerland(leg.to_lat, leg.to_lon):
            candidates.append(leg.to_wp)

    out: list[str] = []
    for name in candidates:
        if name and name not in out:
            out.append(name)
    return out


_ICAO_RE_STR = r'^[A-Z]{4}$'


def _intermediate_icao_candidates(route) -> list[str]:
    """Return ICAO-looking idents that are intermediate waypoints on the route
    (not the departure or destination).  An ICAO ident is 4 uppercase letters.
    Intermediate = any leg endpoint that is not the departure or final destination.
    """
    endpoints: list[str] = []
    for leg in route.legs:
        endpoints.append(leg.from_wp)
        endpoints.append(leg.to_wp)
    exclude = {route.departure, route.destination}
    if route.alternate:
        exclude.add(route.alternate)
    seen: set[str] = set()
    result: list[str] = []
    for ident in endpoints:
        if ident in seen or ident in exclude:
            continue
        seen.add(ident)
        if _re.match(_ICAO_RE_STR, ident.strip().upper()):
            result.append(ident.strip().upper())
    return result


def _fuel_stop_hint(route) -> str | None:
    """When range is exceeded, surface intermediate ICAO-looking waypoints as
    possible fuel-stop candidates.  Honest: labelled 'possible' and 'verify'.
    Returns None if no candidates are detectable."""
    candidates = _intermediate_icao_candidates(route)
    if not candidates:
        return "Route exceeds aircraft range — plan a fuel stop."
    names = ", ".join(candidates)
    return (
        f"Route exceeds aircraft range — plan a fuel stop. "
        f"Possible en-route stop(s) (verify availability/fuel): {names}."
    )
