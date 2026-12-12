"""Daylight engine (NOAA algorithm) and the Timetable daylight check."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta

import pytest

from app.assemble.sections.timetable import LOCAL_TZ, _coords, build_timetable_section
from app.config_loader import get_aircraft_profile, get_minima_profile
from app.demo import demo_flight
from app.engine import backend as engine
from app.engine.daylight import sun_times
from app.ingest.dabs import CH_AERODROMES
from app.models.briefing import Flag
from app.models.minima_schema import threshold_problems

LSGL = (46.5453, 6.6166)
TOL = timedelta(minutes=2)


# --- independent reference: Spencer (1971) Fourier series ----------------------------
def _spencer_event_utc(lat: float, lon: float, day: date, zenith_deg: float, rising: bool):
    """Sunrise/sunset by a different published formulation than the engine's."""
    doy = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (doy - 1 + 0.5 - lon / 360)  # noon at this longitude
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    phi = math.radians(lat)
    cos_ha = (math.cos(math.radians(zenith_deg)) / (math.cos(phi) * math.cos(decl))
              - math.tan(phi) * math.tan(decl))
    ha_min = 4 * math.degrees(math.acos(cos_ha))
    noon = 720 - 4 * lon - eqt
    minutes = noon - ha_min if rising else noon + ha_min
    return datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(minutes=minutes)


@pytest.mark.parametrize("day", [date(2026, 3, 20), date(2026, 6, 21),
                                 date(2026, 9, 23), date(2026, 11, 27), date(2026, 12, 21)])
def test_lausanne_sunset_matches_independent_reference(day):
    sun = sun_times(*LSGL, day)
    ref = _spencer_event_utc(*LSGL, day, 90.833, rising=False)
    assert abs(sun.sunset - ref) <= TOL


@pytest.mark.parametrize("day", [date(2026, 3, 20), date(2026, 6, 21), date(2026, 12, 21)])
def test_lausanne_civil_dusk_and_dawn_match_independent_reference(day):
    sun = sun_times(*LSGL, day)
    assert abs(sun.civil_dusk - _spencer_event_utc(*LSGL, day, 96.0, rising=False)) <= TOL
    assert abs(sun.civil_dawn - _spencer_event_utc(*LSGL, day, 96.0, rising=True)) <= TOL


def test_lausanne_known_local_times_november():
    # Published almanac values for Lausanne, 27 Nov 2026: sunset ~16:50 CET (15:50Z).
    sunset = sun_times(*LSGL, date(2026, 11, 27)).sunset
    assert abs(sunset - datetime(2026, 11, 27, 15, 50, tzinfo=UTC)) <= TOL


def test_lausanne_june_solstice_day_length():
    sun = sun_times(*LSGL, date(2026, 6, 21))
    length = (sun.sunset - sun.sunrise).total_seconds() / 3600
    assert length == pytest.approx(15.8, abs=0.1)


def test_civil_twilight_is_outside_sunset():
    sun = sun_times(*LSGL, date(2026, 11, 27))
    gap = (sun.civil_dusk - sun.sunset).total_seconds() / 60
    assert 25 <= gap <= 40


def test_polar_midnight_sun_does_not_crash():
    sun = sun_times(78.2, 15.6, date(2026, 6, 21))  # Svalbard
    assert sun.sunset is None
    assert sun.sun_always_up is True
    assert sun.civil_always_light is True


def test_polar_night_does_not_crash():
    sun = sun_times(78.2, 15.6, date(2026, 12, 21))
    assert sun.sunrise is None
    assert sun.sun_always_down is True
    assert sun.civil_always_dark is True


def test_exact_pole_does_not_crash():
    assert sun_times(90.0, 0.0, date(2026, 6, 21)).sun_always_up is True
    assert sun_times(-90.0, 0.0, date(2026, 6, 21)).sun_always_down is True


