"""DABS ingestion (spec section 7.2). Layer B — public PDF, parsed as text.

The Daily Airspace Bulletin Switzerland (DABS) is published by skyguide/KOSIF as
a public PDF: page 1 is the chart (an image we deliberately do NOT vision-read,
per the non-goals), the following pages carry the *tabular* restrictions
(firings, D-/R-areas, drone/laser warnings, tempo R-areas) which we parse as
text with pdfplumber.

Public endpoint (no login):
    https://www.skybriefing.com/delegate/dabs?today      -> today's bulletin
    https://www.skybriefing.com/delegate/dabs?tomorrow   -> next day's
both 302-redirect to /o/dabs and return application/pdf.

Reference approach studied (not vendored): github.com/dbrgn/dabs-service. We
write our own parser against the current PDF layout.

Parsing is a pure function over PDF bytes (`parse_dabs_pdf`), so it is unit-
tested against a committed fixture with zero network. The network provider
(`SkyBriefingDabsProvider`) wraps it and, on any network/parse failure, returns
`available=False` so the briefing degrades to a clear "verify DABS manually"
state (spec section 9), never a fabricated clear-airspace result.
"""

from __future__ import annotations

import asyncio
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Protocol

import httpx

DABS_TODAY_URL = "https://www.skybriefing.com/delegate/dabs?today"
DABS_TOMORROW_URL = "https://www.skybriefing.com/delegate/dabs?tomorrow"
USER_AGENT = "myEasyVFR/0.1 (Swiss VFR briefing; contact: club)"

# A record starts at line-start with an identifier: a warning/firing number
# (W1352/26), an AIP D-/R-/P-/T-area (LS-R7, LS-D5A), or a NOTAM number (A1234/26).
_ID_RE = re.compile(r"^(W\d+/\d+|LS-[RDPT]\d+[A-Z]*|[A-Z]\d{4}/\d{2})\s")

# Altitude limit token: GND, UNL, REF AIP, a flight level, or "<m>m / <ft>ft".
_LIMIT = r"(?:GND|UNL|REF AIP|FL\d{2,3}|\d+m\s*/\s*\d+ ?ft)"

# One record, flattened to a single line. Centre point + radius are optional
# (some activations — e.g. a CTR — carry no centre/radius).
_ROW_RE = re.compile(
    r"^(?P<id>\S+)\s+(?P<validity>\d{4}\s*-\s*\d{4})\s+"
    r"(?P<lower>" + _LIMIT + r")\s+(?P<upper>" + _LIMIT + r")\s+"
    r"(?:(?P<clat>\d{6}N)\s+(?P<clon>\d{7}E)\s+"
    r"(?P<radius>[\d.]+KM\s*/\s*[\d.]+NM)\s+)?"
    r"(?P<rest>.*)$"
)

# Boilerplate lines (page header/footer, column titles) dropped before grouping.
_NOISE = (
    "Skyguide", "KOSIF", "Postfach", "CH-8602", "Version ", "DABS Date",
    "DABS on the web", "Firing-Nr", "AIP-Area", "NOTAM-Nr", "or FL)",
    "For detailed information", "New or changed", "MICAMS",
)

_NUMBER_RUN_RE = re.compile(r"[\d.]+")

# "DABS Date: 2026 JUN 19" — the bulletin's validity day (a header line, dropped
# from the records as noise but read here to check it against the flight date).
_DATE_RE = re.compile(r"DABS Date:\s*(\d{4})\s+([A-Za-z]{3})\s+(\d{1,2})")
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")

# More than this share of identifier-led blocks failing the row regex means the
# layout changed: the parse is not trustworthy -> "verify manually".
MAX_UNPARSED_RATIO = 0.10


def _radius_nm_token(text: str) -> str | None:
    """The number in front of the first "NM" in ``text``, e.g.
    "0.4KM / 0.2NM" -> "0.2" (None when there is none).

    Linear-time scan (Sonar S8786): visits maximal runs of digits/dots once and
    checks, after optional whitespace, for "NM". A malformed run such as "1.2.3NM"
    is returned whole, so float() still raises and the parse fails loudly instead
    of dropping a radius the proximity check depends on.
    """
    for m in _NUMBER_RUN_RE.finditer(text):
        i = m.end()
        while i < len(text) and text[i].isspace():
            i += 1
        if text.startswith("NM", i):
            return m.group()
    return None

# Proximity threshold: flag any DABS area whose centre is within this many NM
# of the planned track.  Change here to tune the policy; it is shown to the
# pilot in the briefing note so they always know what they're looking at.
TRACK_PROXIMITY_NM: float = 5.0

