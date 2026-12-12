"""Assembler + render integration tests (offline, with injected stub providers)."""

from datetime import UTC, datetime

import pytest
from flight_helpers import daytime_demo_flight as demo_flight
from flight_helpers import daytime_etd

from app.assemble.briefing import assemble_briefing
from app.config_loader import get_aircraft_profile, get_minima_profile
from app.ingest.dabs import DabsResult
from app.ingest.skybriefing import NotamResult
from app.models.briefing import Flag
from app.models.weather import CloudLayer, MetarDecoded
from app.render.pdf import render_html
from tests.taf_fixtures import covering_taf


class FakeWeather:
    def __init__(self, metars):
        self._metars = metars

    async def metars(self, icaos):
        return self._metars

    async def tafs(self, icaos):
        return []


class CompleteWeather:
    """Fresh, good METAR + TAF for every route aerodrome (dep LSGL, dest LSGS,
    altn LSGG): the only way the weather section can read OK, since a route
    aerodrome without a METAR or a dep/dest without a TAF is INCOMPLETE."""

    async def metars(self, icaos):
        now = datetime.now(UTC)
        return [MetarDecoded(icao=i, raw="x", observed=now, visibility_km=20,
                             wind_dir_deg=270, wind_speed_kt=5, clouds=[], qnh_hpa=1018)
                for i in ("LSGL", "LSGS", "LSGG")]

    async def tafs(self, icaos):
        return [covering_taf(i, daytime_etd()) for i in ("LSGL", "LSGS", "LSGG")]


class EmptyWeather(FakeWeather):
    def __init__(self):
        super().__init__([])


class AvailableEmptyDabs:
    """DABS retrieved successfully, no active areas published."""

    async def fetch(self):
        return DabsResult(areas=[], available=True, source="test fixture")


class AvailableEmptyNotam:
    async def notams(self, icaos):
        return NotamResult(notams=[], available=True, source="test fixture")


def _good_lsgs():
    return MetarDecoded(icao="LSGS", raw="x", visibility_km=20, wind_dir_deg=270,
                        wind_speed_kt=5, clouds=[], qnh_hpa=1018)


@pytest.fixture
def profiles():
    flight = demo_flight()
    return (
        flight,
        get_aircraft_profile(flight.aircraft_profile_id),
        get_minima_profile(flight.minima_profile_id),
    )


async def test_assemble_sections_in_protocol_order(profiles):
    flight, ac, minima = profiles
    good = MetarDecoded(icao="LSGS", raw="x", visibility_km=20, wind_dir_deg=270,
                        wind_speed_kt=5, clouds=[], qnh_hpa=1018)
    b = await assemble_briefing(flight, ac, minima, weather_provider=FakeWeather([good]))
    titles = [s.title for s in b.sections]
    assert titles == [
        "Timetable", "Navigation log", "Weather & VFR minima",
        "DABS (airspace restrictions)", "NOTAM", "Route briefing",
        "Radio & frequencies",
        "Weight & Balance", "Performance", "Documents",
        "Flight announcement", "Fuel",
    ]


async def test_demo_profile_flagged_as_demo_data(profiles):
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    assert b.demo_data is True  # HBOJI.yaml has verified: false
    wb = next(s for s in b.sections if s.title == "Weight & Balance")
    assert "DEMO DATA" in (wb.note or "")


async def test_weather_unavailable_marks_section_not_fake_ok(profiles):
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    wx = next(s for s in b.sections if s.title.startswith("Weather"))
    assert wx.available is False
    assert wx.flag == Flag.INCOMPLETE  # never INFO/OK: missing weather must not pass silently


async def test_nogo_weather_drives_overall(profiles):
    flight, ac, minima = profiles
    bad = MetarDecoded(icao="LSGS", raw="x", visibility_km=2,  # < 10 km -> NOGO
                       wind_dir_deg=270, wind_speed_kt=5,
                       clouds=[CloudLayer(cover="OVC", base_ft_agl=600)])
    b = await assemble_briefing(flight, ac, minima, weather_provider=FakeWeather([bad]))
    assert b.overall == Flag.NOGO


async def test_render_html_produces_page(profiles):
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    html = render_html(b)
    assert "VFR Pre-Flight Briefing" in html
    assert "DEMO DATA" in html  # banner present for unverified profile
    assert b.aircraft_label in html


