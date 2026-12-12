"""Nav log engine — wind triangle per leg (spec section 6.3). Pure, no I/O.

Per leg, given true course (TC), TAS, wind, and a single mag-var for the route:
    wca = asin( ws * sin(wind_dir - tc) / tas )         [wind correction angle]
    th  = tc + wca                                       [true heading]
    gs  = tas*cos(wca) - ws*cos(wind_dir - tc)           [ground speed]
    mh  = th + mag_var                                   [magnetic heading]
    ete_min = distance_nm / gs * 60
    leg_fuel_usg = ete_min/60 * burn

DEVIATION FROM SPEC (section 6.3): the brief writes the ground-speed term as
`+ ws*cos(wind_dir - tc)`, but `wind_dir` is the direction the wind blows FROM
(METAR convention). Deriving the wind triangle in the course frame, the
along-track term is `- ws*cos(wind_dir - tc)`: a headwind (wind_dir == tc)
must REDUCE ground speed. The `+` form gives a tailwind for a head-on wind,
which is wrong. We use the physically-correct minus sign and pin it with a
head/tail/crosswind test (test_navlog.py). Safety-relevant: correctness over
literal transcription.

Mag-var convention (see models/flight.py): WEST positive, EAST negative, so
mh = th + mag_var. Switzerland ~2-3° E => mag_var negative.

Headings are normalised to [0, 360). Total ETE feeds the fuel engine's
trip_time_h.

Infeasible legs (v0.17.2, safety fix): when the crosswind component exceeds
TAS (|ws*sin(wind_dir - tc)| > tas) no heading can hold the course, and when
the headwind component is at least the along-track airspeed the ground speed
is <= 0. Both used to produce plausible-looking or infinite numbers (a clamped
asin, ETE = inf). Such a leg is now returned with ``feasible=False``, an
``infeasible_reason`` and ``None`` for every derived quantity, and the route
totals become ``None``: callers must render "not flyable" (NOGO), never a
number. Every number returned is finite.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..models.flight import Leg


def _norm360(deg: float) -> float:
    # Python's float modulo can return exactly 360.0 for a tiny negative input
    # (e.g. -7e-15 % 360 == 360.0); fold that back to 0 so headings stay in
    # [0, 360). Found by the hypothesis property test.
    r = deg % 360.0
    return 0.0 if r >= 360.0 else r


# Ground speeds at or below this are treated as "the aircraft cannot make
# progress along the course" (also keeps ETE finite).
MIN_GROUND_SPEED_KT = 1e-6


@dataclass
class NavLegResult:
    """One leg of the nav log.

    When ``feasible`` is False the derived fields (wca/headings/GS/ETE/fuel)
    are None and ``infeasible_reason`` says why.
    """

    from_wp: str
    to_wp: str
    true_course_deg: float
    wca_deg: float | None
    true_heading_deg: float | None
    mag_heading_deg: float | None
    ground_speed_kt: float | None
    distance_nm: float
    ete_min: float | None
    fuel_usg: float | None
    feasible: bool = True
    infeasible_reason: str | None = None


@dataclass
class NavLogResult:
    legs: list[NavLegResult]
    # None when the sum is not finite (huge distances): never inf.
    total_distance_nm: float | None
    # None when any leg is infeasible or a total is not finite. All three
    # totals are None together whenever the route is not flyable.
    total_ete_min: float | None
    total_fuel_usg: float | None

    @property
    def feasible(self) -> bool:
        """Route flyable: every leg is feasible and the totals are finite."""
        return (all(leg.feasible for leg in self.legs)
                and self.total_distance_nm is not None
                and self.total_ete_min is not None
                and self.total_fuel_usg is not None)

    @property
    def infeasible_legs(self) -> list[NavLegResult]:
        return [leg for leg in self.legs if not leg.feasible]

    @property
    def total_time_h(self) -> float | None:
        return None if self.total_ete_min is None else self.total_ete_min / 60.0


def compute_leg(
    leg: Leg,
    tas_kt: float,
    wind_dir_deg: float,
    wind_speed_kt: float,
    mag_var_deg: float,
    burn_gph: float,
) -> NavLegResult:
    tc = leg.true_course_deg

    def infeasible(reason: str) -> NavLegResult:
        return NavLegResult(
            from_wp=leg.from_wp, to_wp=leg.to_wp, true_course_deg=tc,
            wca_deg=None, true_heading_deg=None, mag_heading_deg=None,
            ground_speed_kt=None, distance_nm=leg.distance_nm,
            ete_min=None, fuel_usg=None,
            feasible=False, infeasible_reason=reason,
        )

    # Engine-level guard: the models validate these, but the engine must not
    # turn bad input into a plausible number.
    inputs = (tc, leg.distance_nm, tas_kt, wind_dir_deg, wind_speed_kt,
              mag_var_deg, burn_gph)
    if not all(math.isfinite(x) for x in inputs):
        return infeasible("invalid input (non-finite number)")
    if tas_kt <= 0 or wind_speed_kt < 0 or leg.distance_nm <= 0 or burn_gph < 0:
        return infeasible("invalid input (TAS/distance must be > 0, wind/burn >= 0)")

    wind_angle = math.radians(wind_dir_deg - tc)

    # Wind correction angle. |sin_wca| > 1 means the crosswind component
    # exceeds TAS: no heading holds the course. Not clamped (a clamped value
    # gives a plausible but impossible WCA/GS).
    crosswind = wind_speed_kt * math.sin(wind_angle)
    sin_wca = crosswind / tas_kt
    if abs(sin_wca) > 1.0 + 1e-12:
        return infeasible(
            f"crosswind component {abs(crosswind):.0f} kt exceeds TAS {tas_kt:.0f} kt "
            "— course cannot be held"
        )
    sin_wca = max(-1.0, min(1.0, sin_wca))  # only rounding noise past this point
    wca = math.degrees(math.asin(sin_wca))

    gs = tas_kt * math.cos(math.radians(wca)) - wind_speed_kt * math.cos(wind_angle)
    # All inputs are finite (checked above), so gs is never NaN and this is
    # equivalent to `not gs > MIN_GROUND_SPEED_KT`.
    if gs <= MIN_GROUND_SPEED_KT:
        return infeasible(
            f"ground speed {max(gs, 0.0):.0f} kt: headwind {wind_speed_kt * math.cos(wind_angle):.0f} kt "
            f"at or above TAS {tas_kt:.0f} kt — no progress along the course"
        )

    th = _norm360(tc + wca)
    mh = _norm360(th + mag_var_deg)

    ete_min = leg.distance_nm / gs * 60.0
    fuel = ete_min / 60.0 * burn_gph
    if not (math.isfinite(ete_min) and math.isfinite(fuel)):
        return infeasible("ground speed too low for a finite leg time")

    return NavLegResult(
        from_wp=leg.from_wp,
        to_wp=leg.to_wp,
        true_course_deg=tc,
        wca_deg=wca,
        true_heading_deg=th,
        mag_heading_deg=mh,
        ground_speed_kt=gs,
        distance_nm=leg.distance_nm,
        ete_min=ete_min,
        fuel_usg=fuel,
    )


def compute_navlog(
    legs: list[Leg],
    tas_kt: float,
    wind_dir_deg: float,
    wind_speed_kt: float,
    mag_var_deg: float,
    burn_gph: float,
) -> NavLogResult:
    results = [
        compute_leg(leg, tas_kt, wind_dir_deg, wind_speed_kt, mag_var_deg, burn_gph)
        for leg in legs
    ]
    etes = [r.ete_min for r in results]
    fuels = [r.fuel_usg for r in results]
    total_ete: float | None = None
    total_fuel: float | None = None
    distance_sum = float(sum(r.distance_nm for r in results))
    total_distance: float | None = distance_sum if math.isfinite(distance_sum) else None
    # Totals only when every leg is feasible (feasible legs carry ETE + fuel)
    # and the distance total is finite.
    if total_distance is not None and all(r.feasible for r in results):
        ete_vals = [e for e in etes if e is not None]
        fuel_vals = [f for f in fuels if f is not None]
        if len(ete_vals) == len(results) and len(fuel_vals) == len(results):
            ete_sum, fuel_sum = float(sum(ete_vals)), float(sum(fuel_vals))
            if math.isfinite(ete_sum) and math.isfinite(fuel_sum):
                total_ete, total_fuel = ete_sum, fuel_sum
    return NavLogResult(
        legs=results,
        total_distance_nm=total_distance,
        total_ete_min=total_ete,
        total_fuel_usg=total_fuel,
    )
