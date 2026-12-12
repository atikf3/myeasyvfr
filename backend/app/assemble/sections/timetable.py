"""Sections 1-2: timetable and navigation log (both derived from the nav log)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ...engine import backend as engine
from ...engine.daylight import SunTimes, sun_times
from ...ingest.dabs import CH_AERODROMES
from ...models.briefing import BriefingSection, Flag, SectionTable, worst
from ...models.flight import FlightRequest
from ..sources import _fmt_time

LOCAL_TZ = ZoneInfo("Europe/Zurich")  # etd_local is Swiss local time unless use_utc
DEFAULT_RESERVE_H = 0.5
CAUTION_MARGIN = timedelta(minutes=30)


def _route_string(flight: FlightRequest) -> str:
    r = flight.route
    wps = [r.departure] + [leg.to_wp for leg in r.legs]
    return " → ".join(wps)


NOT_FLYABLE = "—"  # rendered in place of any number of an infeasible leg/total


def _num(value: float | None, fmt: str) -> str:
    return NOT_FLYABLE if value is None else format(value, fmt)


def _infeasible_note(nav) -> str:
    bad = nav.infeasible_legs
    if not bad:
        return "Route totals are not finite — check distances, wind and TAS."
    names = ", ".join(f"{leg.from_wp} → {leg.to_wp}" for leg in bad)
    return (f"Route not flyable with the entered wind/TAS ({names}): "
            f"{bad[0].infeasible_reason}. Check wind and TAS.")


def _navlog_table(nav) -> SectionTable:
    """Per-leg nav log as a column table (spec section 6.3): TC, WCA, TH, MH, GS,
    distance, ETE, fuel, plus totals. Headings use three digits, as flown.
    Infeasible legs show "—" for every derived figure."""
    def hdg(deg: float | None) -> str:
        return NOT_FLYABLE if deg is None else f"{round(deg) % 360:03d}"

    rows = [
        [f"{leg.from_wp} → {leg.to_wp}", hdg(leg.true_course_deg),
         NOT_FLYABLE if leg.wca_deg is None else f"{round(leg.wca_deg):+d}",
         hdg(leg.true_heading_deg), hdg(leg.mag_heading_deg),
         _num(leg.ground_speed_kt, ".0f"),
         f"{leg.distance_nm:.0f}", _num(leg.ete_min, ".0f"), _num(leg.fuel_usg, ".1f")]
        for leg in nav.legs
    ]
    return SectionTable(
        columns=["Leg", "TC", "WCA", "TH", "MH", "GS", "Dist", "ETE", "Fuel"],
        units=["", "°T", "°", "°T", "°M", "kt", "nm", "min", "USG"],
        rows=rows,
        footer=["Total", "", "", "", "", "", _num(nav.total_distance_nm, ".0f"),
                _num(nav.total_ete_min, ".0f"), _num(nav.total_fuel_usg, ".1f")],
    )


def _nav_flyable(nav) -> bool:
    return nav.feasible and nav.total_ete_min is not None


@dataclass(frozen=True)
class _Daylight:
    """Daylight check outcome: the flag and the rows to show."""

    flag: Flag
    items: list[dict]


def _coords(route, icao: str, *, departure: bool) -> tuple[float, float] | None:
    """Aerodrome lat/lon: the shipped table, else the imported leg endpoint."""
    known = CH_AERODROMES.get(icao)
    if known is not None:
        return known
    if not route.legs:
        return None
    leg = route.legs[0] if departure else route.legs[-1]
    lat, lon = (leg.from_lat, leg.from_lon) if departure else (leg.to_lat, leg.to_lon)
    if lat is None or lon is None:
        return None
    return lat, lon


def _to_utc(dt: datetime, use_utc: bool) -> datetime:
    """Interpret the request's ETD: aware -> as given, naive -> UTC or Swiss local."""
    if dt.tzinfo is not None:
        return dt.astimezone(UTC)
    return dt.replace(tzinfo=UTC if use_utc else LOCAL_TZ).astimezone(UTC)


def _hhmm(dt: datetime) -> str:
    return f"{dt.astimezone(LOCAL_TZ):%H:%M} local / {dt.astimezone(UTC):%H:%MZ}"


def _reserve_h(thresholds: dict) -> float:
    value = thresholds.get("reserve_time_h", DEFAULT_RESERVE_H)
    ok = (isinstance(value, (int, float)) and not isinstance(value, bool)
          and math.isfinite(value) and value >= 0)
    return float(value) if ok else DEFAULT_RESERVE_H


def _night_allowed(thresholds: dict) -> bool:
    return thresholds.get("night_vfr_allowed") is True


def _suns(coords: tuple[float, float], when_utc: datetime) -> SunTimes:
    """Sun events for the Swiss-local calendar day of ``when_utc`` at ``coords``."""
    return sun_times(coords[0], coords[1], when_utc.astimezone(LOCAL_TZ).date())


