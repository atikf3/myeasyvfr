"""Sections 6 and 6b: route briefing (club procedures) and radio frequencies."""

from __future__ import annotations

from ...config_loader import load_club_config, load_frequency_reference
from ...models.briefing import BriefingSection, Flag, ResourceLink
from ...models.flight import FlightRequest, RadioFrequency
from ..links import _is_placeholder_url, _links

# Which club procedure phases matter at each end of the flight.
_PHASES_AT = {"dep": {"departure", "special"}, "dest": {"arrival", "special"}}


def _freq_item(f: RadioFrequency) -> dict:
    """Render one frequency row: name -> MHz, with kind/leg/clearance in the note."""
    kind = f.kind if f.kind and f.kind != "OTHER" else None
    note = " · ".join(p for p in (kind, f.leg, f.note) if p)
    return {"label": f.name, "value": f.frequency_mhz, "note": note or None}


def _procedure_items(icao: str, club: dict, club_name: str, roles: set[str]) -> list[dict]:
    """Club procedure rows for one aerodrome (or a single "not on file" row)."""
    phases = set().union(*(_PHASES_AT[r] for r in roles))
    procedures = [p for p in club.get("sector_procedures") or []
                  if str(p.get("phase", "")).lower() in phases]
    if not procedures:
        return [{
            "label": f"Club procedures ({icao})",
            "value": "not on file",
            "note": f"{club_name} has not supplied {icao} procedures yet — "
                    "brief from the current VAC.",
        }]
    rows: list[dict] = []
    for proc in procedures:
        phase = str(proc.get("phase", "")).capitalize()
        rows.append({
            "label": f"{icao} {phase.lower()}: {proc.get('label', '')}".strip(": "),
            "value": " ".join(str(proc.get("description", "")).split()),
            "note": proc.get("note"),
        })
    return rows


def _add_checklist(
    club: dict, seen: set[str], items: list[dict], resources: list[ResourceLink]
) -> None:
    """Checklist entries: real URLs become resource links, placeholders become rows."""
    for entry in club.get("checklist") or []:
        label, url = entry.get("item", ""), entry.get("url", "")
        if label in seen:
            continue
        seen.add(label)
        if _is_placeholder_url(url):
            items.append({"label": label, "value": "link not yet configured",
                          "note": entry.get("note")})
        else:
            resources.append(ResourceLink(label=label, url=url,
                                          kind=entry.get("kind", "official")))


def _route_briefing_section(route, centre: tuple[float, float]) -> BriefingSection:
    """Route briefing section with club procedures for the route's aerodromes (P5).

    Looks up config/club/{ICAO}.yaml for the departure and the destination, so a
    flight back into a club's home aerodrome gets its procedures too. Departure
    and special procedures show for the departure aerodrome, arrival and special
    ones for the destination (all of them for a local flight). If a club has
    supplied none, a single row says so rather than leaving the pilot to assume
    there are none. Checklist entries with a real URL become resource links;
    "CONFIRM:" placeholders render as "link not yet configured". Informational
    only — never feeds the verdict.
    """
    items: list[dict] = [
        {"label": "Departure", "value": route.departure},
        {"label": "Destination", "value": route.destination},
        {"label": "Alternate", "value": route.alternate or "—"},
        {"label": "Cruise", "value": f"{route.cruise_altitude_ft:.0f} ft · {route.cruise_tas_kt:.0f} kt TAS"},
    ]
    resources = _links("aerodromes", centre)
    clubs_used: list[str] = []
    seen_checklist: set[str] = set()

    ends: dict[str, set[str]] = {}
    for icao, role in ((route.departure, "dep"), (route.destination, "dest")):
        ends.setdefault(icao, set()).add(role)

    for icao, roles in ends.items():
        club = load_club_config(icao)
        if not club:
            continue
        club_name = (club.get("club") or {}).get("name", icao)
        if club_name not in clubs_used:
            clubs_used.append(club_name)
        items.extend(_procedure_items(icao, club, club_name, roles))
        _add_checklist(club, seen_checklist, items, resources)

    source = "Route summary"
    if clubs_used:
        source += " · " + ", ".join(clubs_used) + " club config"

    return BriefingSection(
        title="Route briefing",
        flag=Flag.INFO,
        items=items,
        resources=resources,
        source=f"{source} · verify against current documentation before flight",
    )


def _radio_section(flight: FlightRequest) -> BriefingSection:
    """Radio frequencies for the flight (spec section 5c).

    Lists the pilot's own frequencies (aerodrome, enroute FIS, airspace
    crossings/clearances such as Bern TMA or Payerne CTR). If the pilot listed
    none, falls back to seeded suggestions for the route's aerodromes. The
    international guard frequency is always appended. Frequencies change via
    AIP/VAC, so the section is informational only and carries a verify note;
    it never feeds the GO/NO-GO verdict.
    """
    ref = load_frequency_reference()
    route = flight.route

    user_freqs = list(route.frequencies)
    items: list[dict]
    used_suggestions = False
    if user_freqs:
        items = [_freq_item(f) for f in user_freqs]
    else:
        # No pilot-entered frequencies: surface seeded suggestions for the
        # departure/destination/alternate aerodromes (clearly marked).
        suggestions: list[dict] = []
        for icao in route.icaos():
            for f in ref["aerodromes"].get(icao, []):
                suggestions.append(_freq_item(f))
        used_suggestions = bool(suggestions)
        items = suggestions or [
            {"label": "Frequencies", "value": "none entered",
             "note": "Add aerodrome, enroute FIS and airspace-crossing frequencies "
                     "(e.g. Bern TMA, Payerne CTR) on the flight form."}
        ]

    # Always append the international guard frequency.
    items += [_freq_item(f) for f in ref["emergency"]]

    has_placeholder = any("CONFIRM" in str(i.get("value", "")) for i in items)
    if used_suggestions:
        verify = "suggestions for your aerodromes — verify against the current VAC"
    elif has_placeholder:
        verify = "some frequencies are placeholders — fill from the current VAC/AIP"
    else:
        verify = "verify all frequencies against the current VAC / AIP before flight"

    return BriefingSection(
        title="Radio & frequencies",
        flag=Flag.INFO,
        items=items,
        # section.note only renders on unavailable sections, so the verify
        # reminder rides on source (always shown) instead.
        source=f"Pilot-entered + club frequency reference · {verify}",
    )
