"""Decoded weather shapes consumed by engine/minima.py (spec section 7.1).

These are the *normalised* fields the minima engine needs, mapped from whatever
provider is wired behind the WeatherProvider interface (aviationweather.gov,
CheckWX, AVWX, MeteoSwiss OGD later).
"""

from __future__ import annotations

import math
from datetime import datetime

from pydantic import BaseModel, field_validator

# Covers that form a VFR ceiling. "OVX" is aviationweather.gov's encoding of an
# obscured sky (vertical visibility); "VV" is the raw METAR group (VV002).
CEILING_COVERS = ("BKN", "OVC", "OVX", "VV")


class CloudLayer(BaseModel):
    cover: str  # FEW | SCT | BKN | OVC | OVX / VV (vertical visibility)
    base_ft_agl: int | None = None


class WeatherConditions(BaseModel):
    """The weather elements a METAR and a TAF group share, with the rules the
    minima engine reads (visibility, ceiling, wind, gust, present weather)."""

    wind_dir_deg: float | None = None
    wind_speed_kt: float | None = None
    wind_gust_kt: float | None = None
    wind_variable: bool = False  # VRB: direction variable (wind_dir_deg is None)
    visibility_km: float | None = None
    clouds: list[CloudLayer] = []
    # Did the report actually state the sky condition (cloud groups, CAVOK, NSC,
    # SKC, CLR, NCD)? Set by the decoder. False -> an empty `clouds` list means
    # "unknown", not "clear". None (legacy / hand-built) -> trust `clouds`.
    clouds_reported: bool | None = None
    phenomena: list[str] = []  # present-weather codes, e.g. ["RA", "BR"]

    @field_validator("wind_dir_deg", "wind_speed_kt", "wind_gust_kt", "visibility_km",
                     mode="after")
    @classmethod
    def _non_finite_is_missing(cls, v: float | None) -> float | None:
        # A NaN reading fails every comparison, so it used to pass the minima
        # checks as OK. NaN/inf is not a reading: treat it as missing, which
        # the minima engine reports as INCOMPLETE (verify manually).
        if v is None or not math.isfinite(v):
            return None
        return v

    @field_validator("wind_speed_kt", "wind_gust_kt", "visibility_km", mode="after")
    @classmethod
    def _negative_is_missing(cls, v: float | None) -> float | None:
        return None if v is not None and v < 0 else v

    def ceiling_ft_agl(self) -> int | None:
        """Lowest BKN/OVC base or vertical visibility — the operative VFR ceiling."""
        bases = [
            c.base_ft_agl
            for c in self.clouds
            if c.cover in CEILING_COVERS and c.base_ft_agl is not None
        ]
        return min(bases) if bases else None

    def ceiling_base_unknown(self) -> bool:
        """A BKN/OVC/VV layer was reported without a usable base height."""
        return any(
            c.cover in CEILING_COVERS and c.base_ft_agl is None for c in self.clouds
        )


class MetarDecoded(WeatherConditions):
    icao: str
    raw: str
    observed: datetime | None = None
    qnh_hpa: float | None = None
    temp_c: float | None = None
    dewpoint_c: float | None = None
    flight_category: str | None = None  # VFR | MVFR | IFR | LIFR if provider gives it
    elevation_ft: float | None = None  # reporting station elevation (provider gives metres)

    @field_validator("qnh_hpa", "temp_c", "dewpoint_c", "elevation_ft", mode="after")
    @classmethod
    def _non_finite_extra_is_missing(cls, v: float | None) -> float | None:
        return None if v is None or not math.isfinite(v) else v

    def is_empty(self) -> bool:
        """No usable observation at all (blank/garbled report)."""
        return (
            not self.raw.strip()
            and self.visibility_km is None
            and self.wind_speed_kt is None
            and not self.clouds
            and not self.phenomena
            and self.qnh_hpa is None
        )


# TAF group kinds. BASE is the opening forecast; FM replaces every element
# from its time on; BECMG changes the elements it states during its period and
# they persist afterwards; TEMPO and PROB (PROB30/PROB40, alone or with TEMPO)
# are temporary/probable deviations limited to their period.
TAF_KINDS = ("BASE", "FM", "BECMG", "TEMPO", "PROB")


class TafGroup(WeatherConditions):
    """One TAF forecast group with its validity (UTC).

    In a change group (BECMG/TEMPO/PROB) an element that is not stated is
    unchanged, so the engine skips it; in BASE/FM every element should be
    stated. ``clouds_reported`` / ``phenomena_reported`` record whether the
    group stated the sky / the weather (CAVOK, NSC, SKC, NSW count as stated).
    """

    kind: str  # one of TAF_KINDS
    probability: int | None = None  # 30 / 40 for PROB groups (incl. PROB TEMPO)
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    label: str = ""  # e.g. "TEMPO 2814/2818", "FM281500"; shown in the rows
    clouds_reported: bool | None = False
    phenomena_reported: bool = False


class TafDecoded(BaseModel):
    icao: str
    raw: str
    issued: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    # Decoded forecast groups in TAF order (BASE first). Empty = not decoded:
    # the minima engine reports the TAF as INCOMPLETE ("verify manually").
    groups: list[TafGroup] = []