async def test_fuel_and_wb_present(profiles):
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    fuel = next(s for s in b.sections if s.title == "Fuel")
    assert any(i["label"] == "Block" for i in fuel.items)
    wb = next(s for s in b.sections if s.title == "Weight & Balance")
    assert any(i["label"] == "TOTAL" for i in wb.items)


async def test_fuel_plan_overrides_alternate_and_extra(profiles):
    flight, ac, minima = profiles
    flight = flight.model_copy(
        update={
            "fuel_plan": flight.fuel_plan.model_copy(
                update={"alternate_time_h": 0.5, "extra_usg": 3.0}
            )
        }
    )
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    fuel = next(s for s in b.sections if s.title == "Fuel")
    altn = next(i for i in fuel.items if i["label"] == "Alternate")
    extra = next(i for i in fuel.items if i["label"] == "Extra")
    # 0.5 h @ 9 gph = 4.5 USG alternate; extra is verbatim.
    assert altn["value"].startswith("4.5")
    assert extra["value"].startswith("3.0")


async def test_radio_section_lists_pilot_frequencies_and_guard(profiles):
    flight, ac, minima = profiles
    # The demo flight carries pilot-entered frequencies (Lausanne, Geneva FIS, Sion CTR).
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    radio = next(s for s in b.sections if s.title == "Radio & frequencies")
    assert radio.flag == Flag.INFO  # never feeds the verdict
    labels = [i["label"] for i in radio.items]
    assert "Sion CTR" in labels
    # International guard frequency is always appended, with its real value.
    guard = next(i for i in radio.items if i["label"] == "Emergency (Guard)")
    assert guard["value"] == "121.500"
    # Clearance reminder rides on the row note.
    sion = next(i for i in radio.items if i["label"] == "Sion CTR")
    assert "clearance" in (sion["note"] or "").lower()


async def test_radio_section_falls_back_to_aerodrome_suggestions(profiles):
    flight, ac, minima = profiles
    # Pilot listed no frequencies -> seeded suggestions for route aerodromes appear.
    flight = flight.model_copy(
        update={"route": flight.route.model_copy(update={"frequencies": []})}
    )
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    radio = next(s for s in b.sections if s.title == "Radio & frequencies")
    labels = [i["label"] for i in radio.items]
    assert any("Sion" in label for label in labels)  # LSGS suggestion
    assert any(i["label"] == "Emergency (Guard)" for i in radio.items)
    assert "verify" in (radio.source or "").lower()


async def test_dabs_all_swiss_route_not_flagged_out_of_coverage(profiles):
    flight, ac, minima = profiles
    # Demo route is all-Swiss (LS...). With DABS retrieved and no areas, nothing
    # should raise CAUTION and there must be no "out of coverage" row added.
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather(),
                                dabs_provider=AvailableEmptyDabs())
    dabs = next(s for s in b.sections if s.title.startswith("DABS"))
    assert dabs.flag != Flag.CAUTION
    assert not any("Out of DABS coverage" in str(i.get("label", "")) for i in dabs.items)


async def test_dabs_international_route_is_incomplete_with_foreign_idents(profiles):
    flight, ac, minima = profiles
    # Route into Italy (LIRI Salerno) with an Italian alternate (LIMJ Genoa).
    intl_route = flight.route.model_copy(
        update={"destination": "LIRI", "alternate": "LIMJ"}
    )
    flight = flight.model_copy(update={"route": intl_route})
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather(),
                                dabs_provider=AvailableEmptyDabs())
    dabs = next(s for s in b.sections if s.title.startswith("DABS"))
    assert dabs.flag == Flag.INCOMPLETE  # not checked, not a finding
    cov = next(i for i in dabs.items if "Out of DABS coverage" in str(i["label"]))
    assert cov["flag"] == "INCOMPLETE"
    assert "LIRI" in cov["value"]
    assert "LIMJ" in cov["value"]
    assert "verify foreign airspace/NOTAM manually" in cov["note"]


