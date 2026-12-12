"""Shape of a club configuration document (config/club/<ICAO>.yaml).

The Route briefing section reads these as loose dicts; this model is what the
admin editor validates against, so a typo'd key or phase can't silently make a
procedure disappear from the briefing. Unknown keys inside entries are allowed
(notes, free text) but unknown top-level keys are rejected.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class ClubInfo(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str
    icao_home: str


class SectorProcedure(BaseModel):
    model_config = ConfigDict(extra="allow")
    phase: Literal["departure", "arrival", "special"]
    label: str
    description: str | None = None
    note: str | None = None


class ChecklistItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    item: str
    url: str = ""
    note: str | None = None
    kind: str | None = None


class ClubConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    club: ClubInfo
    sector_procedures: list[SectorProcedure] | None = None
    checklist: list[ChecklistItem] | None = None
    # Accepted for older files; frequencies live in resources/ch_frequencies.yaml.
    frequencies: list | dict | None = None
    nearby_aerodromes: list | dict | None = None