# Minimal Swiss aerodrome coordinates (decimal deg) for DABS proximity hints.
# Reference points only — used to flag nearby active areas, never for flight
# planning. Extend as needed; unknown ICAOs simply get no proximity check.
CH_AERODROMES: dict[str, tuple[float, float]] = {
    "LSGL": (46.5453, 6.6166),   # Lausanne / La Blécherette
    "LSGG": (46.2381, 6.1089),   # Genève
    "LSGS": (46.2196, 7.3267),   # Sion
    "LSGN": (46.9577, 6.8647),   # Neuchâtel
    "LSGP": (46.4108, 6.2547),   # La Côte / Prangins
    "LSGY": (46.7669, 6.6147),   # Yverdon
    "LSMP": (46.8432, 6.9150),   # Payerne (mil)
    "LSZB": (46.9141, 7.4971),   # Bern / Belp
    "LSZH": (47.4647, 8.5492),   # Zürich
    "LSZA": (46.0043, 8.9106),   # Lugano
    "LSZR": (47.4850, 9.5608),   # St. Gallen / Altenrhein
    "LSZG": (47.1816, 7.4170),   # Grenchen
    "LSZS": (46.5341, 9.8841),   # Samedan
    "LSME": (47.0899, 8.3047),   # Emmen (mil)
    "LSPN": (47.6075, 8.7672),   # Triengen — placeholder-grade; verify
}


@dataclass
class DabsArea:
    area: str  # e.g. "W1352/26", "LS-R7"
    validity_utc: str  # "0400 - 1800"
    lower_limit: str
    upper_limit: str
    remarks: str = ""
    center: tuple[float, float] | None = None  # (lat, lon) decimal degrees
    radius_nm: float | None = None

    # Back-compat alias: older callers/templates read `.location`.
    @property
    def location(self) -> str:
        return self.remarks


@dataclass
class DabsResult:
    areas: list[DabsArea] = field(default_factory=list)
    available: bool = False
    source: str | None = None
    # Identifier-led records that could not be parsed (0 = none lost). Non-zero
    # but under MAX_UNPARSED_RATIO keeps the result usable but never "all clear".
    unparsed_count: int = 0
    bulletin_date: date | None = None
    # Freshness, set by the caching wrapper (None for uncached providers).
    fetched_at: datetime | None = None
    from_cache: bool = False

    def hits_near_route(
        self, points: list[tuple[float, float]], threshold_nm: float = 10.0
    ) -> list[DabsArea]:
        """Areas whose centre is within (its radius + threshold) of any of the
        given reference points (typically the dep/dest/alternate aerodromes).

        Geometry vs the full track is a later refinement; per spec section 7.2
        the MVP flags areas near the route's reference points and otherwise lists
        them for the pilot to eyeball against the DABS chart. Areas with no
        centre point are never matched here (they still appear in the listing).
        """
        hits: list[DabsArea] = []
        for a in self.areas:
            if a.center is None:
                continue
            reach = (a.radius_nm or 0.0) + threshold_nm
            if any(_haversine_nm(a.center, p) <= reach for p in points):
                hits.append(a)
        return hits


class DabsProvider(Protocol):
    async def fetch(self) -> DabsResult: ...


class StubDabsProvider:
    """Offline placeholder. Always reports unavailable so the briefing shows a
    clear 'verify DABS manually' state. Used as the assembler default and in
    tests; production wires SkyBriefingDabsProvider."""

    async def fetch(self) -> DabsResult:
        return DabsResult(
            areas=[],
            available=False,
            source="DABS not retrieved (offline) — verify DABS manually.",
        )


class UnpublishedDabsProvider:
    """ETD is further out than the 'tomorrow' bulletin: nothing to fetch."""

    def __init__(self, etd: date) -> None:
        self.etd = etd
        self.which = "unpublished"
        self.cache_key = f"unpublished:{etd.isoformat()}"

    async def fetch(self) -> DabsResult:
        return DabsResult(
            areas=[],
            available=False,
            source=(f"DABS not yet published for {self.etd.isoformat()} "
                    "(only today's and tomorrow's bulletins exist) — verify manually later."),
        )


