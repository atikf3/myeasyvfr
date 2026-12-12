"""Geodesy for imported routes — derive leg geometry from lat/lon.

Pure functions, no I/O except the World Magnetic Model lookup (pygeomag, which
bundles the WMM coefficients locally — no network). All angles in degrees.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime

_EARTH_RADIUS_NM = 3440.065  # mean Earth radius in nautical miles


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points, in nautical miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return _EARTH_RADIUS_NM * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial true course (great circle) from point 1 to point 2, in [0, 360)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlmb = math.radians(lon2 - lon1)
    y = math.sin(dlmb) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dlmb)
    return math.degrees(math.atan2(y, x)) % 360.0


def _decimal_year(when: datetime | None) -> float:
    when = when or datetime.now(UTC)
    start = datetime(when.year, 1, 1, tzinfo=when.tzinfo)
    end = datetime(when.year + 1, 1, 1, tzinfo=when.tzinfo)
    return when.year + (when - start).total_seconds() / (end - start).total_seconds()


def mag_var_deg(
    lat: float,
    lon: float,
    *,
    altitude_ft: float = 0.0,
    when: datetime | None = None,
) -> float | None:
    """Magnetic variation at a point, in myEasyVFR's convention (WEST +, EAST −).

    The WMM gives declination as EAST-positive; we negate so the value drops
    straight into ``Route.mag_var_deg`` and ``mh = th + mag_var`` (see
    ``models/flight.py``). Returns ``None`` if the model is unavailable, so the
    caller can fall back to a manual value rather than guessing.
    """
    try:
        from pygeomag import GeoMag
    except Exception:  # pragma: no cover - dependency missing  # noqa: BLE001 (degrade to None)
        return None

    try:
        result = GeoMag().calculate(
            glat=lat,
            glon=lon,
            alt=altitude_ft * 0.0003048,  # feet -> kilometres for pygeomag
            time=_decimal_year(when),
        )
    except Exception:  # pragma: no cover - out-of-range coords/epoch  # noqa: BLE001 (degrade to None)
        return None
    return round(-result.d, 2)