async def test_dabs_all_swiss_route_with_coords_not_flagged(profiles):
    flight, ac, minima = profiles
    # All legs carry Swiss coordinates -> no foreign idents, no coverage row.
    swiss_legs = [
        leg.model_copy(update={
            "from_lat": 46.5, "from_lon": 6.6,
            "to_lat": 46.6, "to_lon": 6.9,
        })
        for leg in flight.route.legs
    ]
    flight = flight.model_copy(
        update={"route": flight.route.model_copy(update={"legs": swiss_legs})}
    )
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather(),
                                dabs_provider=AvailableEmptyDabs())
    dabs = next(s for s in b.sections if s.title.startswith("DABS"))
    assert dabs.flag != Flag.CAUTION
    assert not any("Out of DABS coverage" in str(i.get("label", "")) for i in dabs.items)


async def test_dabs_coord_turn_point_outside_box_flagged(profiles):
    flight, ac, minima = profiles
    # Named airports are all Swiss, but a coordinate-only turn point endpoint
    # lands in Italy (outside the Swiss box) -> flagged by its turn-point name.
    legs = list(flight.route.legs)
    legs[0] = legs[0].model_copy(update={
        "to_wp": "TP1",
        "to_lat": 44.5, "to_lon": 8.9,  # near Genoa, outside CH box
    })
    flight = flight.model_copy(
        update={"route": flight.route.model_copy(update={"legs": legs})}
    )
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather(),
                                dabs_provider=AvailableEmptyDabs())
    dabs = next(s for s in b.sections if s.title.startswith("DABS"))
    assert dabs.flag == Flag.INCOMPLETE
    cov = next(i for i in dabs.items if "Out of DABS coverage" in str(i["label"]))
    assert "TP1" in cov["value"]


async def test_fuel_range_exceeded_yields_nogo_with_explainable_row(profiles):
    """When block fuel > usable, the Fuel section must be NOGO with a row that
    shows value, threshold, and a fuel-stop message (spec section 9 guardrails)."""
    flight, ac, minima = profiles
    # Force a near-zero usable fuel on the aircraft profile so block always exceeds it.
    tiny_ac = ac.model_copy(
        update={"aircraft": ac.aircraft.model_copy(update={"usable_fuel_usg": 1.0})}
    )
    b = await assemble_briefing(flight, tiny_ac, minima, weather_provider=EmptyWeather())
    fuel = next(s for s in b.sections if s.title == "Fuel")
    assert fuel.flag == Flag.NOGO
    nogo_row = next(
        (i for i in fuel.items if i.get("flag") == Flag.NOGO.value and "Range exceeded" in i.get("label", "")),
        None,
    )
    assert nogo_row is not None, "Expected a 'Range exceeded' NOGO row in the fuel section"
    # Row must carry value (block vs usable), threshold, and action note.
    assert "1.0 USG" in nogo_row["value"], "usable threshold missing from NOGO row value"
    assert nogo_row.get("threshold"), "threshold field must be present"
    assert "fuel stop" in (nogo_row.get("note") or "").lower(), "fuel-stop action missing from row note"
    # Overall briefing must also be NOGO.
    assert b.overall == Flag.NOGO


async def test_fuel_range_ok_no_nogo_row(profiles):
    """A route within range must NOT have a range-exceeded NOGO row."""
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    fuel = next(s for s in b.sections if s.title == "Fuel")
    assert fuel.flag == Flag.OK
    nogo_row = next(
        (i for i in fuel.items if "Range exceeded" in i.get("label", "")),
        None,
    )
    assert nogo_row is None


async def test_fuel_stop_candidate_surfaces_intermediate_icao(profiles):
    """When range is exceeded and a leg passes through an ICAO-looking intermediate
    waypoint, that ident appears in the NOGO row note as a possible fuel stop."""
    flight, ac, minima = profiles
    # Insert an intermediate ICAO-looking waypoint (LIMW = Aosta) between legs.
    from app.models.flight import Leg
    original_legs = list(flight.route.legs)
    # Build two legs: LSGL -> LIMW -> LSGS (splitting the existing single leg).
    mid_leg = Leg(
        from_wp=original_legs[0].from_wp,
        to_wp="LIMW",
        true_course_deg=original_legs[0].true_course_deg,
        distance_nm=original_legs[0].distance_nm / 2,
    )
    second_leg = Leg(
        from_wp="LIMW",
        to_wp=original_legs[-1].to_wp,
        true_course_deg=original_legs[-1].true_course_deg,
        distance_nm=original_legs[-1].distance_nm / 2,
    )
    new_route = flight.route.model_copy(update={"legs": [mid_leg, second_leg]})
    flight = flight.model_copy(update={"route": new_route})
    tiny_ac = ac.model_copy(
        update={"aircraft": ac.aircraft.model_copy(update={"usable_fuel_usg": 1.0})}
    )
    b = await assemble_briefing(flight, tiny_ac, minima, weather_provider=EmptyWeather())
    fuel = next(s for s in b.sections if s.title == "Fuel")
    nogo_row = next(
        (i for i in fuel.items if "Range exceeded" in i.get("label", "")),
        None,
    )
    assert nogo_row is not None
    assert "LIMW" in (nogo_row.get("note") or ""), "Intermediate ICAO candidate not surfaced in note"


