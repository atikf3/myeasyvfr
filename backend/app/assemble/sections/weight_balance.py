"""Section 7: weight & balance."""

from __future__ import annotations

from ...engine import backend as engine
from ...engine import weight_balance as wb_engine
from ...engine.units import lb_to_kg
from ...models.account import AircraftProfile
from ...models.briefing import BriefingSection
from ...models.flight import FlightRequest


def _row_note(r) -> str:
    if r.arm_in is not None:
        return f"arm {r.arm_in:.1f}\" · moment {r.moment_in_lb:,.0f}"
    return "no such station on this aircraft — arm unknown"


def build_weight_balance_section(
    ac, aircraft_profile: AircraftProfile, flight: FlightRequest
) -> BriefingSection:
    wb = engine.compute_weight_balance(ac, flight.load_lb, flight.fuel_usg)
    wb_items = [
        {"label": r.name,
         "value": f"{r.weight_lb:.0f} lb ({lb_to_kg(r.weight_lb):.1f} kg)",
         "note": _row_note(r),
         **({} if r.arm_in is not None else {"flag": "NOGO"})}
        for r in wb.rows
    ]
    envelope_state = "within" if wb.within_envelope else "OUTSIDE"
    wb_items.append(
        {"label": "TOTAL",
         "value": (
             f"{wb.total_weight_lb:.0f} lb ({lb_to_kg(wb.total_weight_lb):.1f} kg)"
             f" / MTOW {wb.mtow_lb:.0f} lb ({lb_to_kg(wb.mtow_lb):.1f} kg)"
         ),
         "note": (f"CG {wb.cg_in:.2f}\" · {envelope_state} envelope"
                  if wb.cg_determined else "CG undetermined — see rows below"),
         "flag": wb.flag.value}
    )
    if wb.unknown_stations:
        names = ", ".join(wb.unknown_stations)
        valid = ", ".join(s.name for s in ac.stations)
        wb_items.append({
            "label": "Unknown station",
            "value": names,
            "flag": "NOGO",
            "note": f"Not a loading station of {ac.registration} (stations: {valid}). "
                    "Its arm is unknown, so the CG cannot be computed — fix the load entry.",
        })
    if wb.invalid_loads:
        overflow = wb_engine.NOT_FINITE_TOTAL in wb.invalid_loads
        wb_items.append({
            "label": "Invalid load",
            "value": ", ".join(wb.invalid_loads),
            "flag": "NOGO",
            "note": ("A total overflowed — totals and CG are not computed (shown as 0); fix the entries."
                     if overflow else
                     "Non-finite or negative weight — counted as 0 lb; fix the entry."),
        })
    for ov in wb.station_overloads:
        wb_items.append({"label": "Station limit", "value": ov, "flag": "NOGO"})
    return BriefingSection(
        title="Weight & Balance",
        flag=wb.flag,
        items=wb_items,
        source=" · ".join(filter(None, (
            aircraft_profile.source or f"Profile {aircraft_profile.id}",
            aircraft_profile.verification_line,
        ))),
        note=(
            None
            if aircraft_profile.verified
            else "DEMO DATA — profile not verified against the AFM. Not usable for flight."
        ),
    )