@pytest.mark.parametrize("lat,lon", [(91, 0), (0, 181), (math.nan, 0), (0, math.inf)])
def test_invalid_coordinates_raise_value_error(lat, lon):
    with pytest.raises(ValueError, match="invalid coordinates"):
        sun_times(lat, lon, date(2026, 6, 21))


# --- Timetable section ------------------------------------------------------------------
def _flight(etd: datetime, **route_updates):
    flight = demo_flight()
    route = flight.route.model_copy(update=route_updates)
    return flight.model_copy(update={"etd_local": etd, "route": route, "use_utc": False})


def _nav(flight):
    r = flight.route
    ac = get_aircraft_profile(flight.aircraft_profile_id).aircraft
    return engine.compute_navlog(
        r.legs, tas_kt=r.cruise_tas_kt, wind_dir_deg=r.wind_dir_deg,
        wind_speed_kt=r.wind_speed_kt, mag_var_deg=r.mag_var_deg, burn_gph=ac.fuel_burn_gph)


def _timetable(flight, thresholds=None):
    return build_timetable_section(flight, _nav(flight), thresholds)


def _daylight_flag(section) -> Flag:
    flags = [Flag(i["flag"]) for i in section.items if "flag" in i]
    return max(flags, key=lambda f: f.severity, default=Flag.OK)


def _student():
    return get_minima_profile("student").thresholds


NOV_NIGHT = datetime(2026, 11, 27, 22, 30)  # noqa: DTZ001 - etd_local is naive local time
NOV_DAY = datetime(2026, 11, 27, 10, 0)  # noqa: DTZ001
SUMMER_EVENING = datetime(2026, 6, 21, 19, 0)  # noqa: DTZ001


def test_november_2230_is_nogo_for_day_vfr():
    sec = _timetable(_flight(NOV_NIGHT), _student())
    assert sec.flag == Flag.NOGO
    assert any(i["label"] == "Daylight" and i["flag"] == "NOGO" for i in sec.items)


def test_november_midday_is_not_a_daylight_problem():
    sec = _timetable(_flight(NOV_DAY), _student())
    assert sec.flag == Flag.INFO
    assert any(i["label"] == "Sunset / twilight end (dest)" for i in sec.items)


def test_row_shows_sunset_twilight_local_and_utc_eta_and_margin():
    sec = _timetable(_flight(NOV_DAY), _student())
    assert any(i["label"] == "ETA" for i in sec.items)
    row = next(i for i in sec.items if i["label"] == "Sunset / twilight end (dest)")
    sun = sun_times(*CH_AERODROMES["LSGS"], date(2026, 11, 27))
    assert f"{sun.sunset.astimezone(LOCAL_TZ):%H:%M} / " in row["value"]
    assert f"{sun.civil_dusk.astimezone(LOCAL_TZ):%H:%M} local (" in row["value"]
    assert f"{sun.civil_dusk:%H:%MZ}" in row["value"]
    assert " local (" in row["value"]
    assert row["value"].count("Z") == 2
    assert " min" in row["value"]


def test_summer_evening_departure_is_fine():
    sec = _timetable(_flight(SUMMER_EVENING), _student())
    assert sec.flag == Flag.INFO


def test_summer_late_evening_is_nogo():
    sec = _timetable(_flight(datetime(2026, 6, 21, 21, 55)), _student())  # noqa: DTZ001
    assert sec.flag == Flag.NOGO


def test_before_morning_twilight_is_nogo():
    sec = _timetable(_flight(datetime(2026, 11, 27, 5, 0)), _student())  # noqa: DTZ001
    assert sec.flag == Flag.NOGO
    assert any("before the start of morning civil twilight" in i["note"]
               for i in sec.items if "note" in i)