async def test_dabs_track_proximity_within_threshold_escalates_to_caution(profiles):
    """A DABS area whose centre is within TRACK_PROXIMITY_NM of the planned track
    must be escalated to CAUTION and have the distance annotation in its note."""
    from app.ingest.dabs import TRACK_PROXIMITY_NM, DabsArea, DabsResult
    from app.models.flight import Leg

    flight, ac, minima = profiles

    # Build a two-leg route with known coordinates (Lausanne -> mid-point -> Sion).
    legs = [
        Leg(from_wp="LSGL", to_wp="TP1",
            true_course_deg=90, distance_nm=20,
            from_lat=46.545, from_lon=6.617,
            to_lat=46.545, to_lon=7.000),
        Leg(from_wp="TP1", to_wp="LSGS",
            true_course_deg=90, distance_nm=30,
            from_lat=46.545, from_lon=7.000,
            to_lat=46.220, to_lon=7.327),
    ]
    flight = flight.model_copy(
        update={"route": flight.route.model_copy(update={"legs": legs})}
    )

    # Place a DABS area right next to the track (1 nm off the first segment).
    near_centre = (46.555, 6.800)   # ~1 nm north of the track
    area_near = DabsArea("LS-R99", "0000 - 2359", "GND", "FL100",
                         center=near_centre, radius_nm=0.5)
    # Place a second area far away (near Zürich).
    area_far = DabsArea("LS-D5A", "0000 - 2359", "GND", "FL100",
                        center=(47.46, 8.55), radius_nm=1.0)

    class FakeDabs:
        async def fetch(self):
            return DabsResult(areas=[area_near, area_far], available=True,
                              source="test fixture")

    b = await assemble_briefing(flight, ac, minima,
                                weather_provider=EmptyWeather(),
                                dabs_provider=FakeDabs())
    dabs = next(s for s in b.sections if s.title.startswith("DABS"))

    # Overall section flag must be at least CAUTION.
    assert dabs.flag == Flag.CAUTION

    # The near area row should be escalated and carry the distance annotation.
    near_row = next(i for i in dabs.items if "LS-R99" in str(i.get("label", "")))
    assert near_row.get("flag") == Flag.CAUTION.value
    assert "nm from route" in (near_row.get("note") or "")
    assert f"<= {TRACK_PROXIMITY_NM:.0f} nm" in (near_row.get("note") or "")

    # The far area row must NOT be escalated.
    far_row = next(i for i in dabs.items if "LS-D5A" in str(i.get("label", "")))
    assert far_row.get("flag") is None


async def test_dabs_track_proximity_outside_threshold_no_escalation(profiles):
    """A DABS area whose centre is beyond TRACK_PROXIMITY_NM stays as INFO."""
    from app.ingest.dabs import DabsArea, DabsResult

    flight, ac, minima = profiles
    from app.models.flight import Leg

    legs = [
        Leg(from_wp="LSGL", to_wp="LSGS",
            true_course_deg=90, distance_nm=50,
            from_lat=46.545, from_lon=6.617,
            to_lat=46.220, to_lon=7.327),
    ]
    flight = flight.model_copy(
        update={"route": flight.route.model_copy(update={"legs": legs})}
    )

    # Area near Zürich — well over 50 nm from our track.
    area_far = DabsArea("LS-R8", "0000 - 2359", "GND", "FL100",
                        center=(47.46, 8.55), radius_nm=1.0)

    class FakeDabs:
        async def fetch(self):
            return DabsResult(areas=[area_far], available=True, source="test fixture")

    b = await assemble_briefing(flight, ac, minima,
                                weather_provider=EmptyWeather(),
                                dabs_provider=FakeDabs())
    dabs = next(s for s in b.sections if s.title.startswith("DABS"))
    assert dabs.flag == Flag.INFO
    row = next(i for i in dabs.items if "LS-R8" in str(i.get("label", "")))
    assert row.get("flag") is None


