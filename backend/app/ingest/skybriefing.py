"""SkyBriefing official data (spec section 7.3). Layer C — stub until dev access.

SkyBriefing publishes developer web-service interfaces (authoritative NOTAM,
GAFOR, flight-plan / schedule functions). Access is requested via
marketing@skybriefing.com. Until granted, this stays an interface returning
"unavailable" so the briefing degrades gracefully — NOTAM is marked "check
manually" rather than silently passed (spec section 9).

Do NOT build a browser-extension scraper as the primary path; only revisit if
official access is refused.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class NotamResult:
    notams: list[dict] = field(default_factory=list)
    available: bool = False
    source: str | None = None


class NotamProvider(Protocol):
    async def notams(self, icaos: list[str]) -> NotamResult: ...


class StubSkyBriefingProvider:
    """Placeholder until SkyBriefing developer access is granted (P4)."""

    async def notams(self, icaos: list[str]) -> NotamResult:
        return NotamResult(
            notams=[],
            available=False,
            source="SkyBriefing access pending (P4) — check NOTAM manually.",
        )