def _night_item(why: str, allowed: bool) -> dict:
    if allowed:
        return {"label": "Night VFR", "value": "night VFR", "flag": Flag.CAUTION.value,
                "note": f"{why}. Night VFR is allowed in this minima profile — "
                        "the PIC must hold the rating and check the legal requirements."}
    return {"label": "Daylight", "value": "after end of civil twilight",
            "flag": Flag.NOGO.value,
            "note": f"{why}. Day VFR only in this minima profile (night_vfr_allowed: false)."}


def _night_result(why: str, allowed: bool, rows: list[dict]) -> tuple[list[dict], Flag]:
    item = _night_item(why, allowed)
    return rows + [item], Flag(item["flag"])


def _both(sun: SunTimes) -> str:
    """"HH:MM / HH:MM local (HH:MMZ / HH:MMZ)" for sunset / end of civil twilight."""
    pairs = [t for t in (sun.sunset, sun.civil_dusk) if t is not None]
    local = " / ".join(f"{t.astimezone(LOCAL_TZ):%H:%M}" for t in pairs)
    utc = " / ".join(f"{t.astimezone(UTC):%H:%MZ}" for t in pairs)
    return f"{local} local ({utc})"


def _twilight_row(sun: SunTimes, margin: timedelta, reserve: timedelta) -> dict:
    """One row (the sheet is one page): sunset, end of civil twilight and margin."""
    row = {"label": "Sunset / twilight end (dest)",
           "value": f"{_both(sun)} · margin {round(margin.total_seconds() / 60)} min"}
    if timedelta(0) <= margin < CAUTION_MARGIN:
        row["flag"] = Flag.CAUTION.value
        row["note"] = (f"Less than 30 min between ETA plus "
                       f"{reserve.total_seconds() / 3600:g} h reserve and end of civil twilight.")
    return row


def _dest_rows(sun: SunTimes, eta: datetime, reserve: timedelta,
               allowed: bool) -> tuple[list[dict], Flag]:
    """Rows + flag for the destination's evening end of civil twilight."""
    if sun.civil_always_dark:
        return _night_result("Sun stays below -6° all day at the destination", allowed, [])
    if sun.civil_dusk is None:  # sun never below -6°: no civil night
        return ([{"label": "Sunset / twilight end (dest)", "value": "no civil night (sun above -6°)"}],
                Flag.OK)
    margin = sun.civil_dusk - (eta + reserve)
    rows = [_twilight_row(sun, margin, reserve)]
    if margin < timedelta(0):
        return _night_result("ETA plus reserve is after the end of civil twilight at the "
                             "destination", allowed, rows)
    return rows, Flag.CAUTION if margin < CAUTION_MARGIN else Flag.OK


def _dawn_rows(sun: SunTimes, etd: datetime, allowed: bool) -> tuple[list[dict], Flag | None]:
    """Morning check at departure; flag None means 'no finding, keep checking'."""
    if sun.civil_dawn is None:
        return [], None
    rows = []  # the dawn time is only shown when it matters (keeps the sheet on one page)
    if etd < sun.civil_dawn:
        return _night_result("ETD is before the start of morning civil twilight at the "
                             f"departure ({_hhmm(sun.civil_dawn)})", allowed, rows)
    if etd - sun.civil_dawn < CAUTION_MARGIN:
        rows.append({"label": "Margin after dawn (dep)", "flag": Flag.CAUTION.value,
                     "value": f"{round((etd - sun.civil_dawn).total_seconds() / 60)} min",
                     "note": f"ETD within 30 min of the start of civil twilight "
                             f"({_hhmm(sun.civil_dawn)})."})
        return rows, Flag.CAUTION
    return rows, None


def _dep_rows(sun: SunTimes, etd: datetime, allowed: bool) -> tuple[list[dict], Flag]:
    """Rows + flag for departure before dawn / after dusk at the departure aerodrome."""
    if sun.civil_always_dark:
        return _night_result("Sun stays below -6° all day at the departure", allowed, [])
    rows, flag = _dawn_rows(sun, etd, allowed)
    if flag is not None:
        return rows, flag
    if sun.civil_dusk is not None and etd > sun.civil_dusk:
        return _night_result("ETD is after the end of evening civil twilight at the "
                             "departure", allowed, rows)
    return rows, Flag.OK


def _incomplete(reason: str, note: str) -> _Daylight:
    return _Daylight(Flag.INCOMPLETE, [{"label": "Daylight", "value": reason,
                                        "flag": Flag.INCOMPLETE.value, "note": note}])


