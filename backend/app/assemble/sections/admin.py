"""Sections 9-10: documents checklist and flight announcement (manual actions)."""

from __future__ import annotations

from ...models.briefing import BriefingSection, Flag
from ..links import _links


def build_documents_section(centre: tuple[float, float]) -> BriefingSection:
    return BriefingSection(
        title="Documents",
        flag=Flag.INFO,
        items=[
            {"label": "Pilot", "value": "Licence, medical, logbook current", "checkable": True},
            {"label": "Aircraft", "value": "CofA, ARC, insurance, W&B, radio licence", "checkable": True},
            {"label": "Charts", "value": "Current VAC / VFR charts onboard", "checkable": True},
        ],
        resources=_links("aerodromes", centre),
        source="Pre-flight checklist",
    )


def build_announcement_section() -> BriefingSection:
    return BriefingSection(
        title="Flight announcement",
        flag=Flag.INFO,
        items=[
            {"label": "Annonce de vol", "value": "Aerogest", "checkable": True},
            {"label": "Avis de vol", "value": "Lausanne (La Blécherette)", "checkable": True},
            {"label": "Flight plan", "value": "File if required (SkyBriefing)", "checkable": True},
        ],
        resources=_links("admin"),
        source="Manual actions — links provided",
    )