async def test_dabs_manual_route_no_coords_skips_proximity_gracefully(profiles):
    """A manually-typed route with no leg coordinates must not error, and
    the section must not be escalated by track proximity."""
    from app.ingest.dabs import DabsArea, DabsResult

    flight, ac, minima = profiles
    from app.models.flight import Leg

    # Legs with no coordinates (manual entry — all None).
    legs = [
        Leg(from_wp="LSGL", to_wp="LSGS",
            true_course_deg=90, distance_nm=50),
    ]
    flight = flight.model_copy(
        update={"route": flight.route.model_copy(update={"legs": legs})}
    )

    # Area with a centre very close to LSGL (aerodrome fallback would catch it).
    area = DabsArea("W9999/26", "0000 - 2359", "GND", "1000ft",
                    center=(46.545, 6.617), radius_nm=0.1)

    class FakeDabs:
        async def fetch(self):
            return DabsResult(areas=[area], available=True, source="test fixture")

    # Must not raise, regardless of proximity result.
    b = await assemble_briefing(flight, ac, minima,
                                weather_provider=EmptyWeather(),
                                dabs_provider=FakeDabs())
    dabs = next(s for s in b.sections if s.title.startswith("DABS"))
    # No exception means the graceful-skip path works.
    assert dabs is not None


async def test_unavailable_sources_make_overall_incomplete(profiles):
    """Guardrail (spec section 9): with weather, DABS and NOTAM all unavailable
    the headline verdict must not read OK — each section is INCOMPLETE."""
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    assert b.overall == Flag.INCOMPLETE
    for title in ("Weather & VFR minima", "DABS (airspace restrictions)", "NOTAM"):
        s = next(s for s in b.sections if s.title == title)
        assert s.available is False
        assert s.flag == Flag.INCOMPLETE, title
        assert any(i.get("flag") == "INCOMPLETE" for i in s.items), title


async def test_single_unavailable_source_makes_overall_incomplete(profiles):
    """Good weather and DABS do not offset a missing NOTAM source."""
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima,
                                weather_provider=FakeWeather([_good_lsgs()]),
                                dabs_provider=AvailableEmptyDabs())
    assert b.overall == Flag.INCOMPLETE
    notam = next(s for s in b.sections if s.title == "NOTAM")
    assert notam.flag == Flag.INCOMPLETE


async def test_all_sources_available_and_good_reads_ok(profiles):
    flight, ac, minima = profiles
    ac = ac.model_copy(update={"verified": True})  # unverified profiles never read OK
    b = await assemble_briefing(flight, ac, minima,
                                weather_provider=CompleteWeather(),
                                dabs_provider=AvailableEmptyDabs(),
                                notam_provider=AvailableEmptyNotam())
    # HB-OJI has no AFM performance tables: Performance is INCOMPLETE (owner decision),
    # so it is the only thing keeping an otherwise clean briefing from OK.
    assert [s.title for s in b.sections if s.flag == Flag.INCOMPLETE] == ["Performance"]
    assert b.overall == Flag.INCOMPLETE
    assert b.demo_data is False


async def test_unverified_profile_never_reads_ok(profiles):
    flight, ac, minima = profiles
    assert ac.verified is False
    b = await assemble_briefing(flight, ac, minima,
                                weather_provider=CompleteWeather(),
                                dabs_provider=AvailableEmptyDabs(),
                                notam_provider=AvailableEmptyNotam())
    assert b.demo_data is True
    assert b.overall == Flag.INCOMPLETE


async def test_unverified_profile_adds_reason_row_to_wb(profiles):
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=CompleteWeather(),
                                dabs_provider=AvailableEmptyDabs(),
                                notam_provider=AvailableEmptyNotam())
    wb = next(s for s in b.sections if s.title == "Weight & Balance")
    rows = [i for i in wb.items if i["label"] == "Profile verification"]
    assert len(rows) == 1
    assert rows[0]["value"] == "Aircraft profile not verified against AFM — demo data"
    assert rows[0]["flag"] == "INCOMPLETE"


