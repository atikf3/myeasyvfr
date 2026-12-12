"""Accounts & profiles (spec section 5b).

Community profiles are curated, public, read-only baselines. User accounts get
private aircraft/minima profiles and saved routes. A user may fork a community
profile and override values with their own AFM data — never mutate the community
copy in place.

Auth fields are intentionally *not* stored here in plaintext; the auth layer
(P2) owns credentials behind its own interface.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, field_validator

from .aircraft import Aircraft
from .minima_schema import validate_thresholds


class Visibility(str, Enum):
    COMMUNITY = "community"  # public, curated
    PRIVATE = "private"  # owned by one user


class AircraftProfile(BaseModel):
    id: str
    aircraft: Aircraft
    visibility: Visibility = Visibility.COMMUNITY
    owner_id: str | None = None  # null for community
    source: str | None = None  # e.g. "AFM HB-OJI, Aéroclub de Lausanne"
    forked_from: str | None = None  # community profile id if cloned
    verified: bool = False  # true only after a human checks values vs the AFM
    # Who verified it, when and against what. Only ever set for community
    # profiles, by an admin (routers/admin.py); None for file-seeded values.
    verified_by: str | None = None
    verified_at: datetime | None = None
    verified_source: str | None = None

    @property
    def verification_line(self) -> str | None:
        """"Verified by x on 2026-12-03 against ..." or None when not applicable."""
        if not (self.verified and self.verified_by):
            return None
        line = f"Verified by {self.verified_by}"
        if self.verified_at:
            line += f" on {self.verified_at.date().isoformat()}"
        if self.verified_source:
            line += f" against {self.verified_source}"
        return line

    @property
    def usable_for_flight(self) -> bool:
        """Guardrail (spec section 9): unverified profiles are demo-only."""
        return self.verified


class MinimaProfile(BaseModel):
    id: str
    name: str
    visibility: Visibility = Visibility.COMMUNITY
    owner_id: str | None = None
    thresholds: dict  # consumed by engine/minima.py

    @field_validator("thresholds")
    @classmethod
    def _strict_thresholds(cls, value: dict) -> dict:
        return validate_thresholds(value)


class User(BaseModel):
    id: str
    email: str
    # auth fields handled by the auth layer, not stored here in plaintext
