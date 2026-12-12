"""Fuel planning engine (spec section 6.2). Pure, no I/O.

Reproduces the club fuel table exactly:
    trip      = trip_time_h      * burn
    alternate = alternate_time_h * burn
    reserve   = reserve_time_h   * burn   (VFR day 30 min default)
    minimum   = trip + alternate + reserve
    extra     = user input (>= 0)
    block     = minimum + extra
Each row carries a time and a fuel quantity (USG). block must be <= usable
fuel, else NOGO.

Times are carried as decimal hours internally and also formatted "HH.MM"
(minutes after the dot) to match the club table's notation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..models.briefing import Flag

NOT_COMPUTED = "—"


# Beyond this many hours (~114 years) a time is nonsense, not a flight.
MAX_DISPLAY_HOURS = 1e6


def hours_to_hhmm(hours: float | None) -> str:
    """Decimal hours -> "H.MM" where MM is minutes (e.g. 1.5 h -> '1.30').

    None, a non-finite, negative or absurdly large (> MAX_DISPLAY_HOURS) value
    renders "—" instead of raising or printing a meaningless time: a briefing
    must never 500 on an unflyable route.
    """
    if hours is None or not math.isfinite(hours) or hours < 0 or hours > MAX_DISPLAY_HOURS:
        return NOT_COMPUTED
    total_min = round(hours * 60)
    h, m = divmod(total_min, 60)
    return f"{h}.{m:02d}"


@dataclass
class FuelRow:
    label: str
    time_h: float | None  # None for rows that are not time-based (e.g. extra)
    usg: float

    @property
    def time_hhmm(self) -> str | None:
        return hours_to_hhmm(self.time_h) if self.time_h is not None else None


@dataclass
class FuelResult:
    rows: list[FuelRow]
    block_usg: float
    block_time_h: float
    usable_fuel_usg: float
    sufficient: bool
    flag: Flag
    # Reserve below the configured default (profile / VFR-day 30 min): CAUTION.
    reserve_below_default: bool = False
    default_reserve_time_h: float | None = None
    # The configured default reserve was NaN, infinite or negative: it cannot
    # be checked against, so the result is at least CAUTION (never ignored).
    default_reserve_invalid: bool = False
    # Inputs that could not be used (non-finite / negative): NOGO.
    invalid_inputs: list[str] = field(default_factory=list)

    def row(self, label: str) -> FuelRow:
        return next(r for r in self.rows if r.label == label)


def _unusable(invalid: list[str], usable_fuel_usg: float,
              default_reserve_time_h: float | None,
              default_reserve_invalid: bool = False) -> FuelResult:
    """NOGO result with zeroed rows when inputs or results are unusable."""
    zero = [FuelRow(lbl, None, 0.0) for lbl in
            ("Trip", "Alternate", "Reserve", "Minimum", "Extra", "Block")]
    usable = usable_fuel_usg
    if "usable_fuel_usg" in invalid or usable is None or not math.isfinite(usable):
        usable = 0.0
    return FuelResult(rows=zero, block_usg=0.0, block_time_h=0.0,
                      usable_fuel_usg=usable, sufficient=False, flag=Flag.NOGO,
                      invalid_inputs=invalid,
                      default_reserve_time_h=default_reserve_time_h,
                      default_reserve_invalid=default_reserve_invalid)


def compute_fuel(
    burn_gph: float,
    usable_fuel_usg: float,
    trip_time_h: float,
    alternate_time_h: float = 0.0,
    reserve_time_h: float = 0.5,  # VFR day 30 min, configurable
    extra_usg: float = 0.0,
    default_reserve_time_h: float | None = None,
) -> FuelResult:
    """Club fuel table.

    ``default_reserve_time_h`` is the reserve the pilot *should* carry (the
    minima profile's value). A ``reserve_time_h`` below it does not change the
    arithmetic (the pilot's number is used) but raises CAUTION. A NaN,
    infinite or negative default is an invalid configuration: it is dropped
    from the comparison but reported (``default_reserve_invalid``, CAUTION).
    """
    default_invalid = default_reserve_time_h is not None and (
        not math.isfinite(default_reserve_time_h) or default_reserve_time_h < 0)
    if default_invalid:
        default_reserve_time_h = None
    named = {"burn_gph": burn_gph, "usable_fuel_usg": usable_fuel_usg,
             "trip_time_h": trip_time_h, "alternate_time_h": alternate_time_h,
             "reserve_time_h": reserve_time_h, "extra_usg": extra_usg}
    # Negative extra keeps its documented behaviour (clamped to 0 below).
    invalid = [k for k, v in named.items()
               if v is None or not math.isfinite(v) or (v < 0 and k != "extra_usg")]
    if invalid:
        return _unusable(invalid, usable_fuel_usg, default_reserve_time_h, default_invalid)

    trip = trip_time_h * burn_gph
    alternate = alternate_time_h * burn_gph
    reserve = reserve_time_h * burn_gph
    minimum = trip + alternate + reserve
    extra = max(0.0, extra_usg)
    block = minimum + extra

    minimum_time = trip_time_h + alternate_time_h + reserve_time_h
    extra_time = extra / burn_gph if burn_gph else 0.0
    block_time = minimum_time + extra_time

    # Finite inputs can still overflow (huge times) or divide to inf (a
    # subnormal burn makes extra_time = extra / burn infinite). Never let a
    # non-finite quantity reach the table or the verdict: that once read OK
    # with an infinite block time.
    computed = {"trip": trip, "alternate": alternate, "reserve": reserve,
                "minimum": minimum, "block": block, "minimum_time": minimum_time,
                "extra_time": extra_time, "block_time": block_time}
    overflow = [k for k, v in computed.items() if not math.isfinite(v)]
    if overflow:
        return _unusable([f"{k} (not finite)" for k in overflow],
                         usable_fuel_usg, default_reserve_time_h, default_invalid)

    rows = [
        FuelRow("Trip", trip_time_h, trip),
        FuelRow("Alternate", alternate_time_h, alternate),
        FuelRow("Reserve", reserve_time_h, reserve),
        FuelRow("Minimum", minimum_time, minimum),
        FuelRow("Extra", extra_time, extra),
        FuelRow("Block", block_time, block),
    ]

    sufficient = block <= usable_fuel_usg + 1e-6
    reserve_below = (default_reserve_time_h is not None
                     and reserve_time_h < default_reserve_time_h - 1e-9)
    if not sufficient:
        flag = Flag.NOGO
    elif reserve_below or default_invalid:
        flag = Flag.CAUTION
    else:
        flag = Flag.OK

    return FuelResult(
        rows=rows,
        block_usg=block,
        block_time_h=block_time,
        usable_fuel_usg=usable_fuel_usg,
        sufficient=sufficient,
        flag=flag,
        reserve_below_default=reserve_below,
        default_reserve_time_h=default_reserve_time_h,
        default_reserve_invalid=default_invalid,
    )
