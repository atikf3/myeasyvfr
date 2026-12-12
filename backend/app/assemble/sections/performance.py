"""Section 8: performance (density altitude, AFM-table distances)."""

from __future__ import annotations

from ...engine import backend as engine
from ...models.briefing import BriefingSection, Flag, worst

_NOT_COMPUTED = "not computed"


def _density_altitude_item(
    icao: str, role: str, m, conditions: dict[str, tuple[float, float]]
) -> dict:
    """One density-altitude row; records (pressure alt, OAT) in ``conditions``."""
    label = f"{icao} ({role}) density altitude"
    if not (m and None not in (m.elevation_ft, m.qnh_hpa, m.temp_c)):
        return {"label": label, "value": _NOT_COMPUTED,
                "note": "no METAR with elevation, QNH and OAT"}
    pa = engine.pressure_altitude_ft(m.elevation_ft, m.qnh_hpa)
    da = None if pa is None else engine.density_altitude_ft(pa, m.temp_c)
    isa_t = None if pa is None else engine.isa_temp_c(pa)
    # The engine returns None outside the ISA formula's real, finite domain.
    if pa is None or da is None or isa_t is None:
        return {"label": label, "value": _NOT_COMPUTED,
                "note": "METAR elevation/QNH/OAT out of range for the ISA model"}
    isa_dev = m.temp_c - isa_t
    conditions[icao] = (pa, m.temp_c)
    return {
        "label": label, "value": f"{da:,.0f} ft",
        "note": f"pressure alt {pa:,.0f} ft · OAT {m.temp_c:.0f} °C "
                f"(ISA {round(isa_dev):+d}) · elevation {m.elevation_ft:,.0f} ft (METAR station)",
    }


_VERIFY = "Verify manually against the AFM."


def _incomplete_row(label: str, value: str, note: str) -> tuple[dict, Flag]:
    return ({"label": label, "value": value, "flag": Flag.INCOMPLETE.value, "note": note},
            Flag.INCOMPLETE)


def _weight_note(table, weight_lb: float | None) -> str:
    """How the table weight relates to the actual weight (table is at/above it)."""
    if weight_lb is not None and weight_lb < table.weight_lb:
        return (f"AFM table at {table.weight_lb:,.0f} lb (actual {weight_lb:,.0f} lb; "
                "table weight is above it: conservative)")
    return f"AFM table at {table.weight_lb:,.0f} lb"


def _distance_item(
    icao: str, what: str, table, conditions: dict[str, tuple[float, float]],
    weight_lb: float | None = None,
) -> tuple[dict, Flag | None]:
    """One take-off/landing distance row plus the flag it contributes (if any).

    Not computable (no table, no conditions, weight beyond the table) is
    INCOMPLETE, never INFO. The table is the entry at or above the actual
    weight (conservative); a weight above the table's is INCOMPLETE.
    """
    label = f"{what} dist. 50 ft, {icao}"
    if table is None:
        return _incomplete_row(label, "no AFM table in profile", _VERIFY)
    if icao not in conditions:
        return _incomplete_row(label, _NOT_COMPUTED,
                               "Needs pressure altitude and OAT from this aerodrome's METAR. "
                               + _VERIFY)
    if weight_lb is not None and weight_lb > table.weight_lb:
        return _incomplete_row(label, "weight beyond AFM table",
                               f"Weight {weight_lb:,.0f} lb is above the table's "
                               f"{table.weight_lb:,.0f} lb ({table.source}). " + _VERIFY)
    pa, oat = conditions[icao]
    dist = engine.table_lookup(table.pressure_altitudes_ft, table.temperatures_c,
                               table.distances_m, pa, oat)
    if dist is None:
        return ({"label": label, "value": "outside AFM table", "flag": Flag.CAUTION.value,
                 "note": f"pressure alt {pa:,.0f} ft / OAT {oat:.0f} °C is outside the "
                         f"table — compute manually ({table.source})"},
                Flag.CAUTION)
    return ({"label": label, "value": f"{dist:,.0f} m",
             "note": f"{_weight_note(table, weight_lb)} ({table.source}); "
                     "no wind, slope or surface corrections applied — check the AFM"},
            None)


def _performance_section(ac, aircraft_profile, route, metars, roles,
                         takeoff_weight_lb: float | None = None) -> BriefingSection:
    """Density altitude per aerodrome + AFM-table distances (spec section 1).

    Density altitude needs the aerodrome's own METAR (station elevation, QNH,
    OAT); aerodromes without one say so. Take-off/landing distances come only
    from AFM tables digitised into the aircraft profile, interpolated, never
    extrapolated. Without a table the row says so instead of estimating.
    Distances that cannot be computed are INCOMPLETE (verify manually); a
    lookup outside the AFM table raises CAUTION. ``takeoff_weight_lb`` (also
    used for landing: conservative) selects the table at or above it.
    """
    by_icao = {m.icao: m for m in metars}
    conditions: dict[str, tuple[float, float]] = {}  # icao -> (pressure alt, OAT)
    items: list[dict] = [
        _density_altitude_item(icao, role, by_icao.get(icao), conditions)
        for icao, role in roles.items()
    ]

    tables = ac.performance
    flags: list[Flag] = []
    for icao, attr, what in ((route.departure, "takeoff_distance_50ft", "Take-off"),
                             (route.destination, "landing_distance_50ft", "Landing")):
        table = getattr(tables, attr, None) if tables else None
        item, flag = _distance_item(icao, what, table, conditions, takeoff_weight_lb)
        items.append(item)
        if flag is not None:
            flags.append(flag)

    has_tables = bool(tables and (tables.takeoff_distance_50ft or tables.landing_distance_50ft))
    return BriefingSection(
        title="Performance",
        flag=worst(flags),
        items=items,
        source="ISA from METAR elevation/QNH/OAT (dry air) · "
               + (f"AFM tables: {aircraft_profile.source or 'aircraft profile'}"
                  if has_tables else "no AFM performance tables in this profile"),
        available=bool(conditions),
        note=None if conditions else "No aerodrome weather to work from — use the AFM charts.",
    )