class SkyBriefingDabsProvider:
    """Fetches the public DABS PDF and parses its tabular restrictions."""

    def __init__(self, *, which: str = "today", timeout: float = 20.0,
                 expected_date: date | None = None) -> None:
        self.url = DABS_TOMORROW_URL if which == "tomorrow" else DABS_TODAY_URL
        self.which = which
        self.timeout = timeout
        self.expected_date = expected_date
        self.cache_key = f"{which}:{expected_date.isoformat() if expected_date else '-'}"

    async def fetch(self) -> DabsResult:
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            ) as client:
                resp = await client.get(self.url)
                resp.raise_for_status()
                data = resp.content
            ctype = resp.headers.get("content-type", "")
            if "pdf" not in ctype and data[:5] != b"%PDF-":
                raise ValueError(f"unexpected content-type {ctype!r}")
            # pdfplumber is sync + CPU-bound; keep the event loop free.
            parsed = await asyncio.to_thread(parse_dabs_document, data)
        except Exception as exc:  # noqa: BLE001 - network/HTTP/parse failure degrades to unavailable
            return DabsResult(
                areas=[],
                available=False,
                source=f"DABS source unavailable ({type(exc).__name__}) — verify manually.",
            )
        problem = validate_parsed(parsed, self.expected_date)
        if problem:
            return DabsResult(
                areas=[], available=False, bulletin_date=parsed.bulletin_date,
                source=f"DABS ({self.which}) not usable: {problem} — verify manually.",
            )
        stamp = datetime.now(UTC).strftime("%H:%MZ")
        extra = (f" · {parsed.unparsed} record(s) could not be parsed"
                 if parsed.unparsed else "")
        return DabsResult(
            areas=parsed.areas,
            available=True,
            unparsed_count=parsed.unparsed,
            bulletin_date=parsed.bulletin_date,
            source=(f"skybriefing.com DABS ({self.which}, {parsed.bulletin_date}) · "
                    f"{len(parsed.areas)} area(s){extra} · checked {stamp}"),
        )


# --- pure parsing ------------------------------------------------------------

@dataclass
class ParsedDabs:
    areas: list[DabsArea]
    bulletin_date: date | None = None
    blocks: int = 0        # identifier-led records found
    unparsed: int = 0      # of those, records the row regex rejected
    text_lines: int = 0    # non-boilerplate text lines in the whole PDF
    raw_chars: int = 0     # extracted text length (0 = image-only / empty PDF)


def parse_bulletin_date(text: str) -> date | None:
    m = _DATE_RE.search(text)
    if not m:
        return None
    mon = m.group(2).upper()
    if mon not in _MONTHS:
        return None
    try:
        return date(int(m.group(1)), _MONTHS.index(mon) + 1, int(m.group(3)))
    except ValueError:
        return None


def validate_parsed(parsed: ParsedDabs, expected_date: date | None) -> str | None:
    """Why a parse must not be trusted as "the DABS for the flight", or None.

    Pure policy (spec section 9: unparseable != clear airspace).
    """
    if parsed.raw_chars == 0:
        return "PDF contained no extractable text"
    if parsed.blocks == 0 or not parsed.areas:
        return ("no restriction records could be parsed from the PDF "
                "(layout change or empty bulletin)")
    if parsed.unparsed / parsed.blocks > MAX_UNPARSED_RATIO:
        return (f"{parsed.unparsed} of {parsed.blocks} records could not be parsed "
                "(layout change?)")
    if expected_date is not None:
        if parsed.bulletin_date is None:
            return "bulletin date not found, cannot confirm it matches the flight date"
        if parsed.bulletin_date != expected_date:
            return (f"bulletin is dated {parsed.bulletin_date.isoformat()}, "
                    f"flight date is {expected_date.isoformat()}")
    return None


def parse_dabs_document(data: bytes) -> ParsedDabs:
    """Parse DABS PDF bytes into areas plus the diagnostics needed to decide
    whether the parse can be trusted. Pure, no I/O."""
    import io

    import pdfplumber

    lines: list[str] = []
    raw = ""
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            raw += text
            lines.extend(_content_lines(text))

    areas: list[DabsArea] = []
    blocks = _group_blocks(lines)
    for block in blocks:
        area = _area_from_block(block)
        if area is not None:
            areas.append(area)
    return ParsedDabs(
        areas=areas,
        bulletin_date=parse_bulletin_date(raw),
        blocks=len(blocks),
        unparsed=len(blocks) - len(areas),
        text_lines=len(lines),
        raw_chars=len(raw.strip()),
    )


def parse_dabs_pdf(data: bytes) -> list[DabsArea]:
    """Parse the tabular restrictions from DABS PDF bytes. Pure, no I/O."""
    return parse_dabs_document(data).areas