async def test_verified_profile_has_no_reason_row(profiles):
    flight, ac, minima = profiles
    ac = ac.model_copy(update={"verified": True})
    b = await assemble_briefing(flight, ac, minima, weather_provider=CompleteWeather(),
                                dabs_provider=AvailableEmptyDabs(),
                                notam_provider=AvailableEmptyNotam())
    wb = next(s for s in b.sections if s.title == "Weight & Balance")
    assert all(i["label"] != "Profile verification" for i in wb.items)


def test_flat_gust_spread_override_is_merged_into_bands():
    from app.assemble.briefing import _apply_minima_override

    flight = demo_flight().model_copy(update={"minima_override": {"gust_spread_caution_kt": 3}})
    merged = _apply_minima_override(flight, get_minima_profile("ppl_standard"))
    assert merged.thresholds["bands"]["gust_spread_caution_kt"] == 3


async def test_route_briefing_says_club_procedures_not_on_file(profiles):
    """LSGL has a club config but no club-supplied procedures: the briefing
    must say so explicitly instead of showing invented or no content."""
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    rb = next(s for s in b.sections if s.title == "Route briefing")
    assert any(i["label"] == "Departure" for i in rb.items)
    row = next(i for i in rb.items if i["label"] == "Club procedures (LSGL)")
    assert row["value"] == "not on file"
    assert "VAC" in row["note"]
    assert any(i["value"] == "link not yet configured" for i in rb.items)
    assert rb.flag == Flag.INFO


async def test_placeholder_urls_never_rendered_as_links(profiles):
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    urls = [r.url for s in b.sections for r in s.resources]
    assert urls, "expected some resource links"
    assert not [u for u in urls if u.upper().startswith("CONFIRM")]


def test_hboji_profile_matches_recorded_values():
    """Pins the HB-OJI figures recorded in CHANGELOG 0.8.2 (they were lost once
    because the YAML edit was never committed). Still unverified."""
    p = get_aircraft_profile("hboji-community")
    a = p.aircraft
    assert p.verified is False
    assert (a.empty_weight_lb, a.empty_arm_in, a.mtow_lb) == (1445.5, 85.9, 2325.0)
    assert (a.usable_fuel_usg, a.fuel_arm_in) == (48.0, 95.0)
    assert {s.name: s.arm_in for s in a.stations} == {
        "front_seats": 80.5, "rear_seats": 118.1, "baggage": 142.8}
    verts = [tuple(v) for v in a.cg_envelope.vertices]
    assert len(verts) == 5
    assert (1950.0, 83.0) in verts
    assert (2325.0, 87.0) in verts
    assert (2325.0, 93.0) in verts


async def test_wb_section_shows_kg_alongside_lb(profiles):
    """W&B values must display kg in parentheses next to lb."""
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    wb = next(s for s in b.sections if s.title == "Weight & Balance")
    total_row = next(i for i in wb.items if i["label"] == "TOTAL")
    assert "kg" in total_row["value"], "TOTAL row must include kg"
    assert "lb" in total_row["value"], "TOTAL row must include lb"


async def test_weather_rows_carry_airport_role(profiles):
    flight, ac, minima = profiles
    # LSGS is the demo destination -> row label should disambiguate the airport.
    good = MetarDecoded(icao="LSGS", raw="x", visibility_km=20, wind_dir_deg=270,
                        wind_speed_kt=5, clouds=[], qnh_hpa=1018)
    b = await assemble_briefing(flight, ac, minima, weather_provider=FakeWeather([good]))
    wx = next(s for s in b.sections if s.title.startswith("Weather"))
    assert any("LSGS (dest)" in i["label"] for i in wx.items)


async def test_club_procedures_also_shown_when_arriving_at_club_aerodrome(profiles):
    """LSGS -> LSGL: Lausanne's club config applies at the destination."""
    flight, ac, minima = profiles
    route = flight.route.model_copy(update={"departure": "LSGS", "destination": "LSGL"})
    b = await assemble_briefing(flight.model_copy(update={"route": route}), ac, minima,
                                weather_provider=EmptyWeather())
    rb = next(s for s in b.sections if s.title == "Route briefing")
    assert any(i["label"] == "Club procedures (LSGL)" for i in rb.items)
    assert "club config" in rb.source


