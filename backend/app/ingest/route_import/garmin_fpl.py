"""Garmin FlightPlan v1 parser (``.fpl``) — ForeFlight / Garmin Pilot export.

Shape:
    <flight-plan>
      <flight-data><altitude-ft>11000</altitude-ft></flight-data>
      <waypoint-table>
        <waypoint><identifier>LSGL</identifier><type>AIRPORT</type>
          <lat>46.545278</lat><lon>6.616667</lon></waypoint> ...
      </waypoint-table>
      <route>
        <route-name>LSGL TO LSZA</route-name>
        <route-point><waypoint-identifier>LSGL</waypoint-identifier>
          <waypoint-type>AIRPORT</waypoint-type></route-point> ...
      </route>
    </flight-plan>

The waypoint-table holds coordinates; the route gives the ORDER. We join them
on the identifier, so route order — not table order — drives the legs.
"""

from __future__ import annotations

from ._xml import child_text, findall, parse_xml
from .model import ImportedRoute, build_route


def _waypoint_table(root) -> dict[str, tuple[float, float, bool]]:
    """identifier -> (lat, lon, is_airport) from the waypoint table."""
    coords: dict[str, tuple[float, float, bool]] = {}
    for wp in findall(root, "waypoint"):
        ident = child_text(wp, "identifier")
        lat = child_text(wp, "lat")
        lon = child_text(wp, "lon")
        if not ident or lat is None or lon is None:
            continue
        wtype = (child_text(wp, "type") or "").upper()
        try:
            coords[ident] = (float(lat), float(lon), wtype == "AIRPORT")
        except ValueError:
            continue
    return coords


def _ordered_waypoints(
    root, coords: dict[str, tuple[float, float, bool]]
) -> list[tuple[str, float, float, bool]]:
    """Route order joined with coordinates. Falls back to table order if there
    is no <route> block."""
    route_points = findall(root, "route-point")
    if not route_points:
        return [(ident, lat, lon, is_airport) for ident, (lat, lon, is_airport) in coords.items()]
    ordered: list[tuple[str, float, float, bool]] = []
    for rp in route_points:
        ident = child_text(rp, "waypoint-identifier")
        if not ident or ident not in coords:
            continue
        lat, lon, is_airport = coords[ident]
        rtype = (child_text(rp, "waypoint-type") or "").upper()
        ordered.append((ident, lat, lon, is_airport or rtype == "AIRPORT"))
    return ordered


def _cruise_altitude_ft(root) -> float | None:
    alt_text = child_text_first(root, "altitude-ft")
    if not alt_text:
        return None
    try:
        return float(alt_text)
    except ValueError:
        return None


def parse_garmin_fpl(text: str) -> ImportedRoute:
    root = parse_xml(text)

    ordered = _ordered_waypoints(root, _waypoint_table(root))

    if len(ordered) < 2:
        raise ValueError("Garmin FPL has fewer than two usable waypoints.")

    cruise_alt = _cruise_altitude_ft(root)

    route_name = child_text_first(root, "route-name")
    tail_number = child_text_first(root, "aircraft-tailnumber")

    return build_route(
        "ForeFlight / Garmin FPL",
        ordered,
        name=route_name,
        cruise_altitude_ft=cruise_alt,
        tail_number=tail_number,
    )


def child_text_first(root, name: str) -> str | None:
    """First non-empty text for any element with this local name (anywhere)."""
    for el in findall(root, name):
        txt = (el.text or "").strip()
        if txt:
            return txt
    return None
