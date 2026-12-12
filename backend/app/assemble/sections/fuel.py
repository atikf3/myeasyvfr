"""Section 11: fuel plan (club fuel table, spec section 6.2)."""

from __future__ import annotations

from ...engine import backend as engine
from ...models.account import MinimaProfile
from ...models.briefing import BriefingSection, Flag
from ...models.flight import FlightRequest
from ..geo import _fuel_stop_hint


def build_fuel_section(
    flight: FlightRequest, ac, route, nav, minima_profile: MinimaProfile
) -> BriefingSection:
    # Fuel-plan overrides: each None falls back to a derived/default value, so
    # the pilot can tweak any row directly (spec section 6.2).
    plan = flight.fuel_plan
    # The reserve the profile prescribes (VFR day 30 min engine default when
    # the profile sets none). A pilot-entered reserve below it raises CAUTION.
    default_reserve_h = float(minima_profile.thresholds.get("reserve_time_h", 0.5))
    reserve_h = (
        plan.reserve_time_h if plan.reserve_time_h is not None else default_reserve_h
    )
    trip_h = plan.trip_time_h if plan.trip_time_h is not None else nav.total_time_h
    if trip_h is None:
        # Nav log not flyable (wind vs TAS) and no pilot-entered trip time:
        # there is no trip fuel to compute. Explicit NOGO, never a number.
        return BriefingSection(
            title="Fuel",
            flag=Flag.NOGO,
            items=[{
                "label": "Trip fuel",
                "value": "cannot be computed",
                "flag": Flag.NOGO.value,
                "note": "The nav log is not flyable with the entered wind/TAS — "
                        "see the Navigation log section.",
            }, {"label": "Usable fuel", "value": f"{ac.usable_fuel_usg:.1f} USG",
                "note": "from aircraft profile"}],
            source=f"Club fuel table · burn {ac.fuel_burn_gph:.1f} gph",
            note="Trip time unavailable: route not flyable as entered.",
        )
    alternate_h = plan.alternate_time_h if plan.alternate_time_h is not None else 0.0
    extra_usg = (
        plan.extra_usg if plan.extra_usg is not None else flight.extra_fuel_usg
    )
    fuel = engine.compute_fuel(
        burn_gph=ac.fuel_burn_gph,
        usable_fuel_usg=ac.usable_fuel_usg,
        trip_time_h=trip_h,
        alternate_time_h=alternate_h,
        reserve_time_h=reserve_h,
        extra_usg=extra_usg,
        default_reserve_time_h=default_reserve_h,
    )
    fuel_items = [
        {"label": r.label, "value": f"{r.usg:.1f} USG",
         "note": (f"{r.time_hhmm}" if r.time_hhmm else None)}
        for r in fuel.rows
    ]
    fuel_items.append(
        {"label": "Usable fuel", "value": f"{fuel.usable_fuel_usg:.1f} USG",
         "note": "from aircraft profile", "flag": fuel.flag.value}
    )
    if fuel.invalid_inputs:
        fuel_items.append({
            "label": "Invalid fuel inputs",
            "value": ", ".join(fuel.invalid_inputs),
            "flag": Flag.NOGO.value,
            "note": "Non-finite or negative value — fuel plan not computed.",
        })
    if fuel.default_reserve_invalid:
        fuel_items.append({
            "label": "Invalid default reserve",
            "value": "default_reserve_time_h",
            "flag": Flag.CAUTION.value,
            "note": "The minima profile's default reserve is not a finite, "
                    "non-negative time — it cannot be checked. Confirm the "
                    "reserve is adequate and fix the profile.",
        })
    if fuel.reserve_below_default:
        fuel_items.append({
            "label": "Reserve below default",
            "value": f"{reserve_h * 60:.0f} min entered",
            "threshold": f"≥ {default_reserve_h * 60:.0f} min (minima profile reserve)",
            "flag": Flag.CAUTION.value,
            "note": "Pilot-entered reserve is below the profile's reserve "
                    "(VFR day final reserve is normally 30 min). Confirm it is intended "
                    "and legal for this flight.",
        })
    if not fuel.sufficient and not fuel.invalid_inputs:
        # Explainable NOGO row: show value, threshold, flag, and action.
        overage = fuel.block_usg - fuel.usable_fuel_usg
        stop_hint = _fuel_stop_hint(route)
        fuel_items.append({
            "label": "⛽ Range exceeded",
            "value": (
                f"Block {fuel.block_usg:.1f} USG > usable {fuel.usable_fuel_usg:.1f} USG "
                f"(+{overage:.1f} USG over limit)"
            ),
            "threshold": f"≤ {fuel.usable_fuel_usg:.1f} USG",
            "flag": Flag.NOGO.value,
            "note": stop_hint or "Route exceeds aircraft range — plan a fuel stop.",
        })
    if fuel.sufficient:
        section_note = None
    elif fuel.invalid_inputs:
        section_note = "Fuel inputs invalid — fuel plan not computed."
    else:
        section_note = "Block fuel exceeds usable fuel — plan a fuel stop."
    return BriefingSection(
        title="Fuel",
        flag=fuel.flag,
        items=fuel_items,
        source=f"Club fuel table · burn {ac.fuel_burn_gph:.1f} gph · reserve {reserve_h*60:.0f} min",
        note=section_note,
    )
