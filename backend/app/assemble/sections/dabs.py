"""Section 4: DABS airspace restrictions with track-proximity flags."""

from __future__ import annotations

from ...ingest.dabs import (
    CH_AERODROMES,
    TRACK_PROXIMITY_NM,
    DabsResult,
    _haversine_nm,
    min_dist_to_track,
)
from ...models.briefing import BriefingSection, Flag, worst
from ..constants import UNAVAILABLE_SOURCE_FLAG
from ..geo import _foreign_idents
from ..links import _links
from ..sources import _dabs_source


def _track_segments(route) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Great-circle segments from the route's EFB-imported legs (those with lat/lon).

    Manual legs have no coordinates and are skipped (the section states this
    limitation explicitly; see ``_basis_note``).
    """
    return [
        ((leg.from_lat, leg.from_lon), (leg.to_lat, leg.to_lon))
        for leg in route.legs
        if (
            leg.from_lat is not None and leg.from_lon is not None
            and leg.to_lat is not None and leg.to_lon is not None
        )
    ]


def _area_distance_nm(center, track_segments, route_points) -> float | None:
    """Distance from an area's centre to the nearest known part of the route:
    the track where legs carry coordinates, plus the dep/dest/alternate
    aerodromes (the only geometry a manual route has)."""
    dists: list[float] = []
    if track_segments:
        d = min_dist_to_track(center, track_segments)
        if d is not None:
            dists.append(d)
    dists.extend(_haversine_nm(center, p) for p in route_points)
    return min(dists) if dists else None


def _route_points(route) -> list[tuple[float, float]]:
    return [CH_AERODROMES[ic] for ic in route.icaos() if ic in CH_AERODROMES]


def _basis_note(route) -> str | None:
    """Explicit statement of what the proximity check could not cover."""
    legs = list(route.legs)
    with_coords = len(_track_segments(route))
    if legs and with_coords == len(legs):
        return None
    if not _route_points(route) and not with_coords:
        return ("Route has no coordinates and its aerodromes are not in the built-in "
                "list: DABS proximity could NOT be checked. Check every area on the "
                "DABS chart.")
    scope = "the track" if with_coords else "the route"
    return (f"Route legs without coordinates (manual entry): proximity checked only "
            f"at departure/destination/alternate aerodromes, not along {scope}. "
            "Check the DABS chart against your full track.")


def _near_distances(route, dabs: DabsResult) -> dict[str, float]:
    """Per-area proximity: area_id -> distance_nm for areas whose edge is closer than
    TRACK_PROXIMITY_NM to the planned track (or aerodrome points as a fallback).
    """
    if not dabs.available:
        return {}
    track_segments = _track_segments(route)
    # Aerodrome reference points (dep/dest/alternate): used as a fallback when
    # the route has no leg coordinates (manual entry) so we still surface areas
    # near the endpoints.  When the full track is available, it supersedes these.
    route_points = [
        CH_AERODROMES[ic] for ic in route.icaos() if ic in CH_AERODROMES
    ]
    near_dist: dict[str, float] = {}
    for a in dabs.areas:
        if a.center is None:
            continue
        dist = _area_distance_nm(a.center, track_segments, route_points)
        if dist is None:
            continue
        # Distance to the area's edge, not its centre: a large area whose centre
        # is far away can still cover the track.
        edge = max(0.0, dist - (a.radius_nm or 0.0))
        if edge <= TRACK_PROXIMITY_NM:
            near_dist[a.area] = edge
    return near_dist


def _area_item(a, dist: float | None) -> dict:
    is_near = dist is not None
    if a.center is None and not is_near:
        # No centre point published: proximity cannot be computed, so this is a
        # manual check, not "far away".
        return {
            "label": "? " + a.area,
            "value": f"{a.validity_utc}Z · {a.lower_limit}–{a.upper_limit}",
            "note": ("No centre point published — proximity NOT checked, verify on "
                     "DABS chart. " + a.remarks)[:200],
            "flag": Flag.INCOMPLETE.value,
        }
    radius = f" · r {a.radius_nm:.1f} NM" if a.radius_nm is not None else ""
    if is_near:
        prox_note = (
            f"edge {dist:.1f} nm from route (<= {TRACK_PROXIMITY_NM:.0f} nm) "
            "— verify on DABS chart. "
        )
    else:
        prox_note = ""
    return {
        "label": ("⚠ " if is_near else "") + a.area,
        "value": f"{a.validity_utc}Z · {a.lower_limit}–{a.upper_limit}{radius}",
        "note": (prox_note + a.remarks)[:200],
        "flag": Flag.CAUTION.value if is_near else None,
    }


def _dabs_flag_and_items(
    dabs: DabsResult, near_dist: dict[str, float]
) -> tuple[Flag, list[dict]]:
    if not dabs.available:
        return UNAVAILABLE_SOURCE_FLAG, [{
            "label": "DABS", "value": "not retrieved",
            "note": "Check the DABS chart manually.",
            "flag": UNAVAILABLE_SOURCE_FLAG.value,
        }]
    if not dabs.areas:
        # The parser never returns "available" with zero rows for a real
        # bulletin; an empty result that claims availability is still honest.
        return Flag.OK, [{
            "label": "DABS", "value": "no active areas published",
            "note": "Confirm on the DABS chart.",
        }]
    # Active areas near the route raise a CAUTION (pilot eyeballs the chart);
    # areas without a centre point cannot be checked (INCOMPLETE); areas
    # elsewhere are listed for awareness without driving the verdict.
    items = [_area_item(a, near_dist.get(a.area)) for a in dabs.areas]
    flags = [Flag.CAUTION] if near_dist else [Flag.INFO]
    if any(a.center is None for a in dabs.areas):
        flags.append(Flag.INCOMPLETE)
    if dabs.unparsed_count:
        flags.append(Flag.INCOMPLETE)
        items.insert(0, {
            "label": "⚠ Unparsed DABS records",
            "value": f"{dabs.unparsed_count} record(s)",
            "note": "Some bulletin records could not be read — check the DABS chart.",
            "flag": Flag.INCOMPLETE.value,
        })
    return worst(flags), items


def build_dabs_section(route, dabs: DabsResult) -> BriefingSection:
    near_dist = _near_distances(route, dabs)

    # DABS is a Switzerland-only data source. Any route point outside CH (e.g. an
    # Italian "LI..." or French "LF..." aerodrome) is not covered, so the section
    # must not silently read OK — raise a CAUTION and name the foreign idents.
    foreign = _foreign_idents(route)
    dabs_flag, dabs_items = _dabs_flag_and_items(dabs, near_dist)
    coverage_note: str | None = None
    if foreign:
        # Out of coverage = not checked: at least INCOMPLETE; a real finding
        # (e.g. an active area near the track, CAUTION) still wins.
        dabs_flag = worst([dabs_flag, Flag.INCOMPLETE])
        coverage_note = (
            "Route segment(s) outside Swiss DABS coverage "
            f"({', '.join(foreign)}) — verify foreign airspace/NOTAM manually."
        )
        dabs_items.insert(0, {
            "label": "⚠ Out of DABS coverage",
            "value": ", ".join(foreign),
            "note": coverage_note,
            "flag": Flag.INCOMPLETE.value,
        })
    basis = _basis_note(route) if dabs.available and dabs.areas else None
    if basis:
        # Stated limitation (INFO) when aerodrome points still give a partial
        # check; INCOMPLETE only when there is no geometry at all to check with.
        no_geometry = not _route_points(route) and not _track_segments(route)
        flag = Flag.INCOMPLETE if no_geometry else Flag.INFO
        dabs_flag = worst([dabs_flag, flag])
        dabs_items.insert(0, {
            "label": "Proximity check limited",
            "value": "manual route",
            "note": basis,
            "flag": flag.value,
        })
        coverage_note = f"{coverage_note} {basis}" if coverage_note else basis
    return BriefingSection(
        title="DABS (airspace restrictions)",
        flag=dabs_flag,
        items=dabs_items,
        resources=_links("airspace"),
        source=_dabs_source(dabs),
        available=dabs.available,
        note=(
            coverage_note if dabs.available
            else "Eyeball active areas against your route on the DABS chart."
        ),
    )