def test_within_30_min_of_end_of_twilight_is_caution():
    flight = _flight(datetime(2026, 11, 27, 12, 0))  # noqa: DTZ001
    nav = _nav(flight)
    eta_margin = timedelta(minutes=20)
    # Choose ETD so that ETA + 30 min reserve is 20 min before dusk at the destination
    # (dest coordinates differ from LSGL, so read them from the shipped table).
    dest = _coords(flight.route, flight.route.destination, departure=False)
    dest_dusk = sun_times(*dest, date(2026, 11, 27)).civil_dusk
    eta = dest_dusk - timedelta(minutes=30) - eta_margin
    etd_utc = eta - timedelta(minutes=nav.total_ete_min)
    etd_naive = etd_utc.replace(tzinfo=None)
    sec = build_timetable_section(
        flight.model_copy(update={"etd_local": etd_naive, "use_utc": True}), nav, _student())
    assert sec.flag == Flag.CAUTION


def test_night_vfr_allowed_turns_nogo_into_caution():
    thresholds = {**_student(), "night_vfr_allowed": True}
    sec = _timetable(_flight(NOV_NIGHT), thresholds)
    assert sec.flag == Flag.CAUTION
    assert any(i["value"] == "night VFR" for i in sec.items)


def test_custom_reserve_time_moves_the_limit():
    flight = _flight(datetime(2026, 11, 27, 14, 0))  # noqa: DTZ001
    ok = _timetable(flight, {**_student(), "reserve_time_h": 0.0})
    big = _timetable(flight, {**_student(), "reserve_time_h": 3.0})
    assert ok.flag != Flag.NOGO
    assert big.flag == Flag.NOGO


def test_unknown_coordinates_are_incomplete():
    sec = _timetable(_flight(NOV_DAY, destination="LSXX"), _student())
    assert sec.flag == Flag.INCOMPLETE
    row = next(i for i in sec.items if i["label"] == "Daylight")
    assert row["value"] == "daylight not checked"


def test_unflyable_route_cannot_check_daylight():
    flight = _flight(NOV_DAY, wind_speed_kt=200.0, wind_dir_deg=90.0)
    sec = _timetable(flight, _student())
    row = next(i for i in sec.items if i["label"] == "Daylight")
    assert row["value"] == "cannot check daylight"
    assert row["flag"] == "INCOMPLETE"


def test_utc_flag_shifts_the_etd_by_the_utc_offset():
    flight = _flight(datetime(2026, 11, 27, 15, 30))  # noqa: DTZ001
    nav = _nav(flight)
    as_local = build_timetable_section(flight, nav, _student())
    as_utc = build_timetable_section(flight.model_copy(update={"use_utc": True}), nav, _student())
    # 15:30 local = 14:30Z (fine); 15:30Z = 16:30 local (ETA + reserve after dusk)
    assert as_local.flag != Flag.NOGO
    assert as_utc.flag == Flag.NOGO


def test_polar_destination_does_not_crash_in_timetable():
    flight = _flight(datetime(2026, 6, 21, 12, 0))  # noqa: DTZ001
    leg = flight.route.legs[-1].model_copy(update={"to_lat": 78.2, "to_lon": 15.6})
    route = flight.route.model_copy(update={"legs": [*flight.route.legs[:-1], leg],
                                            "destination": "ENSB"})
    sec = _timetable(flight.model_copy(update={"route": route}), _student())
    assert sec.flag == Flag.INFO


# --- minima schema and shipped profiles ------------------------------------------------
@pytest.mark.parametrize("profile", ["student", "ppl_standard", "ch_vfr_legal"])
def test_shipped_profiles_are_day_vfr_only(profile):
    assert get_minima_profile(profile).thresholds["night_vfr_allowed"] is False


@pytest.mark.parametrize("bad", [1, 0, "true", None])
def test_night_vfr_allowed_must_be_a_bool(bad):
    assert "night_vfr_allowed" in threshold_problems({"night_vfr_allowed": bad})


@pytest.mark.parametrize("good", [True, False])
def test_night_vfr_allowed_accepts_bool(good):
    assert threshold_problems({"night_vfr_allowed": good}) == {}
