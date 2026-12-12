"""One-page PDF briefing sheet (spec sections 1 and 3).

Pins three things: a typical briefing fits one A4 page at full size; a heavy
but realistic briefing still fits one page (denser layout); and the fit loop
never drops content — an extreme briefing runs onto a second page instead.
Skipped when WeasyPrint's native libraries (pango/cairo) are missing, unless
MYEASYVFR_REQUIRE_PDF is set (CI), where a missing library is a failure.
"""

import io
import os
from datetime import UTC
from pathlib import Path

import pdfplumber
import pytest
from flight_helpers import daytime_demo_flight as demo_flight
from flight_helpers import daytime_etd

from app.assemble.briefing import assemble_briefing
from app.config_loader import get_aircraft_profile, get_minima_profile
from app.ingest.dabs import DabsArea, DabsResult
from app.ingest.route_import import parse_route_file
from app.models.flight import Leg
from app.models.weather import CloudLayer, MetarDecoded
from app.render.pdf import FIT_LEVELS, _render_fitted, render_html, render_pdf
from tests.taf_fixtures import covering_taf

try:
    from weasyprint import HTML
except OSError:  # native libs missing (e.g. no pango): HTML/JSON still work
    if os.getenv("MYEASYVFR_REQUIRE_PDF"):
        raise
    pytest.skip("WeasyPrint native libraries unavailable", allow_module_level=True)

FPL = Path(__file__).resolve().parent / "fixtures" / "ForeFlightNew.fpl"


class FakeWeather:
    def __init__(self, metars=(), tafs=()):
        self._m, self._t = list(metars), list(tafs)

    async def metars(self, icaos):
        return self._m

    async def tafs(self, icaos):
        return self._t


class FakeDabs:
    def __init__(self, areas):
        self._areas = areas

    async def fetch(self):
        return DabsResult(areas=self._areas, available=True, source="DABS (test fixture)")


def _areas(n: int) -> list[DabsArea]:
    return [
        DabsArea(f"LS-R{i}", "0700 - 1600", "GND", f"{3000 + i * 100}ft AMSL",
                 remarks="Military flying activity; see DABS chart for lateral limits.",
                 center=(46.3 + i * 0.01, 6.8 + i * 0.02), radius_nm=2.5)
        for i in range(n)
    ]


async def _briefing(flight, weather, dabs=None):
    return await assemble_briefing(
        flight, get_aircraft_profile(flight.aircraft_profile_id),
        get_minima_profile(flight.minima_profile_id),
        weather_provider=weather, dabs_provider=dabs,
    )


def _heavy_flight():
    """Real 12-leg LSGL→LIRI ForeFlight route with an alternate."""
    flight = demo_flight()
    imported = parse_route_file(FPL.read_bytes(), FPL.name)
    legs = [Leg(**{k: v for k, v in leg.model_dump().items() if k in Leg.model_fields})
            for leg in imported.legs]
    route = flight.route.model_copy(update={
        "legs": legs, "departure": "LSGL", "destination": "LIRI", "alternate": "LIRN"})
    return flight.model_copy(update={"route": route, "fuel_usg": 48})


def _heavy_weather():
    metars = [
        MetarDecoded(icao=icao, raw=f"{icao} 261150Z 24012G22KT 9000 -RA BKN025", visibility_km=9,
                     wind_dir_deg=240, wind_speed_kt=12, wind_gust_kt=22, phenomena=["RA"],
                     clouds=[CloudLayer(cover="BKN", base_ft_agl=2500)], qnh_hpa=1012)
        for icao in ("LSGL", "LIRI", "LIRN")
    ]
    # Decoded TAFs covering the flight window (one "within minima" row each).
    tafs = [covering_taf(i, daytime_etd(), "24008KT 9999 SCT040")
            for i in ("LSGL", "LIRI", "LIRN")]
    return FakeWeather(metars, tafs)


def _pages_text(pdf: bytes) -> tuple[int, str]:
    doc = pdfplumber.open(io.BytesIO(pdf))
    return len(doc.pages), "\n".join(p.extract_text() or "" for p in doc.pages)


async def test_demo_briefing_fits_one_page_at_full_size():
    from datetime import datetime

    good = MetarDecoded(icao="LSGS", raw="x", visibility_km=10, wind_dir_deg=250,
                        wind_speed_kt=5, clouds=[], qnh_hpa=1018,
                        observed=datetime.now(UTC))
    b = await _briefing(demo_flight(),
                        FakeWeather([good], [covering_taf("LSGS", daytime_etd())]))
    document, level = _render_fitted(HTML, b, None)
    assert len(document.pages) == 1
    # Full-size type (dropping the clickable resource links is acceptable on paper).
    assert FIT_LEVELS[level]["scale"] == 1.0, "a typical briefing should not need smaller type"
    pages, text = _pages_text(document.write_pdf())
    assert pages == 1
    for s in b.sections:
        assert s.title in text
    assert "DEMO DATA" in text
    assert "page 1 / 1" in text
    # LSGL issues no METAR, and NOTAM and DABS are unavailable in this
    # fixture: the header names all three.
    assert "Not checked: Weather & VFR minima, DABS, NOTAM" in text
    assert "INCOMPLETE" in text


async def test_verified_profile_line_keeps_the_sheet_on_one_page():
    """The admin verification line (who, when, against what) is printed."""
    from datetime import datetime

    profile = get_aircraft_profile(demo_flight().aircraft_profile_id).model_copy(update={
        "verified": True, "verified_by": "admin@example.com",
        "verified_at": datetime(2026, 12, 3, 9, 0, tzinfo=UTC),
        "verified_source": "TEST FAKE AFM rev. 0 + weighing report FAKE"})
    flight = demo_flight()
    b = await assemble_briefing(flight, profile, get_minima_profile(flight.minima_profile_id),
                                weather_provider=FakeWeather(), dabs_provider=None)
    pages, text = _pages_text(render_pdf(b))
    assert pages == 1
    compact = " ".join(text.split())
    assert "Verified by admin@example.com on 2026-12-03" in compact
    assert "DEMO DATA" not in text


async def test_heavy_briefing_still_fits_one_page_without_dropping_rows():
    """12 legs, 3 stations with TAFs, 10 active DABS areas."""
    b = await _briefing(_heavy_flight(), _heavy_weather(), FakeDabs(_areas(10)))
    pages, text = _pages_text(render_pdf(b))
    assert pages == 1
    for s in b.sections:
        assert s.title in text
    for i in range(10):
        assert f"LS-R{i}" in text
    assert "LIRN (altn) visibility" in text
    assert "WCA" in text
    assert "MARTIGNY" in text  # nav log column table with all legs
    assert b.disclaimer[:40] in text


async def test_overflow_keeps_every_row_on_a_second_page():
    """Content is never dropped or truncated to force one page."""
    b = await _briefing(_heavy_flight(), _heavy_weather(), FakeDabs(_areas(45)))
    document, level = _render_fitted(HTML, b, None)
    assert level == len(FIT_LEVELS) - 1
    pages, text = _pages_text(document.write_pdf())
    assert pages == 2
    for i in range(45):
        assert f"LS-R{i}\n" in text or f"LS-R{i} " in text
    assert "Fuel" in text
    assert b.disclaimer[:40] in text


async def test_demo_pdf_badge_says_not_a_verdict():
    b = await _briefing(demo_flight(), FakeWeather([], []))
    assert b.demo_data is True
    html = render_html(b)
    assert "DEMO — not a verdict" in html
    assert 'class="badge OK">OK' not in html
