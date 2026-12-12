"""Minima / GO-NO-GO rules engine (spec section 6.4). Pure, no I/O.

Transparent rules engine — NEVER an LLM in the decision path (spec section 1,
non-goals). Every output row carries the observed value, the threshold, and the
resulting flag, so the verdict is fully explainable. Thresholds come from a
minima profile so a student can be stricter than legal minima.

Overall = worst flag across rows (INFO never wins; see models.briefing.worst).

Missing or unusable data is never INFO: a decision-relevant check that could not
be made is Flag.INCOMPLETE ("verify manually"), which ranks above OK so a
briefing with gaps never reads GO (CHANGELOG 0.13.0, the INCOMPLETE rule).

The engine stays pure: the reference time for the METAR staleness check is
injected (``now``), never read from the clock here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..models.briefing import Flag, worst
from ..models.minima_schema import BANDS_KEY, threshold_problems
from ..models.weather import (
    TAF_KINDS,
    MetarDecoded,
    TafDecoded,
    TafGroup,
    WeatherConditions,
)

VERIFY_NOTE = "verify manually"
NOT_EVALUATED = "not evaluated"
NO_LIMIT = "no limit in profile"
DEFAULT_METAR_MAX_AGE_MIN = 90
# A METAR observed more than this from the ETD does not represent it.
DEFAULT_METAR_REPRESENTATIVE_MIN = 120
# Flight window when the ETA is unknown: ETD + 1 h.
DEFAULT_WINDOW_MIN = 60
# Route roles whose TAF is required and evaluated over the flight window.
TAF_ROLES = ("dep", "dest", "altn")
_TEMPORARY_KINDS = ("TEMPO", "PROB")
TEMPORARY_NOTE = ("Temporary/probable (TEMPO/PROB) conditions below minima: "
                  "CAUTION, not NOGO. Plan an alternative.")
ETA_ASSUMED_NOTE = "ETA unknown: window = ETD + 1 h"

# ICAO present-weather descriptors (2 letters, at most one per group).
_WX_DESCRIPTORS = ("MI", "BC", "PR", "DR", "BL", "SH", "TS", "FZ")


NO_SIG_WX = "no significant wx"


@dataclass
class MinimaRow:
    label: str
    value: str  # human-readable observed value
    threshold: str  # human-readable threshold
    flag: Flag
    note: str | None = None


@dataclass
class MinimaResult:
    rows: list[MinimaRow]
    overall: Flag
    available: bool = True
    source: str | None = None


def _band_flag(
    value: float,
    hard: float,
    caution: float | None,
    *,
    higher_is_better: bool,
) -> Flag:
    """Flag a value against a hard limit and an optional caution band.

    higher_is_better=True (visibility, ceiling): value < hard -> NOGO,
        hard <= value < caution -> CAUTION, else OK.
    higher_is_better=False (wind, gust): value > hard -> NOGO,
        caution < value <= hard -> CAUTION, else OK.
    """
    if higher_is_better:
        if value < hard:
            return Flag.NOGO
        if caution is not None and value < caution:
            return Flag.CAUTION
        return Flag.OK
    else:
        if value > hard:
            return Flag.NOGO
        if caution is not None and value > caution:
            return Flag.CAUTION
        return Flag.OK


# --- threshold guard ---------------------------------------------------------

def sanitize_thresholds(thresholds: dict) -> tuple[dict, list[str]]:
    """Drop invalid limits (wrong type, bool, NaN/inf, negative, huge, ...).

    Same rules as the boundary validator (models.minima_schema), applied
    defensively here for rows that predate it or bypass it. NaN compares False
    against everything, so `vis < NaN` never fires and the check would silently
    pass. Returns (clean thresholds, rejected keys); the caller reports
    rejected keys as an INCOMPLETE row. Unknown keys pass through untouched.
    """
    if not isinstance(thresholds, dict):
        return {}, ["thresholds"]
    problems = threshold_problems(thresholds)
    clean: dict = {}
    for key, value in thresholds.items():
        if key == BANDS_KEY and isinstance(value, dict):
            clean[key] = {b: v for b, v in value.items()
                          if f"{BANDS_KEY}.{b}" not in problems}
        elif key not in problems:
            clean[key] = value
    return clean, [k.removeprefix(f"{BANDS_KEY}.") for k in problems]


# --- present weather ---------------------------------------------------------

def wx_components(code: str) -> set[str]:
    """Decompose a present-weather group into matchable components.

    "+TSRAGR" -> {"TSRAGR", "TS", "RA", "GR", "TSRA", "TSGR"}. Intensity (+/-)
    and proximity/recent (VC, RE) are stripped; the descriptor counts on its
    own (a bare TS is a thunderstorm) and combined with each phenomenon, so a
    profile listing "TS", "GR", "FZFG", "SHRA" ... catches every compound form.
    """
    code = code.strip().upper().lstrip("+-")
    for prefix in ("VC", "RE"):
        code = code.removeprefix(prefix)
    out = {code} if code else set()
    descriptor = ""
    if code[:2] in _WX_DESCRIPTORS:
        descriptor, code = code[:2], code[2:]
        out.add(descriptor)
    for i in range(0, len(code) - 1, 2):
        phen = code[i:i + 2]
        out.add(phen)
        if descriptor:
            out.add(descriptor + phen)
    return out


def _phenomena_hits(present: set[str], listed) -> set[str]:
    """Reported codes any of whose components is on the profile list."""
    wanted = {str(c).upper() for c in (listed or [])}
    return {code for code in present if wx_components(code) & wanted}


# --- per-station rows --------------------------------------------------------

def _no_limit_row(label: str) -> MinimaRow:
    """A core check whose limit is absent from the profile: never silently dropped."""
    return MinimaRow(label, NOT_EVALUATED, NO_LIMIT, Flag.INCOMPLETE,
                     note=f"{VERIFY_NOTE} (the minima profile sets no limit for this check)")


def _visibility_row(metar: MetarDecoded, thresholds: dict, bands: dict, icao: str) -> MinimaRow:
    vis_min = thresholds.get("visibility_min_km")
    if vis_min is None:
        return _no_limit_row(f"{icao} visibility")
    if metar.visibility_km is None:
        return MinimaRow(f"{icao} visibility", "n/a", f"≥ {vis_min:g} km",
                         Flag.INCOMPLETE, note=VERIFY_NOTE)
    flag = _band_flag(
        metar.visibility_km,
        vis_min,
        bands.get("visibility_caution_km"),
        higher_is_better=True,
    )
    return MinimaRow(
        f"{icao} visibility",
        f"{metar.visibility_km:g} km",
        f"≥ {vis_min:g} km",
        flag,
    )


def _ceiling_row(
    metar: MetarDecoded, thresholds: dict, bands: dict, icao: str
) -> MinimaRow:
    ceil_min = thresholds.get("ceiling_min_ft_agl")
    if ceil_min is None:
        return _no_limit_row(f"{icao} ceiling")
    label = f"{icao} ceiling"
    threshold = f"≥ {ceil_min} ft AGL"
    ceiling = metar.ceiling_ft_agl()
    unknown_base = metar.ceiling_base_unknown()
    if ceiling is None and not unknown_base:
        if metar.clouds_reported is False:
            # Sky condition not stated at all: no layers is not "clear".
            return MinimaRow(label, "not reported", threshold, Flag.INCOMPLETE,
                             note=VERIFY_NOTE)
        # No BKN/OVC/VV layer reported = no ceiling = good for VFR.
        return MinimaRow(label, "no BKN/OVC", threshold, Flag.OK)
    flag = Flag.OK
    value = "base unknown"
    if ceiling is not None:
        flag = _band_flag(
            ceiling,
            ceil_min,
            bands.get("ceiling_caution_ft_agl"),
            higher_is_better=True,
        )
        vv = any(c.cover in ("VV", "OVX") and c.base_ft_agl == ceiling for c in metar.clouds)
        value = f"{ceiling} ft" + (" (vertical visibility)" if vv else "")
    if unknown_base and flag == Flag.OK:
        # A BKN/OVC/VV layer without a height could be lower than anything known.
        return MinimaRow(
            label,
            value if ceiling is None else f"{value}; another layer has no base",
            threshold,
            Flag.INCOMPLETE,
            note="Ceiling layer reported without a base height: verify manually.",
        )
    return MinimaRow(label, value, threshold, flag)


def _wind_str(metar: WeatherConditions) -> str:
    direction = (
        "VRB" if metar.wind_variable or metar.wind_dir_deg is None
        else f"{metar.wind_dir_deg:.0f}°"
    )
    return f"{direction}/{metar.wind_speed_kt:.0f} kt"


def _wind_row(
    metar: MetarDecoded, thresholds: dict, bands: dict, icao: str
) -> MinimaRow:
    wind_max = thresholds.get("wind_max_kt")
    if metar.wind_speed_kt is None:
        # Missing data is reported whether or not a wind limit exists (a
        # crosswind limit alone still needs the wind).
        return MinimaRow(f"{icao} wind", "n/a",
                         NO_LIMIT if wind_max is None else f"≤ {wind_max} kt",
                         Flag.INCOMPLETE, note=VERIFY_NOTE)
    if wind_max is None:
        return _no_limit_row(f"{icao} wind")
    flag = _band_flag(
        metar.wind_speed_kt,
        wind_max,
        bands.get("wind_caution_kt"),
        higher_is_better=False,
    )
    return MinimaRow(f"{icao} wind", _wind_str(metar), f"≤ {wind_max} kt", flag)


def _gust_row(
    metar: MetarDecoded, thresholds: dict, bands: dict, icao: str
) -> MinimaRow | None:
    """Gust spread (gust - steady wind) against the limit; 0 means "no gusts"."""
    gust_max = thresholds.get("gust_spread_max_kt")
    if gust_max is None:
        return _no_limit_row(f"{icao} gust spread")
    if metar.wind_gust_kt is None or metar.wind_speed_kt is None:
        return None
    spread = metar.wind_gust_kt - metar.wind_speed_kt
    caution = bands.get("gust_spread_caution_kt")
    flag = _band_flag(spread, gust_max, caution, higher_is_better=False)
    threshold = f"≤ {gust_max} kt"
    if caution is not None:
        threshold += f" (caution > {caution:g})"
    return MinimaRow(
        f"{icao} gust spread",
        f"{spread:.0f} kt (G{metar.wind_gust_kt:.0f})",
        threshold,
        flag,
    )


def _crosswind_row(
    metar: MetarDecoded, thresholds: dict, bands: dict, icao: str
) -> MinimaRow | None:
    """Crosswind against the profile limit, WITHOUT runway data.

    The repository holds no runway headings and spec section 11 forbids
    inventing them, so the component itself cannot be computed. What can be
    proven without a runway: the crosswind component never exceeds the total
    wind (the gust, if reported). So:
      - worst case within the caution band (or the limit if no band) -> OK:
        the limit cannot be exceeded on any runway;
      - VRB wind above the limit -> CAUTION (the direction can't be relied on);
      - otherwise -> INCOMPLETE: it could exceed the limit, so the check could
        not be made — verify against the runway in use.
    """
    xw_max = thresholds.get("crosswind_max_kt")
    if xw_max is None:
        return _no_limit_row(f"{icao} crosswind")
    if metar.wind_speed_kt is None:
        return None  # the wind row carries the missing-data INCOMPLETE
    worst_case = max(metar.wind_speed_kt, metar.wind_gust_kt or 0)
    caution = bands.get("crosswind_caution_kt")
    ok_bound = caution if caution is not None and caution <= xw_max else xw_max
    label = f"{icao} crosswind"
    threshold = f"≤ {xw_max:g} kt"
    if caution is not None:
        threshold += f" (caution > {caution:g})"
    gust = f" G{metar.wind_gust_kt:.0f}" if metar.wind_gust_kt else ""
    if worst_case <= ok_bound:
        # The component cannot exceed the total wind, whatever the runway.
        return MinimaRow(label, f"≤ {worst_case:.0f} kt any rwy", f"≤ {xw_max:g} kt", Flag.OK)
    if (metar.wind_variable or metar.wind_dir_deg is None) and worst_case > xw_max:
        return MinimaRow(label, f"VRB {metar.wind_speed_kt:.0f} kt{gust}", threshold,
                         Flag.CAUTION,
                         note="Variable wind above the crosswind limit: the component "
                              "on the runway in use may exceed it at any moment.")
    return MinimaRow(
        label,
        f"not evaluated ({_wind_str(metar)}{gust})",
        threshold,
        Flag.INCOMPLETE,
        note=f"Crosswind not evaluated — verify against runway in use "
             f"(limit {xw_max:g} kt). No runway data in the tool.",
    )


def _phenomena_row(metar: MetarDecoded, thresholds: dict, icao: str) -> MinimaRow | None:
    present = set(metar.phenomena)
    if not present:
        return None
    hit_nogo = _phenomena_hits(present, thresholds.get("phenomena_nogo"))
    hit_caution = _phenomena_hits(present, thresholds.get("phenomena_caution"))
    if hit_nogo:
        flag, hits = Flag.NOGO, hit_nogo
    elif hit_caution:
        flag, hits = Flag.CAUTION, hit_caution
    else:
        flag, hits = Flag.INFO, present
    return MinimaRow(f"{icao} phenomena", ", ".join(sorted(hits)), NO_SIG_WX, flag)


def _fmt_age(minutes: float) -> str:
    minutes = round(minutes)
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


def _age_problem(metar: MetarDecoded, max_age: float, now: datetime | None) -> str | None:
    """Describe a METAR staleness problem, or None if fresh (or no ``now``)."""
    if now is None:
        return None
    if metar.observed is None:
        return "observation time unknown"
    observed = metar.observed
    if observed.tzinfo is None and now.tzinfo is not None:
        observed = observed.replace(tzinfo=now.tzinfo)
    elif now.tzinfo is None and observed.tzinfo is not None:
        now = now.replace(tzinfo=observed.tzinfo)
    age_min = (now - observed).total_seconds() / 60
    if age_min < -10:
        return f"observed {_fmt_age(-age_min)} in the future"
    if age_min > max_age:
        return f"METAR {_fmt_age(age_min)} old (stale)"
    return None


def _reports_row(
    metar: MetarDecoded,
    thresholds: dict,
    icao: str,
    now: datetime | None,
    taf_missing: bool,
) -> MinimaRow | None:
    """One INCOMPLETE row for report-level gaps at a station: a stale or
    undated METAR (``metar_max_age_min``, default 90, needs ``now``) and/or no
    TAF for a departure/destination. None when there is no gap — a fresh,
    TAF-backed station costs no extra line on the one-page sheet.
    """
    max_age = thresholds.get("metar_max_age_min", DEFAULT_METAR_MAX_AGE_MIN)
    problems = []
    age = _age_problem(metar, max_age, now)
    if age:
        problems.append(age)
    if taf_missing:
        problems.append("TAF unavailable")
    if not problems:
        return None
    return MinimaRow(
        f"{icao} METAR/TAF",
        " · ".join(problems),
        f"METAR ≤ {max_age:g} min" + (" · TAF" if taf_missing else ""),
        Flag.INCOMPLETE,
        note=VERIFY_NOTE,
    )


def _qnh_row(metar: MetarDecoded, icao: str) -> MinimaRow | None:
    if metar.qnh_hpa is None:
        return None
    return MinimaRow(f"{icao} QNH", f"{metar.qnh_hpa:.0f} hPa", "info", Flag.INFO)


def _is_no_limit(row: MinimaRow) -> bool:
    return row.value == NOT_EVALUATED and row.threshold == NO_LIMIT


def _as_context(row: MinimaRow, gap: str) -> MinimaRow:
    """A METAR decision row turned into context (INFO) because the observation
    is not representative of the ETD. A missing profile limit stays INCOMPLETE:
    it applies to any forecast too."""
    if row.flag == Flag.INFO or _is_no_limit(row):
        return row
    return MinimaRow(row.label, row.value, row.threshold, Flag.INFO, f"context only: {gap}")


def _metar_rows(
    metar: MetarDecoded,
    thresholds: dict,
    role: str | None,
    now: datetime | None,
    taf_missing: bool,
    context: str | None = None,
) -> list[MinimaRow]:
    """evaluate_station on sanitized thresholds. ``context`` (why the METAR
    is not representative of the ETD) turns the decision rows into INFO."""
    bands = thresholds.get("bands", {})
    icao = f"{metar.icao} ({role})" if role else metar.icao

    if metar.is_empty():
        return [MinimaRow(f"{icao} METAR", "empty report", "—", Flag.INCOMPLETE,
                          note=VERIFY_NOTE)]

    # Row order is part of the contract: visibility, ceiling, wind, gust spread,
    # crosswind (own row only when not provably OK), significant phenomena,
    # METAR/TAF report gaps (only when there is one), QNH (informational only).
    wind = _wind_row(metar, thresholds, bands, icao)
    crosswind = _crosswind_row(metar, thresholds, bands, icao) if role else None
    if (crosswind is not None and crosswind.flag == Flag.OK
            and wind.flag != Flag.INCOMPLETE):
        # Provably within limits on any runway: say so on the wind row rather
        # than spending a line on it (keeps the A4 sheet to one page).
        wind.value += f" · xwind {crosswind.value} (≤ {crosswind.threshold[2:]})"
        crosswind = None
    decision = [
        _visibility_row(metar, thresholds, bands, icao),
        _ceiling_row(metar, thresholds, bands, icao),
        wind,
        _gust_row(metar, thresholds, bands, icao),
        crosswind,
        _phenomena_row(metar, thresholds, icao),
    ]
    rows = [row for row in decision if row is not None]
    if context is not None:
        rows = [_as_context(row, context) for row in rows]
    tail = [_reports_row(metar, thresholds, icao, now, taf_missing), _qnh_row(metar, icao)]
    return rows + [row for row in tail if row is not None]


def evaluate_station(
    metar: MetarDecoded,
    thresholds: dict,
    role: str | None = None,
    *,
    now: datetime | None = None,
    taf_missing: bool = False,
) -> list[MinimaRow]:
    """Evaluate one station's METAR against the thresholds.

    Missing decision-relevant fields -> INCOMPLETE ("verify manually"), never
    INFO/OK. ``role`` (e.g. "dep", "dest", "altn") is appended to the station
    label; the crosswind check only runs for route aerodromes (role set).
    ``now`` (injected reference time) enables the METAR staleness check;
    ``taf_missing`` adds "TAF unavailable" to the station's report-gaps row.
    """
    thresholds, _ = sanitize_thresholds(thresholds)  # reported once by evaluate()
    return _metar_rows(metar, thresholds, role, now, taf_missing)


# --- flight window and TAF ---------------------------------------------------
#
# The forecast is judged over the flight window ETD -> ETA, not "now". TAF
# policy (owner-approved):
#   - prevailing forecast (BASE, FM, and the state after each BECMG) -> the
#     same flags as a METAR: below minima = NOGO;
#   - TEMPO / PROB30 / PROB40 (incl. PROB TEMPO) -> temporary or probable:
#     NOGO conditions are flagged CAUTION (never lower, never OK);
#   - a BECMG period is a transition: the old state is evaluated until the
#     BECMG ends, the new one from the BECMG start (both, during it);
#   - a TAF that is missing, undecoded, or does not cover the whole window,
#     or an unknown window -> INCOMPLETE ("verify manually"), never INFO.
# Overlap: a period [from, to) is relevant if from <= ETA and to > ETD.

def _minutes(later: datetime, earlier: datetime) -> float:
    """``later - earlier`` in minutes; a naive side takes the other's tzinfo
    (the same rule as the METAR staleness check)."""
    if earlier.tzinfo is None and later.tzinfo is not None:
        earlier = earlier.replace(tzinfo=later.tzinfo)
    elif later.tzinfo is None and earlier.tzinfo is not None:
        later = later.replace(tzinfo=earlier.tzinfo)
    return (later - earlier).total_seconds() / 60


def _fmt_z(dt: datetime) -> str:
    """DDHHMMZ (a naive datetime is taken as UTC)."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC)
    return f"{dt:%d%H%M}Z"


@dataclass
class FlightWindow:
    start: datetime  # ETD (or the briefing time when no ETD is given)
    end: datetime  # ETA, or start + DEFAULT_WINDOW_MIN when unknown
    eta_assumed: bool = False

    def text(self) -> str:
        return f"{_fmt_z(self.start)}–{_fmt_z(self.end)}"


def flight_window(
    etd: datetime | None, eta: datetime | None, now: datetime | None = None
) -> FlightWindow | None:
    """ETD -> ETA. No ETD: the briefing time ``now``; neither: None (unknown).
    ETA unknown (or before ETD): ETD + 1 h, flagged as assumed."""
    start = etd if etd is not None else now
    if start is None:
        return None
    if eta is None or _minutes(eta, start) < 0:
        return FlightWindow(start, start + timedelta(minutes=DEFAULT_WINDOW_MIN), True)
    return FlightWindow(start, eta)


def _etd_gap(metar: MetarDecoded, etd: datetime | None, limit: float) -> str | None:
    """Why the METAR is not representative of the ETD, or None if it is (or
    the observation time is unknown: its rows then keep their flags, and the
    staleness check reports the unknown time as INCOMPLETE)."""
    if etd is None or metar.observed is None:
        return None
    gap = _minutes(etd, metar.observed)
    if abs(gap) <= limit:
        return None
    return f"observed {_fmt_age(abs(gap))} {'before' if gap > 0 else 'after'} ETD"


@dataclass
class _Part:
    """One element check of a TAF period (value and threshold with a prefix)."""

    flag: Flag
    value: str
    threshold: str


def _vis_part(c: WeatherConditions, t: dict, bands: dict, full: bool) -> _Part | None:
    vis_min = t.get("visibility_min_km")
    if vis_min is None:
        return None  # the METAR rows report the missing limit
    threshold = f"vis ≥ {vis_min:g} km"
    if c.visibility_km is None:
        return _Part(Flag.INCOMPLETE, "vis n/a", threshold) if full else None
    flag = _band_flag(c.visibility_km, vis_min, bands.get("visibility_caution_km"),
                      higher_is_better=True)
    return _Part(flag, f"vis {c.visibility_km:g} km", threshold)


def _ceiling_part(c: WeatherConditions, t: dict, bands: dict, full: bool) -> _Part | None:
    ceil_min = t.get("ceiling_min_ft_agl")
    if ceil_min is None:
        return None
    threshold = f"ceiling ≥ {ceil_min} ft AGL"
    if not c.clouds and c.clouds_reported is not True:
        # Sky not stated: unchanged in a change group, unknown in BASE/FM.
        return _Part(Flag.INCOMPLETE, "sky n/a", threshold) if full else None
    ceiling, unknown = c.ceiling_ft_agl(), c.ceiling_base_unknown()
    if ceiling is None:
        if unknown:
            return _Part(Flag.INCOMPLETE, "ceiling base unknown", threshold)
        return _Part(Flag.OK, "no BKN/OVC", threshold)
    flag = _band_flag(ceiling, ceil_min, bands.get("ceiling_caution_ft_agl"),
                      higher_is_better=True)
    if unknown and flag == Flag.OK:
        return _Part(Flag.INCOMPLETE, f"ceiling {ceiling} ft; another layer has no base",
                     threshold)
    return _Part(flag, f"ceiling {ceiling} ft", threshold)


def _wind_part(c: WeatherConditions, t: dict, bands: dict, full: bool) -> _Part | None:
    wind_max = t.get("wind_max_kt")
    if wind_max is None:
        return None
    threshold = f"wind ≤ {wind_max} kt"
    if c.wind_speed_kt is None:
        return _Part(Flag.INCOMPLETE, "wind n/a", threshold) if full else None
    flag = _band_flag(c.wind_speed_kt, wind_max, bands.get("wind_caution_kt"),
                      higher_is_better=False)
    return _Part(flag, f"wind {_wind_str(c)}", threshold)


def _gust_part(c: WeatherConditions, t: dict, bands: dict) -> _Part | None:
    gust_max = t.get("gust_spread_max_kt")
    if gust_max is None or c.wind_gust_kt is None or c.wind_speed_kt is None:
        return None
    spread = c.wind_gust_kt - c.wind_speed_kt
    flag = _band_flag(spread, gust_max, bands.get("gust_spread_caution_kt"),
                      higher_is_better=False)
    return _Part(flag, f"gust spread {spread:.0f} kt (G{c.wind_gust_kt:.0f})",
                 f"gust spread ≤ {gust_max} kt")


def _xwind_part(c: WeatherConditions, t: dict, bands: dict) -> _Part | None:
    """The METAR crosswind rule (no runway data): OK when even the total wind
    is within limits, CAUTION for VRB above the limit, else INCOMPLETE."""
    xw_max = t.get("crosswind_max_kt")
    if xw_max is None or c.wind_speed_kt is None:
        return None
    worst_case = max(c.wind_speed_kt, c.wind_gust_kt or 0)
    caution = bands.get("crosswind_caution_kt")
    ok_bound = caution if caution is not None and caution <= xw_max else xw_max
    threshold = f"xwind ≤ {xw_max:g} kt"
    if worst_case <= ok_bound:
        return None
    if (c.wind_variable or c.wind_dir_deg is None) and worst_case > xw_max:
        return _Part(Flag.CAUTION, f"xwind VRB {worst_case:.0f} kt", threshold)
    gust = f" G{c.wind_gust_kt:.0f}" if c.wind_gust_kt else ""
    return _Part(Flag.INCOMPLETE, f"xwind not evaluated ({_wind_str(c)}{gust})", threshold)


def _wx_part(c: WeatherConditions, t: dict) -> _Part | None:
    present = set(c.phenomena)
    hit_nogo = _phenomena_hits(present, t.get("phenomena_nogo"))
    hit_caution = _phenomena_hits(present, t.get("phenomena_caution"))
    if hit_nogo:
        return _Part(Flag.NOGO, "wx " + ", ".join(sorted(hit_nogo)), NO_SIG_WX)
    if hit_caution:
        return _Part(Flag.CAUTION, "wx " + ", ".join(sorted(hit_caution)),
                     NO_SIG_WX)
    return None


def _period_parts(c: WeatherConditions, t: dict, full: bool) -> list[_Part]:
    """The failing element checks of one forecast period, in METAR row order.
    ``full``: a prevailing state, where an element not stated is unknown
    (INCOMPLETE); in a TEMPO/PROB group it is simply unchanged (skipped)."""
    bands = t.get("bands", {})
    parts = [
        _vis_part(c, t, bands, full),
        _ceiling_part(c, t, bands, full),
        _wind_part(c, t, bands, full),
        _gust_part(c, t, bands),
        _xwind_part(c, t, bands),
        _wx_part(c, t),
    ]
    return [p for p in parts if p is not None and p.flag != Flag.OK]


@dataclass
class _Period:
    label: str
    cond: TafGroup
    start: datetime
    end: datetime
    temporary: bool  # TEMPO / PROB

    def overlaps(self, window: FlightWindow) -> bool:
        return _minutes(window.end, self.start) >= 0 and _minutes(self.end, window.start) > 0


def _merge_becmg(state: TafGroup, change: TafGroup) -> TafGroup:
    """The prevailing state once a BECMG has happened: the elements it states."""
    update: dict = {}
    if change.wind_speed_kt is not None:
        update.update(wind_dir_deg=change.wind_dir_deg, wind_speed_kt=change.wind_speed_kt,
                      wind_gust_kt=change.wind_gust_kt, wind_variable=change.wind_variable)
    if change.visibility_km is not None:
        update["visibility_km"] = change.visibility_km
    if change.clouds or change.clouds_reported is True:
        update.update(clouds=change.clouds, clouds_reported=True)
    if change.phenomena or change.phenomena_reported:
        update.update(phenomena=change.phenomena, phenomena_reported=True)
    return state.model_copy(update=update)


def _earlier(a: datetime, b: datetime) -> datetime:
    return a if _minutes(b, a) >= 0 else b


def _segment_periods(seg: TafGroup, groups: list[TafGroup]) -> list[_Period]:
    """Prevailing states of one BASE/FM segment, BECMG by BECMG (TAF order)."""
    if seg.valid_from is None or seg.valid_to is None:  # excluded by _taf_decoded
        return []
    out: list[_Period] = []
    state, start, label = seg, seg.valid_from, seg.label or seg.kind
    for b in groups:
        if (b.kind != "BECMG" or b.valid_from is None or b.valid_to is None
                or _minutes(b.valid_from, seg.valid_from) < 0
                or _minutes(seg.valid_to, b.valid_from) <= 0):
            continue
        # The old state can last until the transition ends.
        out.append(_Period(label, state, start, _earlier(b.valid_to, seg.valid_to), False))
        state, start, label = _merge_becmg(state, b), b.valid_from, b.label or b.kind
    out.append(_Period(label, state, start, seg.valid_to, False))
    return out


def _taf_periods(groups: list[TafGroup]) -> list[_Period]:
    """Prevailing states first (BASE/FM with their BECMGs), then TEMPO/PROB."""
    out: list[_Period] = []
    for seg in groups:
        if seg.kind in ("BASE", "FM"):
            out.extend(_segment_periods(seg, groups))
    for g in groups:
        if g.kind in _TEMPORARY_KINDS and g.valid_from and g.valid_to:
            out.append(_Period(g.label or g.kind, g, g.valid_from, g.valid_to, True))
    return out


def _taf_decoded(taf: TafDecoded) -> bool:
    """Usable: a validity period and groups that all have a known kind and
    times, with at least one BASE/FM segment."""
    if taf.valid_from is None or taf.valid_to is None:
        return False
    if not any(g.kind in ("BASE", "FM") for g in taf.groups):
        return False
    return all(g.kind in TAF_KINDS and g.valid_from is not None and g.valid_to is not None
               for g in taf.groups)


def _period_row(period: _Period, t: dict, label: str) -> MinimaRow | None:
    parts = _period_parts(period.cond, t, full=not period.temporary)
    if not parts:
        return None
    flag = worst([p.flag for p in parts])
    note = VERIFY_NOTE if flag == Flag.INCOMPLETE else None
    if period.temporary and flag == Flag.NOGO:
        flag, note = Flag.CAUTION, TEMPORARY_NOTE
    return MinimaRow(
        f"{label} {period.label}",
        "; ".join(p.value for p in parts),
        "; ".join(p.threshold for p in parts),
        flag,
        note=note,
    )


def _covers(valid_from: datetime, valid_to: datetime, window: FlightWindow) -> bool:
    return (_minutes(window.start, valid_from) >= 0
            and _minutes(valid_to, window.end) >= 0)


def _with_window_note(row: MinimaRow, window: FlightWindow) -> MinimaRow:
    if not window.eta_assumed:
        return row
    note = f"{row.note} · {ETA_ASSUMED_NOTE}" if row.note else ETA_ASSUMED_NOTE
    return MinimaRow(row.label, row.value, row.threshold, row.flag, note)


def _taf_window_rows(taf: TafDecoded, t: dict, label: str,
                     window: FlightWindow) -> tuple[list[MinimaRow], bool]:
    """A decoded TAF over the window: (rows, covers the whole window)."""
    valid_from, valid_to = taf.valid_from, taf.valid_to
    if valid_from is None or valid_to is None:  # excluded by _taf_decoded
        return [], False
    covers = _covers(valid_from, valid_to, window)
    rows: list[MinimaRow] = []
    if not covers:
        rows.append(MinimaRow(label, f"valid {_fmt_z(valid_from)}–{_fmt_z(valid_to)}",
                              f"covers {window.text()}", Flag.INCOMPLETE,
                              note="TAF does not cover the whole flight window: "
                                   "verify manually."))
    periods = [p for p in _taf_periods(taf.groups) if p.overlaps(window)]
    rows.extend(row for p in periods if (row := _period_row(p, t, label)) is not None)
    if not rows:
        rows.append(MinimaRow(label, "within minima", window.text(), Flag.OK))
    return [_with_window_note(r, window) for r in rows], covers


def _taf_rows(taf: TafDecoded | None, t: dict, icao_label: str,
              window: FlightWindow | None) -> tuple[list[MinimaRow], bool]:
    """TAF rows for one route aerodrome: (rows, TAF covers the whole window)."""
    label = f"{icao_label} TAF"
    threshold = "TAF over ETD–ETA"
    if taf is None:
        return [MinimaRow(label, "none issued", threshold, Flag.INCOMPLETE,
                          note=VERIFY_NOTE)], False
    if window is None:
        return [MinimaRow(label, "flight window unknown", threshold, Flag.INCOMPLETE,
                          note=VERIFY_NOTE)], False
    if not _taf_decoded(taf):
        return [MinimaRow(label, "not decoded", threshold, Flag.INCOMPLETE,
                          note="TAF could not be decoded: read the raw TAF.")], False
    return _taf_window_rows(taf, t, label, window)


# --- top level ---------------------------------------------------------------

def _unavailable_result(source: str | None) -> MinimaResult:
    return MinimaResult(
        rows=[
            MinimaRow(
                "Weather",
                "source unavailable",
                "—",
                Flag.INCOMPLETE,
                note="Verify METAR/TAF manually before flight.",
            )
        ],
        overall=Flag.INCOMPLETE,
        available=False,
        source=source,
    )


@dataclass
class _Context:
    """Per-briefing inputs of the station rows (all injected; the engine
    never reads the clock)."""

    now: datetime | None
    etd: datetime | None
    window: FlightWindow | None
    representative_min: float
    tafs: dict[str, TafDecoded]


def _no_reports_row(icao: str, role: str, what: str, note: str) -> MinimaRow:
    return MinimaRow(f"{icao} ({role}) {what}", "none issued", "—", Flag.INCOMPLETE, note=note)


def _route_metar_rows(metar: MetarDecoded, thresholds: dict, role: str, ctx: _Context,
                      taf_covers: bool) -> list[MinimaRow]:
    """A route aerodrome's METAR rows. Not representative of the ETD (more
    than ``representative_min`` from it): the rows become context (INFO), and
    without a TAF covering the window the verdict is INCOMPLETE."""
    gap = None if metar.is_empty() else _etd_gap(metar, ctx.etd, ctx.representative_min)
    rows = _metar_rows(metar, thresholds, role, ctx.now, False, context=gap)
    if gap is not None and not taf_covers:
        icao = f"{metar.icao} ({role})" if role else metar.icao
        rows.append(MinimaRow(
            f"{icao} METAR vs ETD", gap,
            f"≤ {_fmt_age(ctx.representative_min)} from ETD", Flag.INCOMPLETE,
            note="Observation not representative of the ETD and no TAF covers the "
                 "flight window: verify manually.",
        ))
    return rows


def _route_station_rows(icao: str, role: str, metar: MetarDecoded | None,
                        thresholds: dict, ctx: _Context) -> list[MinimaRow]:
    """METAR rows, then TAF rows (dep/dest/altn), for one route aerodrome."""
    taf = ctx.tafs.get(icao)
    wants_taf = role in TAF_ROLES
    if metar is None and wants_taf and taf is None:
        return [_no_reports_row(icao, role, "METAR/TAF",
                                "No METAR or TAF: use the nearest reporting station, "
                                "ATIS/AFIS or webcams.")]
    icao_label = f"{icao} ({role})" if role else icao
    taf_rows, covers = (_taf_rows(taf, thresholds, icao_label, ctx.window)
                        if wants_taf else ([], False))
    if metar is None:
        rows = [_no_reports_row(icao, role, "METAR",
                                "No METAR for this aerodrome: use the nearest reporting "
                                "station, ATIS/AFIS or webcams.")]
    else:
        rows = _route_metar_rows(metar, thresholds, role, ctx, covers)
    return rows + taf_rows


def _station_rows(
    metars: list[MetarDecoded],
    thresholds: dict,
    roles: dict[str, str],
    ctx: _Context,
) -> list[MinimaRow]:
    rows: list[MinimaRow] = []
    by_icao = {m.icao: m for m in metars}
    # Route aerodromes first, in dep/dest/altn order. One that issued no METAR
    # (many Swiss aerodromes, e.g. LSGL) gets an explicit INCOMPLETE row instead
    # of silently disappearing from the section (spec section 9).
    for icao, role in roles.items():
        rows.extend(_route_station_rows(icao, role, by_icao.get(icao), thresholds, ctx))
    for metar in metars:
        if metar.icao not in roles:
            gap = None if metar.is_empty() else _etd_gap(metar, ctx.etd,
                                                         ctx.representative_min)
            rows.extend(_metar_rows(metar, thresholds, None, ctx.now, False, context=gap))
    return rows


def _dabs_rows(dabs_hits: list[dict]) -> list[MinimaRow]:
    """DABS active areas intersecting / near the route."""
    return [
        MinimaRow(
            f"DABS {hit.get('area', '?')}",
            hit.get("summary", "active"),
            "clear of route",
            Flag(hit.get("flag", "CAUTION")),
            note=hit.get("note"),
        )
        for hit in dabs_hits
    ]


def _notam_rows(notams: list[dict]) -> list[MinimaRow]:
    """Relevant NOTAMs."""
    return [
        MinimaRow(
            f"NOTAM {notam.get('id', '')}".strip(),
            notam.get("summary", ""),
            "review",
            Flag(notam.get("flag", "INFO")),
        )
        for notam in notams
    ]


def evaluate(
    metars: list[MetarDecoded],
    thresholds: dict,
    *,
    tafs: list[TafDecoded] | None = None,
    dabs_hits: list[dict] | None = None,
    notams: list[dict] | None = None,
    roles: dict[str, str] | None = None,
    available: bool = True,
    source: str | None = None,
    now: datetime | None = None,
    etd: datetime | None = None,
    eta: datetime | None = None,
    metar_representative_min: float = DEFAULT_METAR_REPRESENTATIVE_MIN,
) -> MinimaResult:
    """Top-level evaluation across all stations + airspace/NOTAM hits.

    If weather is unavailable, returns a single INCOMPLETE row directing the
    pilot to verify manually, rather than a fake OK (spec section 9, guardrails).
    ``now`` is the briefing's reference time (injected), for METAR staleness.
    ``etd`` / ``eta`` bound the flight window the TAFs of the route
    aerodromes are judged over (see flight_window); a METAR observed more than
    ``metar_representative_min`` from the ETD is context only.
    """
    if not available or not metars:
        return _unavailable_result(source)

    thresholds, rejected = sanitize_thresholds(thresholds)
    rows: list[MinimaRow] = []
    if rejected:
        rows.append(MinimaRow(
            "Minima profile",
            "invalid value for " + ", ".join(sorted(rejected)),
            "finite, ≥ 0",
            Flag.INCOMPLETE,
            note="Invalid minima ignored, so those checks were not made: fix the "
                 "profile or override.",
        ))
    ctx = _Context(now=now, etd=etd, window=flight_window(etd, eta, now),
                   representative_min=metar_representative_min,
                   tafs={t.icao: t for t in tafs or []})
    rows.extend(_station_rows(metars, thresholds, roles or {}, ctx))
    rows.extend(_dabs_rows(dabs_hits or []))
    rows.extend(_notam_rows(notams or []))

    overall = worst([r.flag for r in rows])
    return MinimaResult(rows=rows, overall=overall, available=True, source=source)
