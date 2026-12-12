"""Curated per-step resource links (spec section 5c)."""

from __future__ import annotations

from ..config_loader import load_resource_links
from ..models.briefing import ResourceLink

# Fallback map centre when the departure aerodrome has no known coordinates
# (roughly central Switzerland) — keeps templated chart/webcam links usable.
_CH_CENTRE = (46.8, 8.2)


def _is_placeholder_url(url: str | None) -> bool:
    """True for config URLs not yet filled in ("CONFIRM: ..." convention)."""
    return not url or url.strip().upper().startswith("CONFIRM")


def _links(section_key: str, centre: tuple[float, float] = _CH_CENTRE) -> list[ResourceLink]:
    """Resource links for a section, with `{lat}`/`{lon}` placeholders in URLs
    substituted to the flight's map centre (the departure aerodrome) so chart
    and webcam deep-links open on the right area.

    "CONFIRM:" placeholder URLs are skipped: they would render as broken links.
    The YAML keeps them as a to-do list for the club."""
    lat, lon = centre
    out: list[ResourceLink] = []
    for link in load_resource_links().get(section_key, []):
        if _is_placeholder_url(link.url):
            continue
        if "{lat}" in link.url or "{lon}" in link.url:
            link = link.model_copy(
                update={"url": link.url.format(lat=f"{lat:.3f}", lon=f"{lon:.3f}")}
            )
        out.append(link)
    return out