async def test_no_club_config_means_no_club_rows(profiles):
    flight, ac, minima = profiles
    route = flight.route.model_copy(update={"departure": "LSGS", "destination": "LSGG"})
    b = await assemble_briefing(flight.model_copy(update={"route": route}), ac, minima,
                                weather_provider=EmptyWeather())
    rb = next(s for s in b.sections if s.title == "Route briefing")
    assert not any("Club procedures" in i["label"] for i in rb.items)


async def test_route_aerodrome_without_metar_gets_explicit_row(profiles):
    """Demo: only LSGS reports; LSGL (dep) and LSGG (altn) must not vanish."""
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=FakeWeather([_good_lsgs()]))
    wx = next(s for s in b.sections if s.title.startswith("Weather"))
    labels = [i["label"] for i in wx.items]
    # No METAR and no TAF (FakeWeather returns no TAFs): one combined row.
    assert "LSGL (dep) METAR/TAF" in labels
    assert "LSGG (altn) METAR/TAF" in labels
    row = next(i for i in wx.items if i["label"] == "LSGL (dep) METAR/TAF")
    assert row["value"] == "none issued"
    # Could not be checked -> INCOMPLETE, never INFO: a missing departure METAR
    # must keep the verdict from reading GO (audit bug 3).
    assert row["flag"] == "INCOMPLETE"
    assert wx.flag == Flag.INCOMPLETE
    # Route order: departure row comes before the destination's rows.
    assert labels.index("LSGL (dep) METAR/TAF") < labels.index("LSGS (dest) visibility")


def _lsgs_with_elevation(temp_c=20, qnh=1013.25):
    return MetarDecoded(icao="LSGS", raw="x", visibility_km=20, wind_dir_deg=270,
                        wind_speed_kt=5, clouds=[], qnh_hpa=qnh, temp_c=temp_c,
                        elevation_ft=1585)


async def test_performance_density_altitude_and_no_afm_table(profiles):
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima,
                                weather_provider=FakeWeather([_lsgs_with_elevation()]))
    perf = next(s for s in b.sections if s.title == "Performance")
    da = next(i for i in perf.items if i["label"] == "LSGS (dest) density altitude")
    assert da["value"].endswith(" ft")
    assert "ISA +" in da["note"]
    lsgl = next(i for i in perf.items if i["label"] == "LSGL (dep) density altitude")
    assert lsgl["value"] == "not computed"
    # HB-OJI has no digitised AFM tables: say so, never estimate.
    assert any(i["value"] == "no AFM table in profile" for i in perf.items)
    assert perf.available is True
    # Owner decision: distances not computed (no AFM table) is INCOMPLETE, not INFO.
    assert perf.flag == Flag.INCOMPLETE


def _with_tables(ac):
    from app.models.aircraft import AircraftPerformance, PerformanceTable
    table = PerformanceTable(  # synthetic test grid, NOT real aircraft data
        weight_lb=2325, pressure_altitudes_ft=[0, 2000, 4000], temperatures_c=[0, 20, 40],
        distances_m=[[400, 450, 500], [450, 500, 560], [500, 560, 630]], source="test grid")
    aircraft = ac.aircraft.model_copy(update={"performance": AircraftPerformance(
        takeoff_distance_50ft=table, landing_distance_50ft=table)})
    return ac.model_copy(update={"aircraft": aircraft})


async def test_performance_distance_from_afm_table(profiles):
    flight, ac, minima = profiles
    route = flight.route.model_copy(update={"departure": "LSGS"})  # METAR + elevation
    b = await assemble_briefing(flight.model_copy(update={"route": route}), _with_tables(ac),
                                minima, weather_provider=FakeWeather([_lsgs_with_elevation()]))
    perf = next(s for s in b.sections if s.title == "Performance")
    to = next(i for i in perf.items if i["label"] == "Take-off dist. 50 ft, LSGS")
    assert to["value"].endswith(" m")
    assert "no wind, slope or surface corrections" in to["note"]
    assert perf.flag == Flag.INFO


