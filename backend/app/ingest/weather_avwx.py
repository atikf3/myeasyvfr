"""Weather ingestion (spec section 7.1). Layer B — behind the WeatherProvider
interface so the source is swappable (aviationweather.gov today; CheckWX / AVWX /
MeteoSwiss OGD later).

Default provider: aviationweather.gov Data API (free, no key, decoded JSON).
  METAR: https://aviationweather.gov/api/data/metar?ids=LSGL,LSGG&format=json
  TAF:   https://aviationweather.gov/api/data/taf?ids=...&format=json

The provider maps the raw decoded JSON onto the normalised models.weather shapes
the minima engine expects. On any network/parse failure it returns an empty list
so the briefing degrades to a clear "verify manually" state (spec section 9),
never a fabricated OK.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime, timedelta
from typing import Protocol

import httpx

from ..models.weather import CloudLayer, MetarDecoded, TafDecoded, TafGroup

AVWX_BASE = "https://aviationweather.gov/api/data"
SM_TO_KM = 1.60934
USER_AGENT = "myEasyVFR/0.1 (Swiss VFR briefing; contact: club)"


class WeatherProvider(Protocol):
    async def metars(self, icaos: list[str]) -> list[MetarDecoded]: ...
    async def tafs(self, icaos: list[str]) -> list[TafDecoded]: ...


# --- parsing helpers ---------------------------------------------------------

# Groups that end the observation body of a METAR: trend forecasts and remarks.
# Anything after them (e.g. "BECMG CAVOK") is a forecast, not the observation.
_TREND_MARKERS = frozenset({"BECMG", "TEMPO", "NOSIG", "RMK"})
_METRIC_VIS = re.compile(r"(\d{4})(NDV)?")
_VV = re.compile(r"VV(\d{3}|///)")
_SKY_SIMPLE = frozenset({"CAVOK", "NSC", "SKC", "CLR", "NCD"})
_SKY_LAYER = re.compile(r"(?:FEW|SCT|BKN|OVC)(?:\d{3}|///).*")


def _is_sky_token(tok: str) -> bool:
    """A sky-condition group: clear-sky code, cloud layer (FEW/SCT/BKN/OVC) or VV."""
    return (
        tok in _SKY_SIMPLE
        or _SKY_LAYER.fullmatch(tok) is not None
        or _VV.fullmatch(tok) is not None
    )


def _metar_body(raw: str | None) -> list[str]:
    """Tokens of the observation itself, with trend groups and remarks removed."""
    body: list[str] = []
    for tok in (raw or "").split():
        if tok in _TREND_MARKERS:
            break
        body.append(tok)
    return body


def _parse_visibility_km(value, raw: str | None = None) -> float | None:
    """Best-effort visibility in km.

    aviationweather's `visib` is US-centric statute miles and caps at "6+" for
    anything ≥6 SM, which badly under-reports European CAVOK / 9999 (≥10 km) and
    would produce false NOGO verdicts. So we prefer the metric visibility group
    from the raw European METAR when present:
      - CAVOK / 9999 -> 10.0 km (the "≥10 km" cap; we never claim more)
      - a standalone 4-digit metre group (e.g. 8000) -> km
    Only the observation body is read: a trend such as "BECMG CAVOK" or
    "TEMPO 9999" is a forecast and must never stand in for the observed value.
    Falling back to the decoded statute-mile value only when the raw has neither.
    """
    for tok in _metar_body(raw):
        if tok == "CAVOK":
            return 10.0
        # Visibility in metres is a bare 4-digit token (optionally NDV); wind
        # ends KT, time Z, QNH starts Q, so a lone \d{4} is the visibility group.
        m = _METRIC_VIS.fullmatch(tok)
        if m:
            metres = int(m.group(1))
            return 10.0 if metres >= 9999 else round(metres / 1000, 1)

    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(value * SM_TO_KM, 1)
    m = re.search(r"[\d.]+", str(value))
    if not m:
        return None
    return round(float(m.group()) * SM_TO_KM, 1)


def _int_or_none(value) -> int | None:
    try:
        return None if value is None or value == "" else int(float(value))
    except (TypeError, ValueError):
        return None


def _parse_clouds(raw_clouds) -> list[CloudLayer]:
    out: list[CloudLayer] = []
    for c in raw_clouds or []:
        if not isinstance(c, dict):
            continue
        cover = str(c.get("cover") or "").upper()
        if cover in ("", "SKC", "CLR", "NSC", "NCD", "CAVOK"):
            continue
        out.append(CloudLayer(cover=cover, base_ft_agl=_int_or_none(c.get("base"))))
    return out


def _apply_vertical_visibility(clouds: list[CloudLayer], body: list[str]) -> list[CloudLayer]:
    """Vertical visibility (VVnnn) is a ceiling at nnn x 100 ft.

    aviationweather encodes it as cover "OVX"; the raw VV group is authoritative
    for the height. "VV///" (height not measured) leaves the base unknown, which
    the minima engine treats as INCOMPLETE rather than "no ceiling".
    """
    vv = next((m for m in map(_VV.fullmatch, body) if m), None)
    if vv is None:
        return clouds
    base = None if vv.group(1) == "///" else int(vv.group(1)) * 100
    ovx = [c for c in clouds if c.cover in ("OVX", "VV")]
    if ovx:
        for c in ovx:
            c.base_ft_agl = base
        return clouds
    return [*clouds, CloudLayer(cover="VV", base_ft_agl=base)]


def _clouds_reported(raw_clouds, body: list[str]) -> bool:
    """True if the report stated the sky condition at all (incl. clear sky)."""
    if isinstance(raw_clouds, list) and any(isinstance(c, dict) for c in raw_clouds):
        return True
    return any(_is_sky_token(tok) for tok in body)


def _parse_phenomena(wx_string) -> list[str]:
    """Tokenise wxString into present-weather codes, stripping intensity/proximity."""
    if not wx_string:
        return []
    codes: list[str] = []
    for token in str(wx_string).split():
        code = token.lstrip("+-").removeprefix("VC")
        if code:
            codes.append(code.upper())
    return codes


def _parse_obstime(value) -> datetime | None:
    if value is None:
        return None
    try:
        # API gives epoch seconds (obsTime) or ISO (receiptTime).
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=UTC)
        return datetime.fromisoformat(str(value))
    except (ValueError, OSError, OverflowError):
        return None


def decode_metar(d: dict) -> MetarDecoded:
    raw = str(d.get("rawOb") or d.get("raw_text") or "")
    body = _metar_body(raw)
    wdir = d.get("wdir")
    variable = str(wdir).upper() == "VRB" or any(
        re.fullmatch(r"VRB\d{2,3}(G\d{2,3})?(KT|MPS)", tok) for tok in body
    )
    return MetarDecoded(
        icao=d.get("icaoId") or d.get("station_id") or "",
        raw=raw,
        observed=_parse_obstime(d.get("obsTime") or d.get("receiptTime")),
        wind_dir_deg=None if variable else _num(wdir),
        wind_speed_kt=_num(d.get("wspd")),
        wind_gust_kt=_num(d.get("wgst")),
        wind_variable=variable,
        visibility_km=_parse_visibility_km(d.get("visib"), raw),
        clouds=_apply_vertical_visibility(_parse_clouds(d.get("clouds")), body),
        clouds_reported=_clouds_reported(d.get("clouds"), body),
        phenomena=_parse_phenomena(d.get("wxString")),
        qnh_hpa=_num(d.get("altim")),
        temp_c=_num(d.get("temp")),
        dewpoint_c=_num(d.get("dewp")),
        flight_category=d.get("fltCat"),
        elevation_ft=_metres_to_ft(_num(d.get("elev"))),
    )


def _metres_to_ft(metres: float | None) -> float | None:
    """Station elevation: aviationweather.gov gives `elev` in metres."""
    return None if metres is None else metres * 3.28084


def _num(value) -> float | None:
    """Coerce to float; 'wdir' can be the string 'VRB' for variable wind."""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    # "nan"/"inf" parse as floats but are not readings: treat as missing.
    return number if math.isfinite(number) else None


# --- TAF ---------------------------------------------------------------------
#
# The TAF is decoded from its raw text, purely (no provider-specific structure,
# so a CheckWX / AVWX / MeteoSwiss OGD provider can reuse it). The raw TAF
# carries the metric visibility and every change group; the provider's
# validity / issue time only anchors the DDHH groups to a month and year.

_TAF_PREFIXES = frozenset({"TAF", "AMD", "COR", "RTD"})
_TAF_END = frozenset({"RMK"})
_DDHH_PAIR = re.compile(r"(\d{2})(\d{2})/(\d{2})(\d{2})")
_FM = re.compile(r"FM(\d{2})(\d{2})(\d{2})")
_PROB = re.compile(r"PROB(30|40)")
_ISSUE = re.compile(r"\d{6}Z")
_WIND = re.compile(r"(\d{3}|VRB)(\d{2,3})(?:G(\d{2,3}))?(KT|MPS)")
_SM_VIS = re.compile(r"P?(\d+)SM")
_TEMP_GROUP = re.compile(r"T[XN]M?\d{2}/\d{4}Z")
_CLOUD = re.compile(r"(FEW|SCT|BKN|OVC)(\d{3}|///)(?:CB|TCU|///)?")
_WX = re.compile(r"[+-]?(?:VC)?(?:MI|BC|PR|DR|BL|SH|TS|FZ)?"
                 r"(?:DZ|RA|SN|SG|IC|PL|GR|GS|UP|BR|FG|FU|VA|DU|SA|HZ|PO|SQ|FC|SS|DS)*")
_CLEAR_SKY = frozenset({"NSC", "SKC", "CLR", "NCD"})
MPS_TO_KT = 1.94384


def _resolve_ddhh(day: int, hour: int, minute: int, ref: datetime) -> datetime | None:
    """A TAF day/hour(/minute) as a UTC datetime: of the candidates in the
    month of ``ref``, the month before and the month after, the one closest
    to ``ref``. Hour 24 is midnight at the end of that day."""
    best: datetime | None = None
    for month_shift in (-1, 0, 1):
        month_index = ref.year * 12 + ref.month - 1 + month_shift
        try:
            cand = (datetime(month_index // 12, month_index % 12 + 1, day, 0, minute,
                             tzinfo=UTC)
                    + timedelta(hours=hour))
        except (ValueError, OverflowError):
            continue
        if best is None or abs(cand - ref) < abs(best - ref):
            best = cand
    return best


def _period(tok: str, ref: datetime) -> tuple[datetime, datetime] | None:
    """A DDHH/DDHH period; None if the token is not one (or is reversed)."""
    m = _DDHH_PAIR.fullmatch(tok)
    if not m:
        return None
    d1, h1, d2, h2 = (int(g) for g in m.groups())
    start = _resolve_ddhh(d1, h1, 0, ref)
    end = _resolve_ddhh(d2, h2, 0, start) if start else None
    if start is None or end is None or end < start:
        return None
    return start, end


def _taf_wind(group: dict, m: re.Match) -> None:
    factor = MPS_TO_KT if m.group(4) == "MPS" else 1.0
    variable = m.group(1) == "VRB"
    group["wind_variable"] = variable
    group["wind_dir_deg"] = None if variable else float(m.group(1))
    group["wind_speed_kt"] = float(round(int(m.group(2)) * factor))
    group["wind_gust_kt"] = float(round(int(m.group(3)) * factor)) if m.group(3) else None


def _taf_visibility(tok: str) -> float | None:
    """Prevailing visibility in km from a metre group (9999 -> 10) or SM."""
    m = _METRIC_VIS.fullmatch(tok)
    if m:
        metres = int(m.group(1))
        return 10.0 if metres >= 9999 else round(metres / 1000, 1)
    sm = _SM_VIS.fullmatch(tok)
    return round(int(sm.group(1)) * SM_TO_KM, 1) if sm else None


def _taf_sky(group: dict, tok: str) -> bool:
    """Apply a sky token (layer, VV, clear-sky code); False if it is not one."""
    if tok in _CLEAR_SKY:
        group["clouds_reported"] = True
        return True
    cloud, vv = _CLOUD.fullmatch(tok), _VV.fullmatch(tok)
    if cloud:
        cover, height = cloud.group(1), cloud.group(2)
    elif vv:
        cover, height = "VV", vv.group(1)
    else:
        return False
    base = None if height == "///" else int(height) * 100
    group["clouds"].append(CloudLayer(cover=cover, base_ft_agl=base))
    group["clouds_reported"] = True
    return True


def _taf_weather(group: dict, tok: str) -> None:
    """NSW (weather ends) or a present-weather group; anything else ignored."""
    if tok == "NSW":
        group["phenomena_reported"] = True
        return
    codes = _parse_phenomena(tok) if _WX.fullmatch(tok) else []
    if codes:
        group["phenomena"].extend(codes)
        group["phenomena_reported"] = True


def _taf_element(group: dict, tok: str) -> None:
    """Apply one element token of a TAF group; unknown tokens are ignored."""
    wind = _WIND.fullmatch(tok)
    vis = _taf_visibility(tok)
    if wind:
        _taf_wind(group, wind)
    elif tok == "CAVOK":
        # Visibility >= 10 km, no cloud below 5000 ft / no CB, no significant wx.
        group.update(visibility_km=10.0, clouds_reported=True, phenomena_reported=True)
    elif vis is not None:
        group["visibility_km"] = vis
    elif not (_taf_sky(group, tok) or _TEMP_GROUP.fullmatch(tok)):
        _taf_weather(group, tok)


def _new_group(kind: str, label: str, start, end, probability=None) -> dict:
    return {"kind": kind, "label": label, "valid_from": start, "valid_to": end,
            "probability": probability, "clouds": [], "phenomena": [],
            "clouds_reported": False, "phenomena_reported": False}


def _taf_header(tokens: list[str]) -> int:
    """Index of the validity period token (after TAF/AMD, ICAO, issue time)."""
    i = 0
    while i < len(tokens) and tokens[i] in _TAF_PREFIXES:
        i += 1
    i += 1  # ICAO
    if i < len(tokens) and _ISSUE.fullmatch(tokens[i]):
        i += 1
    return i


def _change_group(tokens: list[str], i: int, ref: datetime) -> tuple[dict | None, int]:
    """A change-group header at ``tokens[i]``: (group, next index), or
    (None, i) when the token is an element, not a header."""
    tok = tokens[i]
    fm = _FM.fullmatch(tok)
    if fm:
        start = _resolve_ddhh(int(fm.group(1)), int(fm.group(2)), int(fm.group(3)), ref)
        if start is None:
            raise ValueError(f"TAF FM group with an invalid time: {tok}")
        return _new_group("FM", tok, start, None), i + 1
    prob = _PROB.fullmatch(tok)
    if not prob and tok not in ("BECMG", "TEMPO"):
        return None, i
    kind, probability, label, j = tok, None, tok, i + 1
    if prob:
        kind, probability = "PROB", int(prob.group(1))
        if j < len(tokens) and tokens[j] == "TEMPO":
            kind, label, j = "TEMPO", f"{tok} TEMPO", j + 1
    period = _period(tokens[j], ref) if j < len(tokens) else None
    if period is None:
        raise ValueError(f"TAF change group without a valid period: {label}")
    return _new_group(kind, f"{label} {tokens[j]}", *period, probability), j + 1


def _close_segments(groups: list[dict], valid_to: datetime) -> None:
    """BASE runs to the first FM, each FM to the next FM (or the TAF end)."""
    segments = [g for g in groups if g["kind"] in ("BASE", "FM")]
    for seg, nxt in zip(segments, [*segments[1:], None], strict=True):
        seg["valid_to"] = nxt["valid_from"] if nxt else valid_to


def parse_taf_groups(
    raw: str, ref: datetime | None
) -> tuple[list[TafGroup], tuple[datetime, datetime] | None]:
    """Decode a raw TAF into its groups (BASE first) and its validity period.

    ``ref`` (the provider's validity start or issue time) anchors the DDHH
    groups. Returns ([], None) for an empty, NIL or cancelled TAF or without
    ``ref``; raises ValueError on a malformed one. Either way the caller keeps
    the TAF without groups, which the minima engine reports as INCOMPLETE.
    """
    tokens = raw.replace("=", " ").split()
    i = _taf_header(tokens)
    if ref is None or i >= len(tokens) or {"NIL", "CNL"} & set(tokens):
        return [], None
    validity = _period(tokens[i], ref)
    if validity is None:
        raise ValueError("TAF without a valid validity period")
    groups = [_new_group("BASE", f"BASE {tokens[i]}", validity[0], None)]
    i += 1
    while i < len(tokens) and tokens[i] not in _TAF_END:
        new, i_next = _change_group(tokens, i, validity[0])
        if new is None:
            _taf_element(groups[-1], tokens[i])
            i_next = i + 1
        else:
            groups.append(new)
        i = i_next
    _close_segments(groups, validity[1])
    return [TafGroup(**g) for g in groups], validity


def decode_taf(d: dict) -> TafDecoded:
    """Map a provider TAF record; the raw text is decoded into groups.

    An undecodable TAF keeps ``groups=[]`` (INCOMPLETE in the engine). When
    the raw TAF decodes, its own validity period is used, so the groups and
    the period always agree.
    """
    raw = str(d.get("rawTAF") or d.get("raw_text") or "")
    issued = _parse_obstime(d.get("issueTime"))
    valid_from = _parse_obstime(d.get("validTimeFrom"))
    valid_to = _parse_obstime(d.get("validTimeTo"))
    groups: list[TafGroup] = []
    try:
        groups, validity = parse_taf_groups(raw, valid_from or issued)
    except (ValueError, TypeError, OverflowError):
        validity = None
    if validity is not None:
        valid_from, valid_to = validity
    return TafDecoded(
        icao=d.get("icaoId") or d.get("station_id") or "",
        raw=raw,
        issued=issued,
        valid_from=valid_from,
        valid_to=valid_to,
        groups=groups,
    )


# Errors a malformed upstream item can raise while decoding (pydantic's
# ValidationError is a ValueError).
_DECODE_ERRORS = (ValueError, TypeError, AttributeError, KeyError, OverflowError)


def _decode_all(decode, items: list) -> list:
    """Decode each upstream item; a malformed one is dropped, never raised.

    Dropping it leaves that station without a report, which the minima engine
    shows as "no METAR — verify manually" (INCOMPLETE), so one bad record from
    the provider can neither crash the briefing nor pass silently.
    """
    out = []
    for item in items:
        try:
            out.append(decode(item))
        except _DECODE_ERRORS:
            continue
    return out


# --- provider ----------------------------------------------------------------

class AviationWeatherProvider:
    """aviationweather.gov client. Returns [] on failure (caller marks unavailable)."""

    def __init__(self, base_url: str = AVWX_BASE, timeout: float = 10.0):
        self.base_url = base_url
        self.timeout = timeout

    async def _fetch(self, kind: str, icaos: list[str]) -> list[dict]:
        if not icaos:
            return []
        params = {"ids": ",".join(icaos), "format": "json"}
        headers = {"User-Agent": USER_AGENT}
        async with httpx.AsyncClient(timeout=self.timeout, headers=headers) as client:
            resp = await client.get(f"{self.base_url}/{kind}", params=params)
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []

    async def metars(self, icaos: list[str]) -> list[MetarDecoded]:
        try:
            raw = await self._fetch("metar", icaos)
        except (httpx.HTTPError, ValueError):
            return []
        return _decode_all(decode_metar, raw)

    async def tafs(self, icaos: list[str]) -> list[TafDecoded]:
        try:
            raw = await self._fetch("taf", icaos)
        except (httpx.HTTPError, ValueError):
            return []
        return _decode_all(decode_taf, raw)
