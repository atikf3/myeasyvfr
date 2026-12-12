"""Sunrise/sunset and civil twilight (pure, no I/O, no dependencies).

Standard NOAA solar-position algorithm (the one behind the NOAA solar
calculator spreadsheet; Meeus, *Astronomical Algorithms*): Julian century ->
mean longitude/anomaly -> equation of centre -> apparent longitude ->
declination and equation of time -> hour angle for a target solar zenith.

  * sunrise/sunset: zenith 90.833 deg (refraction + solar radius)
  * civil twilight: zenith 96 deg (sun 6 deg below the horizon)

The solar quantities are evaluated at local solar noon of the requested date
(not at 00:00 UT), which keeps the error well under a minute at Swiss
latitudes. Stated tolerance: +/- 2 min (tests cross-check against an
independent Spencer-series implementation). Decision support only: the PIC
checks official sunset/end of twilight.

Polar edge cases never raise: when the sun does not cross a given zenith on
that date, the corresponding times are ``None`` and the ``*_always_*`` flags
say which way it is.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

SUNRISE_ZENITH_DEG = 90.833
CIVIL_ZENITH_DEG = 96.0
_J2000 = 2451545.0


@dataclass(frozen=True)
class SunTimes:
    """Event times as aware UTC datetimes; ``None`` where the event does not occur."""

    sunrise: datetime | None
    sunset: datetime | None
    civil_dawn: datetime | None  # start of morning civil twilight
    civil_dusk: datetime | None  # end of evening civil twilight
    solar_noon: datetime
    sun_always_up: bool  # sun never below the horizon (midnight sun)
    sun_always_down: bool  # sun never above the horizon (polar night)
    civil_always_light: bool  # sun never below -6 deg: no civil night at all
    civil_always_dark: bool  # sun never above -6 deg: civil night all day


def _julian_day(d: date) -> float:
    """Julian day number at 00:00 UT of the Gregorian date."""
    y, m = d.year, d.month
    if m <= 2:
        y, m = y - 1, m + 12
    a = y // 100
    b = 2 - a + a // 4
    return math.floor(365.25 * (y + 4716)) + math.floor(30.6001 * (m + 1)) + d.day + b - 1524.5


def _solar_position(jd: float) -> tuple[float, float]:
    """(declination in radians, equation of time in minutes) at Julian day ``jd``."""
    t = (jd - _J2000) / 36525.0
    l0 = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360.0
    m = math.radians(357.52911 + t * (35999.05029 - 0.0001537 * t))
    ecc = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    centre = (math.sin(m) * (1.914602 - t * (0.004817 + 0.000014 * t))
              + math.sin(2 * m) * (0.019993 - 0.000101 * t)
              + math.sin(3 * m) * 0.000289)
    omega = math.radians(125.04 - 1934.136 * t)
    app_long = math.radians(l0 + centre - 0.00569 - 0.00478 * math.sin(omega))
    obliq = (23.0 + (26.0 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60.0) / 60.0
             + 0.00256 * math.cos(omega))
    obliq_r = math.radians(obliq)
    decl = math.asin(math.sin(obliq_r) * math.sin(app_long))
    y = math.tan(obliq_r / 2.0) ** 2
    l0_r = math.radians(l0)
    eq_time = 4.0 * math.degrees(
        y * math.sin(2 * l0_r) - 2 * ecc * math.sin(m)
        + 4 * ecc * y * math.sin(m) * math.cos(2 * l0_r)
        - 0.5 * y * y * math.sin(4 * l0_r) - 1.25 * ecc * ecc * math.sin(2 * m))
    return decl, eq_time


def _cos_hour_angle(lat_rad: float, decl: float, zenith_deg: float) -> float:
    """cos(hour angle) for the zenith; >1 sun never reaches it, <-1 always above it."""
    denom = math.cos(lat_rad) * math.cos(decl)
    num = math.cos(math.radians(zenith_deg)) - math.sin(lat_rad) * math.sin(decl)
    if abs(denom) < 1e-12:  # exactly at a pole
        return 2.0 if num > 0 else -2.0
    return num / denom


def _pair(midnight: datetime, noon_min: float,
          cos_ha: float) -> tuple[datetime | None, datetime | None]:
    """(rise, set) around ``noon_min`` (minutes after 00:00 UT); None if no crossing."""
    if not -1.0 <= cos_ha <= 1.0:
        return None, None
    ha_min = 4.0 * math.degrees(math.acos(cos_ha))
    return (midnight + timedelta(minutes=noon_min - ha_min),
            midnight + timedelta(minutes=noon_min + ha_min))


def _valid_coords(lat_deg: float, lon_deg: float) -> bool:
    return (math.isfinite(lat_deg) and math.isfinite(lon_deg)
            and -90.0 <= lat_deg <= 90.0 and -180.0 <= lon_deg <= 180.0)


def sun_times(lat_deg: float, lon_deg: float, day: date) -> SunTimes:
    """Sun events for the local solar day ``day`` at (lat, lon); lon east positive.

    Raises ValueError for non-finite or out-of-range coordinates.
    """
    if not _valid_coords(lat_deg, lon_deg):
        raise ValueError(f"invalid coordinates: lat={lat_deg}, lon={lon_deg}")
    jd0 = _julian_day(day)
    lat = math.radians(lat_deg)
    noon_min = 720.0 - 4.0 * lon_deg  # first guess, refined at solar noon
    decl = 0.0
    for _ in range(2):
        decl, eq_time = _solar_position(jd0 + noon_min / 1440.0)
        noon_min = 720.0 - 4.0 * lon_deg - eq_time
    midnight = datetime(day.year, day.month, day.day, tzinfo=UTC)
    cos_sun = _cos_hour_angle(lat, decl, SUNRISE_ZENITH_DEG)
    cos_civil = _cos_hour_angle(lat, decl, CIVIL_ZENITH_DEG)
    sunrise, sunset = _pair(midnight, noon_min, cos_sun)
    dawn, dusk = _pair(midnight, noon_min, cos_civil)
    return SunTimes(
        sunrise=sunrise, sunset=sunset, civil_dawn=dawn, civil_dusk=dusk,
        solar_noon=midnight + timedelta(minutes=noon_min),
        sun_always_up=cos_sun < -1.0, sun_always_down=cos_sun > 1.0,
        civil_always_light=cos_civil < -1.0, civil_always_dark=cos_civil > 1.0,
    )