def _daylight_check(flight: FlightRequest, nav, thresholds: dict) -> _Daylight:
    """Day-VFR check; see ``build_timetable_section``."""
    if not _nav_flyable(nav):
        return _incomplete("cannot check daylight",
                           "Route not flyable, so ETA is unknown — verify sunset and end of "
                           "civil twilight manually.")
    route = flight.route
    dep = _coords(route, route.departure, departure=True)
    dest = _coords(route, route.destination, departure=False)
    if dep is None or dest is None:
        missing = route.departure if dep is None else route.destination
        return _incomplete("daylight not checked",
                           f"No coordinates for {missing} — verify sunset and end of civil "
                           "twilight manually.")
    etd = _to_utc(flight.etd_local, flight.use_utc)
    eta = etd + timedelta(minutes=nav.total_ete_min)
    allowed = _night_allowed(thresholds)
    reserve = timedelta(hours=_reserve_h(thresholds))
    dep_rows, dep_flag = _dep_rows(_suns(dep, etd), etd, allowed)
    dest_rows, dest_flag = _dest_rows(_suns(dest, eta), eta, reserve, allowed)
    return _Daylight(worst([dep_flag, dest_flag]), dep_rows + dest_rows)


def _section_flag(flyable: bool, daylight: Flag) -> Flag:
    """Worst of flyability and daylight; a passed daylight check stays INFO (as before),
    which keeps the Timetable out of the header's chip list on the one-page sheet."""
    flag = worst([Flag.INFO if flyable else Flag.NOGO, daylight])
    return Flag.INFO if flag == Flag.OK else flag


def build_timetable_section(flight: FlightRequest, nav,
                            thresholds: dict | None = None) -> BriefingSection:
    """Timetable plus the daylight check.

    ETA = ETD + nav-log total time. NOGO if ETA + reserve (``reserve_time_h``,
    default 0.5 h) falls after the end of evening civil twilight at the
    destination, or ETD is before morning civil twilight / after evening civil
    twilight at the departure, unless ``night_vfr_allowed`` is true (then
    CAUTION "night VFR"). Within 30 min of the limit: CAUTION. Unknown
    aerodrome coordinates or an unflyable route: INCOMPLETE.
    """
    thresholds = thresholds or {}
    tz_label = "UTC" if flight.use_utc else "local"
    flyable = _nav_flyable(nav)
    if flyable:
        eta = f"{_fmt_time(flight.etd_local + timedelta(minutes=nav.total_ete_min))} {tz_label}"
    else:
        eta = NOT_FLYABLE
    items = [
        {"label": "ETD", "value": f"{_fmt_time(flight.etd_local)} {tz_label}"},
        {"label": "ETE (enroute)", "value": engine.hours_to_hhmm(nav.total_time_h)},
        {"label": "ETA", "value": eta},
        {"label": "Route", "value": _route_string(flight)},
    ]
    if not flyable:
        items.append({"label": "Not flyable", "value": "ETE/ETA cannot be computed",
                      "flag": Flag.NOGO.value, "note": _infeasible_note(nav)})
    daylight = _daylight_check(flight, nav, thresholds)
    items.extend(daylight.items)
    return BriefingSection(
        title="Timetable",
        flag=_section_flag(flyable, daylight.flag),
        items=items,
        source="Nav log · NOAA sun times (±2 min)",
    )


def _leg_item(leg) -> dict:
    if not leg.feasible:
        return {
            "label": f"{leg.from_wp} → {leg.to_wp}",
            "value": f"TC {leg.true_course_deg:.0f}° · {leg.distance_nm:.0f} nm · NOT FLYABLE",
            "flag": Flag.NOGO.value,
            "note": leg.infeasible_reason,
        }
    return {
        "label": f"{leg.from_wp} → {leg.to_wp}",
        "value": (
            f"TC {leg.true_course_deg:.0f}° · MH {leg.mag_heading_deg:.0f}° · "
            f"GS {leg.ground_speed_kt:.0f} kt · {leg.distance_nm:.0f} nm"
        ),
        "note": (
            f"WCA {leg.wca_deg:+.0f}° · ETE {leg.ete_min:.0f} min · "
            f"{leg.fuel_usg:.1f} USG"
        ),
    }


def build_navlog_section(nav) -> BriefingSection:
    flyable = _nav_flyable(nav)
    return BriefingSection(
        title="Navigation log",
        flag=Flag.INFO if flyable else Flag.NOGO,
        items=[_leg_item(leg) for leg in nav.legs]
        + [
            {
                "label": "Total",
                "value": (
                    f"{_num(nav.total_distance_nm, '.0f')} nm · "
                    f"{engine.hours_to_hhmm(nav.total_time_h)} · "
                    f"{_num(nav.total_fuel_usg, '.1f')} USG"
                ),
            }
        ],
        table=_navlog_table(nav),
        source="Deterministic wind-triangle engine",
        note=None if flyable else _infeasible_note(nav),
    )
