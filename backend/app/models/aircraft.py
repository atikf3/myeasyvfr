"""Aircraft + W&B data shapes (spec section 5).

Numbers live in the YAML profiles; these are just the validated shapes the
engine computes against. Internal math is always in lb / inches; conversions
happen at the input boundary (spec section 6.1).
"""

from __future__ import annotations

import itertools
import math
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# All aircraft figures must be finite numbers (NaN/Infinity -> validation error).
_FINITE = ConfigDict(allow_inf_nan=False)


def stringify_non_finite(data: Any) -> Any:
    """Replace NaN/±Infinity floats in raw input by their text ("nan", "inf").

    Used as a ``mode="before"`` validator on request-level models. The float
    fields still reject the value (``allow_inf_nan=False`` parses "nan" and
    refuses it), but the validation error then echoes a *string* input, so the
    422 body stays JSON-serialisable instead of crashing into a 500 when the
    client sent a JSON ``NaN`` literal.
    """
    if isinstance(data, float) and not math.isfinite(data):
        return repr(data)
    if isinstance(data, dict):
        return {k: stringify_non_finite(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return type(data)(stringify_non_finite(v) for v in data)
    return data


class Station(BaseModel):
    """A loadable position with a fixed arm (inches aft of datum), from the AFM."""

    model_config = _FINITE

    name: str = Field(min_length=1)  # "front_seats", "rear_seats", "baggage"
    arm_in: float
    max_weight_lb: float | None = Field(default=None, ge=0)


def _cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _segments_touch(p1, p2, q1, q2) -> bool:
    """True if closed segments p1p2 and q1q2 share at least one point."""
    d1, d2 = _cross(q1, q2, p1), _cross(q1, q2, p2)
    d3, d4 = _cross(p1, p2, q1), _cross(p1, p2, q2)
    if ((d1 > 0) != (d2 > 0)) and d1 != 0 and d2 != 0 and \
       ((d3 > 0) != (d4 > 0)) and d3 != 0 and d4 != 0:
        return True

    def on(a, b, c, d) -> bool:  # c on segment ab, given collinear (d == 0)
        return d == 0 and min(a[0], b[0]) <= c[0] <= max(a[0], b[0]) and \
            min(a[1], b[1]) <= c[1] <= max(a[1], b[1])

    return (on(q1, q2, p1, d1) or on(q1, q2, p2, d2)
            or on(p1, p2, q1, d3) or on(p1, p2, q2, d4))


def _dedupe_vertices(v: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Drop consecutive duplicates and a closing vertex equal to the first."""
    pts: list[tuple[float, float]] = []
    for p in v:
        if not pts or p != pts[-1]:
            pts.append(p)
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    return pts


def _check_non_degenerate(pts: list[tuple[float, float]]) -> None:
    n = len(pts)
    area2 = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1]
                for i in range(n))
    # Scale-aware degeneracy check (weights ~1e3 lb x arms ~1e2 in).
    span_x = max(p[0] for p in pts) - min(p[0] for p in pts)
    span_y = max(p[1] for p in pts) - min(p[1] for p in pts)
    if not math.isfinite(area2) or abs(area2) <= 1e-9 * max(span_x * span_y, 1e-300):
        raise ValueError("CG envelope is degenerate (zero area)")


def _check_not_self_intersecting(pts: list[tuple[float, float]]) -> None:
    n = len(pts)
    edges = [(pts[i], pts[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue  # adjacent edges share a vertex by construction
            if _segments_touch(*edges[i], *edges[j]):
                raise ValueError("CG envelope polygon is self-intersecting")


class CGEnvelope(BaseModel):
    """Certified CG envelope as a polygon of (weight_lb, cg_in) vertices.

    Validated as a simple polygon: at least 3 distinct vertices, non-zero area,
    no self-intersection (a bow-tie makes point-in-polygon meaningless).
    Consecutive duplicates, including a closing vertex equal to the first, are
    dropped.
    """

    model_config = _FINITE

    vertices: list[tuple[float, float]] = Field(max_length=64)

    @field_validator("vertices")
    @classmethod
    def _simple_polygon(cls, v: list[tuple[float, float]]):
        pts = _dedupe_vertices(v)
        if len(set(pts)) < 3 or len(set(pts)) != len(pts):
            raise ValueError("CG envelope needs at least 3 distinct vertices, "
                             "each used once")
        _check_non_degenerate(pts)
        _check_not_self_intersecting(pts)
        return pts


class PerformanceTable(BaseModel):
    """One AFM performance chart, digitised: distance by pressure altitude x OAT.

    Values come from THIS aircraft's AFM only (spec section 11), for the stated
    weight (use the maximum-weight chart: conservative). Lookups interpolate
    inside the grid and never extrapolate.
    """

    model_config = _FINITE

    weight_lb: float = Field(gt=0)
    pressure_altitudes_ft: list[float]  # ascending, one per row
    temperatures_c: list[float]  # ascending, one per column
    distances_m: list[list[Annotated[float, Field(ge=0)]]]
    source: str  # e.g. "AFM HB-OJI section 5, fig. 5-9"

    @model_validator(mode="after")
    def _grid_is_consistent(self):
        for name, axis in (("pressure_altitudes_ft", self.pressure_altitudes_ft),
                           ("temperatures_c", self.temperatures_c)):
            if not axis or any(b <= a for a, b in itertools.pairwise(axis)):
                raise ValueError(f"{name} must be non-empty and strictly ascending")
        if len(self.distances_m) != len(self.pressure_altitudes_ft) or any(
            len(row) != len(self.temperatures_c) for row in self.distances_m
        ):
            raise ValueError("distances_m must have one row per pressure altitude "
                             "and one column per temperature")
        return self


class AircraftPerformance(BaseModel):
    """Optional AFM performance tables (distances over a 50 ft obstacle)."""

    takeoff_distance_50ft: PerformanceTable | None = None
    landing_distance_50ft: PerformanceTable | None = None


class Aircraft(BaseModel):
    """One airframe's certified figures. All from the AFM + weighing report."""

    model_config = _FINITE

    registration: str
    type: str
    empty_weight_lb: float = Field(gt=0)
    empty_arm_in: float
    mtow_lb: float = Field(gt=0)
    fuel_burn_gph: float = Field(gt=0)
    usable_fuel_usg: float = Field(gt=0)
    fuel_arm_in: float
    avgas_lb_per_usg: float = Field(default=6.0, gt=0)  # AvGas 100LL standard density
    stations: list[Station] = Field(max_length=32)
    cg_envelope: CGEnvelope
    performance: AircraftPerformance | None = None  # AFM tables, when digitised

    @model_validator(mode="before")
    @classmethod
    def _no_raw_nan(cls, data: Any) -> Any:
        return stringify_non_finite(data)

    @field_validator("stations")
    @classmethod
    def _unique_station_names(cls, v: list[Station]):
        names = [s.name for s in v]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"duplicate station name(s): {dupes}")
        return v

    def station(self, name: str) -> Station | None:
        return next((s for s in self.stations if s.name == name), None)
