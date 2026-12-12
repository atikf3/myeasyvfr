"""Weight & Balance engine (spec section 6.1). Pure, no I/O.

Mirrors what Gyronimo does today: build a moment table (weight × arm), sum to a
total weight and CG, then check the point against MTOW and the certified CG
envelope (point-in-polygon).

Inputs may mix kg (loads) and USG (fuel); they are converted to lb at the
boundary. All internal math is lb / inches.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..models.aircraft import Aircraft, CGEnvelope
from ..models.briefing import Flag
from .units import usg_to_lb

NOT_FINITE_TOTAL = "total (not finite)"


@dataclass
class WBRow:
    name: str
    weight_lb: float
    arm_in: float | None  # None: unknown station (no arm, no moment)

    @property
    def moment_in_lb(self) -> float | None:
        return None if self.arm_in is None else self.weight_lb * self.arm_in


@dataclass
class WBResult:
    rows: list[WBRow]
    total_weight_lb: float
    total_moment_in_lb: float
    cg_in: float
    mtow_lb: float
    within_mtow: bool
    within_envelope: bool
    station_overloads: list[str] = field(default_factory=list)
    flag: Flag = Flag.OK
    # Load keys that match no station of this aircraft and carry weight (a
    # typo such as "bagage"). Their arm is unknown, so the CG is undetermined:
    # NOGO. (Zero-weight unknown keys are harmless and ignored.)
    unknown_stations: list[str] = field(default_factory=list)
    # Load/fuel values that are non-finite or negative: NOGO.
    invalid_loads: list[str] = field(default_factory=list)

    @property
    def cg_determined(self) -> bool:
        return not self.unknown_stations and not self.invalid_loads

    @property
    def over_by_lb(self) -> float:
        return max(0.0, self.total_weight_lb - self.mtow_lb)


def point_in_polygon(weight: float, cg: float, envelope: CGEnvelope) -> bool:
    """Ray-casting point-in-polygon over (weight_lb, cg_in) vertices.

    Points exactly on an edge count as inside (a CG on the certified limit is
    legal). Vertices are treated as a closed polygon in (x=weight, y=cg) space.
    """
    pts = envelope.vertices
    n = len(pts)
    x, y = weight, cg

    inside = False
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]

        # On-edge test (within tolerance) -> inside.
        if _on_segment(x, y, x1, y1, x2, y2):
            return True

        # Ray cast to the right along +x.
        if (y1 > y) != (y2 > y):
            x_intersect = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < x_intersect:
                inside = not inside
    return inside


def _on_segment(px, py, x1, y1, x2, y2, tol: float = 1e-9) -> bool:
    # Collinear?
    cross = (x2 - x1) * (py - y1) - (y2 - y1) * (px - x1)
    if abs(cross) > tol * max(1.0, abs(x2 - x1) + abs(y2 - y1)):
        return False
    # Within bounding box?
    return bool(
        min(x1, x2) - tol <= px <= max(x1, x2) + tol
        and min(y1, y2) - tol <= py <= max(y1, y2) + tol
    )


def _is_valid_amount(value) -> bool:
    """True for a finite, non-negative real number."""
    return isinstance(value, (int, float)) and math.isfinite(value) and value >= 0


def _usable(name: str, value: float, invalid: list[str]) -> float:
    """Non-finite / negative values are reported and counted as 0 lb."""
    if not _is_valid_amount(value):
        invalid.append(name)
        return 0.0
    return float(value)


def _station_rows(
    aircraft: Aircraft, load_lb: dict[str, float], rows: list[WBRow], invalid: list[str]
) -> list[str]:
    """Append one row per station; return per-station overload messages."""
    overloads: list[str] = []
    for station in aircraft.stations:
        w = _usable(station.name, load_lb.get(station.name, 0.0), invalid)
        if station.max_weight_lb is not None and w > station.max_weight_lb:
            overloads.append(
                f"{station.name}: {w:.0f} lb > {station.max_weight_lb:.0f} lb limit"
            )
        rows.append(WBRow(station.name, w, station.arm_in))
    return overloads


def _unknown_loads(
    aircraft: Aircraft, load_lb: dict[str, float], invalid: list[str]
) -> tuple[list[str], float]:
    """Load keys with no matching station and their summed (valid) weight."""
    station_names = {s.name for s in aircraft.stations}
    unknown: list[str] = []
    unknown_weight = 0.0
    for name in sorted(set(load_lb) - station_names):
        w = _usable(name, load_lb[name], invalid)
        if w > 0:
            unknown.append(name)
            unknown_weight += w
    return unknown, unknown_weight


def compute_weight_balance(
    aircraft: Aircraft,
    load_lb: dict[str, float],
    fuel_usg: float,
) -> WBResult:
    """Compute the loading table, totals, CG, and the resulting flag.

    `load_lb` keys are station names; values are pounds (convert kg→lb before
    calling, e.g. via engine.units.kg_to_lb). `fuel_usg` is converted to lb here
    using the aircraft's configured density.
    """
    rows: list[WBRow] = [
        WBRow("Empty aircraft", aircraft.empty_weight_lb, aircraft.empty_arm_in)
    ]
    invalid: list[str] = []

    overloads = _station_rows(aircraft, load_lb, rows, invalid)

    # Load keys that don't match a station are surfaced, never placed at an
    # invented arm. Their weight counts towards the total (conservative for
    # MTOW) but not the moment; the CG is then undetermined -> NOGO.
    unknown, unknown_weight = _unknown_loads(aircraft, load_lb, invalid)

    fuel_ok = _is_valid_amount(fuel_usg)
    if not fuel_ok:
        invalid.append("fuel")
    fuel_shown = fuel_usg if fuel_ok else 0.0
    fuel_lb = usg_to_lb(fuel_shown, aircraft.avgas_lb_per_usg)
    rows.append(WBRow(f"Fuel ({fuel_shown:.1f} USG)", fuel_lb, aircraft.fuel_arm_in))

    known_weight = sum(r.weight_lb for r in rows)
    total_moment = sum(r.moment_in_lb or 0.0 for r in rows)
    cg = total_moment / known_weight if known_weight > 0 else 0.0
    total_weight = known_weight + unknown_weight
    for name in unknown:
        rows.append(WBRow(f"{name} (unknown station)", float(load_lb[name]), None))

    # Valid inputs can still overflow (a fuel quantity near 1e308 USG, sums of
    # huge loads). Never show inf/NaN: report a clean NOGO with zeroed rows
    # and totals, and name the problem.
    quantities = (fuel_lb, unknown_weight, known_weight, total_moment, cg, total_weight)
    if not all(math.isfinite(q) for q in quantities):
        invalid.append(NOT_FINITE_TOTAL)
        rows = [rows[0]] + [WBRow(r.name, 0.0, r.arm_in) for r in rows[1:]]
        return WBResult(
            rows=rows,
            total_weight_lb=0.0,
            total_moment_in_lb=0.0,
            cg_in=0.0,
            mtow_lb=aircraft.mtow_lb,
            within_mtow=False,
            within_envelope=False,
            station_overloads=overloads,
            flag=Flag.NOGO,
            unknown_stations=unknown,
            invalid_loads=invalid,
        )

    within_mtow = total_weight <= aircraft.mtow_lb + 1e-6
    within_envelope = (
        not unknown and known_weight > 0
        and math.isfinite(cg)
        and point_in_polygon(total_weight, cg, aircraft.cg_envelope)
    )

    if not within_mtow or not within_envelope or overloads or unknown or invalid:
        flag = Flag.NOGO
    else:
        flag = Flag.OK

    return WBResult(
        rows=rows,
        total_weight_lb=total_weight,
        total_moment_in_lb=total_moment,
        cg_in=cg,
        mtow_lb=aircraft.mtow_lb,
        within_mtow=within_mtow,
        within_envelope=within_envelope,
        station_overloads=overloads,
        flag=flag,
        unknown_stations=unknown,
        invalid_loads=invalid,
    )
