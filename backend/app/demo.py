"""The seeded demo flight for HB-OJI (spec section 2: the demo must use a real
community profile and live weather).

Route: LSGL (Lausanne) → LSGS (Sion), alternate LSGG (Genève). LSGL issues no
METAR, which honestly exercises the "no data for this station" path while LSGS
and LSGG return live weather.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .models.flight import FlightRequest, Leg, RadioFrequency, Route


def demo_flight() -> FlightRequest:
    etd = (datetime.now(UTC) + timedelta(hours=2)).replace(
        minute=0, second=0, microsecond=0
    )
    return FlightRequest(
        etd_local=etd,
        use_utc=True,
        route=Route(
            departure="LSGL",
            destination="LSGS",
            alternate="LSGG",
            legs=[
                Leg(from_wp="LSGL", to_wp="Bouveret", true_course_deg=132, distance_nm=33),
                Leg(from_wp="Bouveret", to_wp="LSGS", true_course_deg=96, distance_nm=27),
            ],
            cruise_tas_kt=110,
            cruise_altitude_ft=6500,
            wind_dir_deg=270,
            wind_speed_kt=12,
            mag_var_deg=-2.0,  # ~2°E in Switzerland (EAST negative)
            # Example radio plan. Frequency values are clearly-marked placeholders
            # (spec section 2 allows narrowly-scoped, labelled placeholders in the
            # demo) — fill from the current VAC. The structure shows the intent:
            # aerodrome → enroute FIS → airspace crossing with a clearance note.
            frequencies=[
                RadioFrequency(
                    name="Lausanne (La Blécherette)", frequency_mhz="CONFIRM (VAC LSGL)",
                    kind="TWR", leg="LSGL departure",
                    note="Departure aerodrome — call before taxi.",
                ),
                RadioFrequency(
                    name="Geneva Information", frequency_mhz="CONFIRM (FIS)",
                    kind="FIS", leg="enroute",
                    note="Flight information service for the enroute portion.",
                ),
                RadioFrequency(
                    name="Sion CTR", frequency_mhz="CONFIRM (VAC LSGS)",
                    kind="CTR", leg="LSGS arrival",
                    note="Request clearance before entering the CTR.",
                ),
            ],
        ),
        aircraft_profile_id="hboji-community",
        load_lb={"front_seats": 340, "baggage": 20},
        fuel_usg=30,
        minima_profile_id="student",
        extra_fuel_usg=0,
    )
