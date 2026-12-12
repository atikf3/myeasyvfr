"""Route import (spec section 5c / EFB integration).

Pilots draw a route in an EFB (ForeFlight, SkyDemon, AirNavPro, Garmin Pilot),
export it as a file, and drop it into myEasyVFR. We parse the file into an
ordered waypoint list, then DERIVE the nav-log geometry (true course, distance,
magnetic variation) from the coordinates — the engine half the file does not
contain (TAS, wind, aircraft, load) stays user input.

This is structured-data parsing only — no OCR, no chart vision (spec section 1).

Supported formats:
  - Garmin FlightPlan v1 XML (``.fpl``) — what ForeFlight / Garmin Pilot export.
  - GPX routes (``.gpx``) — SkyDemon / AirNavPro.

Public entry point: :func:`parse_route_file` -> :class:`ImportedRoute`.
"""

from __future__ import annotations

from .garmin_fpl import parse_garmin_fpl
from .gpx import parse_gpx
from .model import ImportedLeg, ImportedRoute, ImportedWaypoint

__all__ = [
    "MAX_ROUTE_POINTS",
    "ImportedLeg",
    "ImportedRoute",
    "ImportedWaypoint",
    "UnsupportedRouteFile",
    "parse_route_file",
]


class UnsupportedRouteFile(ValueError):
    """Raised when a file matches no known route format."""


def _decode(content: bytes) -> str:
    """Decode bytes to text, honouring the BOM EFBs emit.

    ForeFlight's ``.fpl`` is UTF-16 with a BOM but carries an
    ``encoding="utf-8"`` XML declaration — contradictory, so we decode by BOM
    and let the parsers strip the prolog.
    """
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16")
    if content.startswith(b"\xef\xbb\xbf"):
        return content.decode("utf-8-sig")
    return content.decode("utf-8", errors="replace")


MAX_ROUTE_POINTS = 200


def parse_route_file(content: bytes, filename: str | None = None) -> ImportedRoute:
    """Parse an EFB route export (see :func:`_parse_route_file`), rejecting
    routes with more than ``MAX_ROUTE_POINTS`` waypoints (ValueError)."""
    imported = _parse_route_file(content, filename)
    if len(imported.waypoints) > MAX_ROUTE_POINTS:
        raise ValueError(
            f"Route has {len(imported.waypoints)} waypoints; the maximum is {MAX_ROUTE_POINTS}."
        )
    return imported


def _parse_route_file(content: bytes, filename: str | None = None) -> ImportedRoute:
    """Parse an EFB route export into an :class:`ImportedRoute`.

    Detection is content-based (filename is only a hint): Garmin ``flight-plan``
    root vs GPX ``gpx`` root.
    """
    text = _decode(content)
    head = text[:512].lower()

    if "flight-plan" in head or "garmin" in head:
        return parse_garmin_fpl(text)
    if "<gpx" in head:
        return parse_gpx(text)

    # Filename fallback for ambiguous/whitespace-prefixed payloads.
    name = (filename or "").lower()
    if name.endswith(".fpl"):
        return parse_garmin_fpl(text)
    if name.endswith(".gpx"):
        return parse_gpx(text)

    raise UnsupportedRouteFile(
        "Unrecognised route file — expected a Garmin .fpl or .gpx export "
        "(ForeFlight, SkyDemon, AirNavPro, Garmin Pilot)."
    )