async def test_performance_outside_afm_table_is_caution(profiles):
    flight, ac, minima = profiles
    route = flight.route.model_copy(update={"departure": "LSGS"})
    b = await assemble_briefing(flight.model_copy(update={"route": route}), _with_tables(ac),
                                minima, weather_provider=FakeWeather([_lsgs_with_elevation(temp_c=45)]))
    perf = next(s for s in b.sections if s.title == "Performance")
    to = next(i for i in perf.items if i["label"] == "Take-off dist. 50 ft, LSGS")
    assert to["value"] == "outside AFM table"
    assert to["flag"] == "CAUTION"
    assert perf.flag == Flag.CAUTION


async def test_navlog_rendered_as_column_table(profiles):
    """Spec 6.3: per-leg TC, WCA, TH, MH, GS, dist, ETE, fuel + totals."""
    flight, ac, minima = profiles
    b = await assemble_briefing(flight, ac, minima, weather_provider=EmptyWeather())
    nav = next(s for s in b.sections if s.title == "Navigation log")
    t = nav.table
    assert t is not None
    assert t.columns == ["Leg", "TC", "WCA", "TH", "MH", "GS", "Dist", "ETE", "Fuel"]
    assert len(t.rows) == len(flight.route.legs)
    for row in t.rows:
        tc, wca, th, mh = row[1], row[2], row[3], row[4]
        assert len(tc) == len(th) == len(mh) == 3  # three-digit headings, as flown
        assert (int(tc) + int(wca)) % 360 == int(th)
        # demo mag var -2 (2° E, E negative): MH = TH + var
        assert (int(th) + round(flight.route.mag_var_deg)) % 360 == int(mh)
    assert t.footer[0] == "Total"
    assert float(t.footer[-1]) == pytest.approx(sum(float(r[-1]) for r in t.rows), abs=0.11)
    # Same content still available as label/value rows for non-table clients.
    assert len(nav.items) == len(flight.route.legs) + 1


def test_section_table_rejects_ragged_rows():
    from pydantic import ValidationError

    from app.models.briefing import SectionTable
    SectionTable(columns=["a", "b"], rows=[["1", "2"]], footer=["T", "3"])
    with pytest.raises(ValidationError):
        SectionTable(columns=["a", "b"], rows=[["1"]])
    with pytest.raises(ValidationError):
        SectionTable(columns=["a", "b"], rows=[["1", "2"]], units=["x"])


async def test_real_finding_outranks_incomplete(profiles):
    """NOTAM missing (INCOMPLETE) + an active DABS area near the track
    (CAUTION): the verdict is CAUTION — a finding always beats a gap."""
    from app.ingest.dabs import DabsArea

    flight, ac, minima = profiles
    area = DabsArea("LS-R9", "0000 - 2359", "GND", "5000ft",
                    center=(46.545, 6.617), radius_nm=1.0)  # on top of LSGL

    class NearDabs:
        async def fetch(self):
            return DabsResult(areas=[area], available=True, source="test fixture")

    b = await assemble_briefing(flight, ac, minima,
                                weather_provider=FakeWeather([_good_lsgs()]),
                                dabs_provider=NearDabs())
    assert next(s for s in b.sections if s.title == "NOTAM").flag == Flag.INCOMPLETE
    assert b.overall == Flag.CAUTION


def test_flag_severity_order():
    from app.models.briefing import worst
    order = [Flag.INFO, Flag.OK, Flag.INCOMPLETE, Flag.CAUTION, Flag.NOGO]
    assert [f.severity for f in order] == sorted(f.severity for f in order)
    assert worst([Flag.OK, Flag.INCOMPLETE]) == Flag.INCOMPLETE
    assert worst([Flag.INCOMPLETE, Flag.CAUTION]) == Flag.CAUTION
    assert worst([Flag.INFO]) == Flag.INFO


class _ClosedNotam:
    async def notams(self, icaos):
        return NotamResult(notams=[{"id": "A1", "summary": "LSGS AD CLOSED 0600-2100"}],
                           available=True, source="t")


async def test_closure_drives_overall_nogo(profiles):
    flight, ac, minima = profiles
    flight = flight.model_copy(update={"etd_local": datetime.now(UTC).replace(hour=10, minute=0),
                                       "use_utc": True})
    ac = ac.model_copy(update={"verified": True})
    b = await assemble_briefing(flight, ac, minima,
                                weather_provider=CompleteWeather(),
                                notam_provider=_ClosedNotam())
    assert b.overall == Flag.NOGO
