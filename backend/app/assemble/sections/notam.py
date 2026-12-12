"""Section 5: NOTAM (provider result, manual pilot confirmation, or unavailable).

Provider NOTAMs are classified by simple, explainable keyword rules (first
match wins, listed in ``_RULES``); each row shows the rule that fired. Closures
of the departure/destination aerodrome that overlap the flight window are NOGO;
anything else, or a closure whose time/place cannot be parsed, is CAUTION. Any
non-empty NOTAM list is at least CAUTION.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ...ingest.skybriefing import NotamResult
from ...models.briefing import BriefingSection, Flag, worst
from ...models.flight import FlightRequest
from ..constants import (
    NOTAM_CONFIRMATION_FUTURE_TOLERANCE,
    NOTAM_CONFIRMATION_MAX_AGE,
    UNAVAILABLE_SOURCE_FLAG,
)
from ..links import _links

_CH_TZ = ZoneInfo("Europe/Zurich")

_AREA = re.compile(r"\b(?:LS-?)?[RDP]\s?-?\d{1,3}\b")
_ACTIVE = re.compile(r"\bACT(?:IVE|IVATED)?\b")


def _area_active(text: str) -> bool:
    """An R/D/P area identifier followed (anywhere later) by ACT/ACTIVE.

    Two linear searches instead of one ``area.*ACT`` regex, which backtracks
    super-linearly on long NOTAM text (Sonar S8786)."""
    area = _AREA.search(text)
    return area is not None and _ACTIVE.search(text, area.end()) is not None


def _matcher(pattern: str) -> Callable[[str], bool]:
    compiled = re.compile(pattern)
    return lambda text: compiled.search(text) is not None


# (rule name, matcher, is_closure). First match wins; order = severity of concern.
_RULES: list[tuple[str, Callable[[str], bool], bool]] = [
    ("AD CLSD", _matcher(r"\b(AD|AERODROME|AIRPORT|AIRFIELD)\s+(CLSD|CLOSED)\b"), True),
    ("RWY CLSD", _matcher(r"\bRWY\s*[\w/]*\s*(CLSD|CLOSED)\b"), True),
    ("R/D/P area active", _area_active, False),
    ("TEMPO RESTRICTED",
     _matcher(r"\b(TEMPO\s+RESTRICTED|TEMPORARY\s+RESTRICTED|TSA|TRA)\b"), False),
    ("OBST", _matcher(r"\b(OBST|OBSTACLE|CRANE)\b"), False),
]
_OTHER_RULE = "other NOTAM (no specific rule)"
_TIME_RANGE = re.compile(r"\b([01]\d|2[0-3])([0-5]\d)\s*-\s*([01]\d|2[0-3])([0-5]\d)\b")
_ICAO = re.compile(r"\bLS[A-Z]{2}\b")


def _etd_utc(flight: FlightRequest) -> datetime:
    etd = flight.etd_local
    if etd.tzinfo is None:
        etd = etd.replace(tzinfo=UTC if flight.use_utc else _CH_TZ)
    return etd.astimezone(UTC)


def _as_dt(value: object) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            return None
    else:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _text_intervals(text: str, etd: datetime) -> list[tuple[datetime, datetime]]:
    """HHMM-HHMM (UTC) in the text, on the ETD day and the day before (wrap)."""
    out: list[tuple[datetime, datetime]] = []
    for m in _TIME_RANGE.finditer(text):
        h1, m1, h2, m2 = (int(g) for g in m.groups())
        for day in (-1, 0, 1):
            base = (etd + timedelta(days=day)).replace(hour=0, minute=0, second=0, microsecond=0)
            start = base + timedelta(hours=h1, minutes=m1)
            end = base + timedelta(hours=h2, minutes=m2)
            if end <= start:
                end += timedelta(days=1)
            out.append((start, end))
    return out


def _validity(notam: dict, text: str, etd: datetime) -> list[tuple[datetime, datetime]]:
    start, end = _as_dt(notam.get("valid_from")), _as_dt(notam.get("valid_to"))
    if start and end:
        return [(start, end)]
    return _text_intervals(text, etd)


def _overlaps(intervals: list[tuple[datetime, datetime]],
              win_start: datetime, win_end: datetime) -> bool:
    return any(s < win_end and e > win_start for s, e in intervals)


def _icaos_of(notam: dict, text: str) -> set[str]:
    found = set(_ICAO.findall(text.upper()))
    for key in ("icao", "location"):
        val = notam.get(key)
        if isinstance(val, str) and val.strip():
            found.add(val.strip().upper())
    return found


def classify_notam(
    notam: dict, flight: FlightRequest, duration_min: float | None
) -> tuple[Flag, str]:
    """Return (flag, explanation naming the rule that fired)."""
    text = str(notam.get("summary") or notam.get("text") or "")
    rule, closure = _OTHER_RULE, False
    for name, matches, is_closure in _RULES:
        if matches(text.upper()):
            rule, closure = name, is_closure
            break
    if not closure:
        return Flag.CAUTION, f"rule: {rule} — review"
    route = flight.route
    icaos = _icaos_of(notam, text)
    relevant = icaos & {route.departure.upper(), route.destination.upper()}
    etd = _etd_utc(flight)
    intervals = _validity(notam, text, etd)
    if not relevant or not intervals:
        why = "location" if not relevant else "validity time"
        return Flag.CAUTION, f"rule: {rule} — {why} not determinable, review"
    win_end = etd + timedelta(minutes=duration_min or 0)
    if _overlaps(intervals, etd, win_end):
        return Flag.NOGO, f"rule: {rule} at {'/'.join(sorted(relevant))} during the flight window"
    return Flag.CAUTION, f"rule: {rule} — outside the flight window, review"


def _provider_section(
    flight: FlightRequest, notam: NotamResult, duration_min: float | None, links
) -> BriefingSection:
    items: list[dict] = []
    for n in notam.notams:
        flag, why = classify_notam(n, flight, duration_min)
        items.append({"label": n.get("id", ""), "value": n.get("summary", ""),
                      "note": why, "flag": flag.value})
    if not items:
        return BriefingSection(
            title="NOTAM", flag=Flag.INFO,
            items=[{"label": "NOTAM", "value": "none returned",
                    "note": "Confirm on the official NOTAM source."}],
            resources=links, source=notam.source, available=True, note=None,
        )
    flag = worst([Flag(i["flag"]) for i in items] + [Flag.CAUTION])
    return BriefingSection(
        title="NOTAM", flag=flag, items=items, resources=links,
        source=notam.source, available=True, note=f"Review {len(items)} NOTAMs.",
    )


def _confirmation_status(
    confirmed: datetime | None, etd: datetime
) -> tuple[bool, str | None, str]:
    """(counts, expiry_note, stamp). Must be <= 6 h old AND <= 6 h before ETD."""
    if confirmed is None:
        return False, None, ""
    max_h = int(NOTAM_CONFIRMATION_MAX_AGE.total_seconds() // 3600)
    confirmed_utc = confirmed if confirmed.tzinfo else confirmed.replace(tzinfo=UTC)
    stamp = confirmed_utc.astimezone(UTC).strftime("%H:%MZ")
    age = datetime.now(UTC) - confirmed_utc
    if age > NOTAM_CONFIRMATION_MAX_AGE:
        return False, (f"manual confirmation from {stamp} expired (older than {max_h} h)"
                       " — check again"), stamp
    if etd - confirmed_utc > NOTAM_CONFIRMATION_MAX_AGE:
        return False, (f"manual confirmation from {stamp} is more than {max_h} h before "
                       "the ETD — check again closer to departure"), stamp
    if -age > NOTAM_CONFIRMATION_FUTURE_TOLERANCE:
        return False, None, stamp  # lies in the future -> ignored
    return True, None, stamp


def _notam_section(
    flight: FlightRequest, notam: NotamResult, duration_min: float | None = None
) -> BriefingSection:
    links = _links("notam")
    if notam.available:
        # A provider result always wins; a manual confirmation has no effect.
        return _provider_section(flight, notam, duration_min, links)

    default_note = "Official NOTAM source not yet wired — check manually."
    counts, expiry_note, stamp = _confirmation_status(
        flight.notam_confirmed_at, _etd_utc(flight)
    )
    if counts:
        return BriefingSection(
            title="NOTAM",
            flag=Flag.INFO,
            items=[{
                "label": "NOTAM",
                "value": "checked manually by the pilot",
                "note": f"confirmed at {stamp} on SkyBriefing — "
                        "the tool did not retrieve NOTAMs",
            }],
            resources=links,
            source=f"{notam.source or 'NOTAM source unavailable'} · pilot confirmation {stamp}",
            available=False,
            note=f"Not retrieved by the tool — the pilot confirmed checking NOTAMs at {stamp}.",
        )

    item = {"label": "NOTAM", "value": "not retrieved", "note": "Check NOTAM manually.",
            "flag": UNAVAILABLE_SOURCE_FLAG.value}
    if expiry_note:
        item["note"] = f"{expiry_note}. Check NOTAM manually."
    return BriefingSection(
        title="NOTAM",
        flag=UNAVAILABLE_SOURCE_FLAG,
        items=[item],
        resources=links,
        source=notam.source,
        available=False,
        note=f"{default_note} ({expiry_note})" if expiry_note else default_note,
    )
