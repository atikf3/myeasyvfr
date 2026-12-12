"""Performance helpers for the briefing's Performance step (spec section 1).

Pure functions, no I/O.

- Pressure / density altitude from an aerodrome's elevation, QNH and OAT, using
  the ICAO standard atmosphere (troposphere, dry air: humidity is ignored, which
  slightly *under*-states density altitude on humid days).
- `table_lookup`: bilinear interpolation in an AFM performance table indexed by
  pressure altitude x OAT. It never extrapolates: outside the table it returns
  None so the caller says "compute manually" instead of inventing a figure.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence

ISA_P0_HPA = 1013.25
ISA_T0_K = 288.15
ISA_LAPSE_C_PER_1000FT = 1.98

# ISA troposphere: p/p0 = (1 - h/H_P) ** (1/N_P);  rho/rho0 = (1 - h/H_RHO) ** (1/N_RHO)
_H_P_FT = 145366.45
_N_P = 0.190284
_H_RHO_FT = 145442.16
_N_RHO = 0.234969


def _real(value: float) -> float | None:
    """The value if it is a finite float, else None (never NaN / inf / complex)."""
    return value if isinstance(value, float) and math.isfinite(value) else None


def _pow(base: float, exponent: float) -> float | None:
    """base ** exponent, None where Python would give a complex number or raise.

    A negative base to a fractional power is complex in Python (an elevation
    above ~145,000 ft, a negative QNH); overflow raises OverflowError.
    """
    if base < 0:
        return None
    try:
        return _real(base ** exponent)
    except (ArithmeticError, ValueError):
        return None


def isa_temp_c(pressure_altitude_ft: float) -> float | None:
    """ISA temperature at a pressure altitude; None when not computable."""
    return _real(15.0 - ISA_LAPSE_C_PER_1000FT * pressure_altitude_ft / 1000.0)


def pressure_altitude_ft(elevation_ft: float, qnh_hpa: float) -> float | None:
    """Pressure altitude at an aerodrome; None when outside the ISA formula.

    QNH is the station pressure reduced to sea level through the standard
    atmosphere, so: station pressure = QNH lowered by the ISA ratio for the
    elevation, then the altitude of that pressure in the ISA.

    None (not computed) instead of a complex number, NaN, inf or a crash when
    the inputs leave the formula's real, finite domain.
    """
    if not (math.isfinite(elevation_ft) and math.isfinite(qnh_hpa)) or qnh_hpa < 0:
        return None  # non-finite input, or a negative pressure (not a QNH)
    ratio = _pow(1 - elevation_ft / _H_P_FT, 1 / _N_P)
    if ratio is None:
        return None
    station_hpa = qnh_hpa * ratio
    factor = _pow(station_hpa / ISA_P0_HPA, _N_P)
    if factor is None:
        return None
    return _real(_H_P_FT * (1 - factor))


def density_altitude_ft(pressure_altitude_ft: float, oat_c: float) -> float | None:
    """Altitude in the ISA with the same air density (dry air).

    None (not computed) outside the formula's domain: above ~145,000 ft
    pressure altitude, at or below absolute zero, or on a non-finite input.
    """
    if not (math.isfinite(pressure_altitude_ft) and math.isfinite(oat_c)):
        return None
    pressure_ratio = _pow(1 - pressure_altitude_ft / _H_P_FT, 1 / _N_P)
    kelvin = oat_c + 273.15
    if pressure_ratio is None or kelvin == 0:
        return None
    factor = _pow(pressure_ratio * ISA_T0_K / kelvin, _N_RHO)
    if factor is None:
        return None
    return _real(_H_RHO_FT * (1 - factor))


def _bracket(axis: Sequence[float], x: float) -> tuple[int, int, float] | None:
    """Indices (i, j) around x on an ascending axis and the weight of axis[j]."""
    if x < axis[0] or x > axis[-1]:
        return None
    if len(axis) == 1:
        return 0, 0, 0.0
    j = min(max(bisect_right(axis, x), 1), len(axis) - 1)
    i = j - 1
    span = axis[j] - axis[i]
    return i, j, (x - axis[i]) / span


def table_lookup(
    pressure_altitudes_ft: Sequence[float],
    temperatures_c: Sequence[float],
    values: Sequence[Sequence[float]],
    pressure_altitude: float,
    oat_c: float,
) -> float | None:
    """Bilinear interpolation; None when (PA, OAT) lies outside the table.

    Also None (never NaN) when an input or the interpolated cells are not
    finite, so the caller says "compute manually" instead of showing NaN.
    """
    if not (math.isfinite(pressure_altitude) and math.isfinite(oat_c)):
        return None
    rows = _bracket(pressure_altitudes_ft, pressure_altitude)
    cols = _bracket(temperatures_c, oat_c)
    if rows is None or cols is None:
        return None
    r0, r1, wr = rows
    c0, c1, wc = cols
    low = values[r0][c0] * (1 - wc) + values[r0][c1] * wc
    high = values[r1][c0] * (1 - wc) + values[r1][c1] * wc
    result = low * (1 - wr) + high * wr
    return result if math.isfinite(result) else None
