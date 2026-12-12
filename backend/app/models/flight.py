"""Flight request shapes (spec section 5).

Mag-var convention (documented once, tested in test_navlog.py):
    WEST is POSITIVE, EAST is NEGATIVE.
    magnetic_heading = true_heading + mag_var_deg
Switzerland is ~2-3° E, so mag_var_deg is a small negative number here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .aircraft import Aircraft, stringify_non_finite
from .minima_schema import validate_thresholds

# Every float in a flight request must be finite: a JSON NaN/Infinity literal
# is a 422, never a 500 or a silently-propagated NaN (safety fix v0.17.2).
_FINITE = ConfigDict(allow_inf_nan=False)

MAX_LEGS = 100
MAX_LOAD_ENTRIES = 32
MAX_MINIMA_OVERRIDES = 64

NonNegFloat = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]


class Leg(BaseModel):
    model_config = _FINITE

    from_wp: str
    to_wp: str
    true_course_deg: float = Field(ge=0, le=360)
    distance_nm: float = Field(gt=0)
    # Waypoint coordinates, populated by EFB import; None for manually-typed legs.
    from_lat: Latitude | None = None
    from_lon: Longitude | None = None
    to_lat: Latitude | None = None
    to_lon: Longitude | None = None


class RadioFrequency(BaseModel):
    """A radio frequency tied to a part of the route or an airspace crossing.

    The pilot lists the frequencies the flight will use, in the order they'll be
    needed: aerodrome ATIS/GND/TWR, enroute FIS, and the controlling unit for any
    airspace that must be crossed with a clearance (e.g. "Bern TMA", "Payerne
    CTR"). ``note`` carries the clearance / call-up reminder, and ``leg`` says
    where on the route it applies. These are surfaced in the briefing's Radio
    section; frequencies change via AIP/VAC, so they are always shown with a
    "verify" provenance and never feed the GO/NO-GO decision.
    """

    name: str  # "Bern Tower", "Payerne CTR", "Geneva Information"
    frequency_mhz: str  # string preserves 8.33 spacing + trailing zeros ("118.275")
    kind: str = "OTHER"  # ATIS|GND|TWR|APP|DEP|INFO|FIS|CTR|TMA|EMERGENCY|OTHER
    note: str | None = None  # clearance / usage reminder
    leg: str | None = None  # where it applies: "LSGS arrival", "enroute", "Bern TMA"


class Route(BaseModel):
    model_config = _FINITE

    departure: str  # ICAO, e.g. "LSGL"
    destination: str
    alternate: str | None = None  # e.g. "LSGG"
    legs: list[Leg] = Field(min_length=1, max_length=MAX_LEGS)
    cruise_tas_kt: float = Field(gt=0)
    cruise_altitude_ft: float = Field(ge=-2000, le=60000)
    wind_dir_deg: float = Field(ge=0, le=360)
    wind_speed_kt: float = Field(ge=0)
    # WEST positive / EAST negative (see module docstring)
    mag_var_deg: float = Field(default=0.0, ge=-180, le=180)
    # Radio frequencies for the flight: aerodrome, enroute FIS, and airspace
    # crossings/clearances (e.g. Bern TMA, Payerne CTR). Optional, user-entered.
    frequencies: list[RadioFrequency] = Field(default_factory=list)

    def icaos(self) -> list[str]:
        """Distinct ICAO stations relevant to the flight, for weather lookup."""
        out: list[str] = []
        for code in (self.departure, self.destination, self.alternate):
            if code and code not in out:
                out.append(code)
        return out


class FuelPlan(BaseModel):
    """User-overridable fuel-table inputs (spec section 6.2).

    Any field left None falls back to a derived/default value in the assembler:
      - trip_time_h    -> total enroute time from the nav log
      - reserve_time_h -> the minima profile's reserve (VFR day 30 min default)
      - alternate_time_h, extra_usg -> 0
    This lets a pilot tweak each row of the fuel plan directly instead of
    accepting only the computed numbers.
    """

    model_config = _FINITE

    trip_time_h: float | None = Field(default=None, ge=0)
    alternate_time_h: float | None = Field(default=None, ge=0)
    reserve_time_h: float | None = Field(default=None, ge=0)
    extra_usg: float | None = Field(default=None, ge=0)


class FlightRequest(BaseModel):
    model_config = _FINITE

    etd_local: datetime
    use_utc: bool = False
    route: Route
    aircraft_profile_id: str
    # Inline, user-edited aircraft figures. When present these override the
    # stored profile (a "customize this aircraft" copy). Always treated as
    # unverified/demo data — never silently promoted to flight-usable.
    aircraft_override: Aircraft | None = None
    # Station name -> lb. Finite, >= 0; keys checked against the aircraft's
    # stations when the aircraft is known here (aircraft_override) and always
    # guarded by the W&B engine (unknown station -> NOGO).
    load_lb: dict[str, NonNegFloat] = Field(default_factory=dict,
                                            max_length=MAX_LOAD_ENTRIES)
    fuel_usg: float = Field(ge=0)
    minima_profile_id: str = "student"
    # Per-key threshold overrides. Any key present here replaces the same key
    # in the selected minima profile; absent keys use the profile default.
    # Same "unverified copy" semantics as aircraft_override.
    minima_override: dict[str, NonNegFloat] | None = Field(
        default=None, max_length=MAX_MINIMA_OVERRIDES)

    @field_validator("minima_override", mode="before")
    @classmethod
    def _strict_minima_override(cls, value):
        # Before pydantic's lax float coercion (which would take true as 1 and
        # "5" as 5): same strict rules as every other threshold boundary.
        if value is not None:
            validate_thresholds(value)
        return value
    # Pilot attestation "NOTAM checked on SkyBriefing", timezone-aware UTC.
    # Only used when the tool could not retrieve NOTAMs itself: if set, not
    # older than 6 h and not in the future (beyond 5 min clock skew), the NOTAM
    # section reads INFO ("checked manually") instead of INCOMPLETE. Ignored
    # when a provider returned NOTAMs. It never makes the section "available".
    notam_confirmed_at: datetime | None = None
    extra_fuel_usg: float = Field(default=0.0, ge=0)  # legacy; prefer fuel_plan.extra_usg
    fuel_plan: FuelPlan = Field(default_factory=FuelPlan)

    @model_validator(mode="before")
    @classmethod
    def _no_raw_nan(cls, data):
        return stringify_non_finite(data)

    @model_validator(mode="after")
    def _loads_match_override_stations(self):
        """With an inline aircraft, a weighted load on a station it does not
        have (e.g. the typo "bagage") is a 422, not a load at an invented arm.
        Zero-weight leftovers (e.g. after switching aircraft) are harmless."""
        if self.aircraft_override is not None:
            names = {s.name for s in self.aircraft_override.stations}
            unknown = sorted(k for k, v in self.load_lb.items() if k not in names and v > 0)
            if unknown:
                raise ValueError(
                    f"load_lb has unknown station(s) {unknown}; "
                    f"aircraft stations are {sorted(names)}"
                )
        return self