def _content_lines(text: str) -> list[str]:
    """Stripped, non-empty lines of one page with the boilerplate dropped."""
    out: list[str] = []
    for raw in text.splitlines():
        s = raw.strip()
        if s and not any(n in s for n in _NOISE):
            out.append(s)
    return out


def _group_blocks(lines: list[str]) -> list[str]:
    """Group wrapped lines into one flattened record per identifier."""
    blocks: list[str] = []
    cur: str | None = None
    for ln in lines:
        if _ID_RE.match(ln):
            if cur is not None:
                blocks.append(cur)
            cur = ln
        elif cur is not None:
            cur += " " + ln
    if cur is not None:
        blocks.append(cur)
    return blocks


def _area_from_block(block: str) -> DabsArea | None:
    m = _ROW_RE.match(block)
    if not m:
        return None
    g = m.groupdict()
    center = None
    radius_nm = None
    if g.get("clat") and g.get("clon"):
        center = (_dms_to_deg(g["clat"]), _dms_to_deg(g["clon"]))
    if g.get("radius"):
        token = _radius_nm_token(g["radius"])
        if token is not None:
            radius_nm = float(token)
    return DabsArea(
        area=g["id"],
        validity_utc=re.sub(r"\s+", " ", g["validity"]).strip(),
        lower_limit=g["lower"].strip(),
        upper_limit=g["upper"].strip(),
        remarks=re.sub(r"\s+", " ", g["rest"]).strip(),
        center=center,
        radius_nm=radius_nm,
    )


def _dms_to_deg(token: str) -> float:
    """'463259N' or '0063411E' (DDMMSS + hemisphere) -> signed decimal degrees."""
    hemi = token[-1]
    digits = token[:-1]
    # Longitude tokens are zero-padded to 7 digits (DDDMMSS); latitude to 6.
    sec = int(digits[-2:])
    minute = int(digits[-4:-2])
    deg = int(digits[:-4])
    val = deg + minute / 60 + sec / 3600
    if hemi in ("S", "W"):
        val = -val
    return round(val, 5)


def _haversine_nm(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * 3440.065 * math.asin(math.sqrt(h))  # earth radius in NM


def _point_to_segment_nm(
    p: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
) -> float:
    """Minimum distance (NM) from point *p* to the great-circle segment *a→b*.

    Approximation approach (appropriate at the distances involved — Swiss DABS
    areas are at most a few hundred NM from any Swiss route):

    1. Project *p* onto the infinite great-circle line through *a* and *b* via
       the cross-track distance formula.
    2. If the foot of the perpendicular lies *between* a and b (checked via the
       along-track distance), return the absolute cross-track distance.
    3. Otherwise return the minimum of the two endpoint distances.

    This is the standard spherical XTD/ATD approach (Aviation Formulary §10).
    """
    R = 3440.065  # earth radius in NM

    # Angular distance from A to P, and bearing from A to P / A to B.
    d_ap = _haversine_nm(a, p) / R  # in radians (angular)
    brg_ap = math.radians(_initial_bearing_deg(a, p))
    brg_ab = math.radians(_initial_bearing_deg(a, b))

    # Cross-track distance (signed; we want absolute).
    xtd = math.asin(math.sin(d_ap) * math.sin(brg_ap - brg_ab))  # radians
    xtd_nm = abs(xtd) * R

    # Along-track distance from A to the foot of the perpendicular.
    atd = math.acos(math.cos(d_ap) / math.cos(xtd))  # radians
    atd_nm = atd * R

    # Segment length A→B.
    d_ab_nm = _haversine_nm(a, b)

    if 0.0 <= atd_nm <= d_ab_nm:
        # Foot is between A and B — cross-track distance is the closest point.
        return xtd_nm
    # Foot is outside the segment; nearest endpoint wins.
    return min(_haversine_nm(p, a), _haversine_nm(p, b))


def _initial_bearing_deg(
    a: tuple[float, float], b: tuple[float, float]
) -> float:
    """True initial bearing from *a* to *b* in degrees [0, 360)."""
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dlon = lon2 - lon1
    y = math.sin(dlon) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return math.degrees(math.atan2(y, x)) % 360.0


def min_dist_to_track(
    point: tuple[float, float],
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
) -> float | None:
    """Minimum distance (NM) from *point* to a polyline defined by *segments*.

    Each segment is ((lat_a, lon_a), (lat_b, lon_b)).  Returns ``None`` when
    the track is empty (manual entry — no coordinates available).
    """
    if not segments:
        return None
    return min(_point_to_segment_nm(point, a, b) for a, b in segments)
