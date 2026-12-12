"""Briefing output shapes (spec section 5).

A Briefing is an ordered list of sections following the club pre-flight
protocol. Each section is explainable: rows carry label/value/threshold/flag,
plus provenance (`source`) and an `available` flag so an unavailable data
source renders a clear "verify manually" state instead of being silently
passed (spec section 9, guardrails).
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, model_validator


class Flag(str, Enum):
    """Verdict flags, least to most severe: INFO < OK < INCOMPLETE < CAUTION < NOGO.

    INCOMPLETE (a deliberate addition to the spec's four flags, v0.13.0) means
    "could not be checked": a decision-relevant source was unavailable, or the
    route left its coverage. It ranks above OK, so a briefing with gaps never
    reads GO, and below CAUTION/NOGO, so a real finding always wins. It keeps
    CAUTION meaning "something in the data is concerning".
    """

    OK = "OK"
    INCOMPLETE = "INCOMPLETE"
    CAUTION = "CAUTION"
    NOGO = "NOGO"
    INFO = "INFO"

    @property
    def severity(self) -> int:
        return {
            Flag.INFO: 0,
            Flag.OK: 1,
            Flag.INCOMPLETE: 2,
            Flag.CAUTION: 3,
            Flag.NOGO: 4,
        }[self]


def worst(flags: list[Flag]) -> Flag:
    """Overall = worst flag across rows; INFO never wins over a real verdict."""
    real = [f for f in flags if f != Flag.INFO]
    if not real:
        return Flag.INFO
    return max(real, key=lambda f: f.severity)


class ResourceLink(BaseModel):
    label: str  # "LLSIGWX", "Wind/temp aloft", "GAFOR", "LSGL webcam"
    url: str
    kind: str  # "chart" | "webcam" | "official" | "tool"


class SectionTable(BaseModel):
    """A real column table, for sections whose rows are uniform (e.g. nav log).

    Cells are pre-formatted strings. The section's `items` carry the same
    content as label/value rows for clients that don't render tables.
    """

    columns: list[str]
    units: list[str] | None = None  # second header line, e.g. "°T", "kt"
    rows: list[list[str]]
    footer: list[str] | None = None  # totals row

    @model_validator(mode="after")
    def _rows_match_columns(self):
        width = len(self.columns)
        for row in [*self.rows, *([self.units] if self.units else []),
                    *([self.footer] if self.footer else [])]:
            if len(row) != width:
                raise ValueError(f"every table row needs {width} cells")
        return self


class BriefingSection(BaseModel):
    title: str
    flag: Flag
    items: list[dict] = []  # label/value/note/threshold/flag rows
    resources: list[ResourceLink] = []
    source: str | None = None  # provenance + timestamp string
    available: bool = True  # false -> "verify manually" state
    note: str | None = None
    table: SectionTable | None = None  # rendered instead of items when present


class Briefing(BaseModel):
    flight: dict  # echo of the FlightRequest (kept loose for the renderer)
    aircraft_label: str
    sections: list[BriefingSection]  # ordered per protocol
    overall: Flag
    generated_at: datetime
    disclaimer: str
    demo_data: bool = False  # true if any unverified profile feeds the briefing
