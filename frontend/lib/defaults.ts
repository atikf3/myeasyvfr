import type { FlightRequest } from "./types";

// Mirrors backend app/demo.py so the form opens on a credible, real flight.
export function defaultFlight(): FlightRequest {
  const etd = new Date(Date.now() + 2 * 3600 * 1000);
  etd.setMinutes(0, 0, 0);
  return {
    etd_local: etd.toISOString().slice(0, 16), // datetime-local format
    use_utc: true,
    route: {
      departure: "LSGL",
      destination: "LSGS",
      alternate: "LSGG",
      legs: [
        { from_wp: "LSGL", to_wp: "Bouveret", true_course_deg: 132, distance_nm: 33 },
        { from_wp: "Bouveret", to_wp: "LSGS", true_course_deg: 96, distance_nm: 27 },
      ],
      cruise_tas_kt: 110,
      cruise_altitude_ft: 6500,
      wind_dir_deg: 270,
      wind_speed_kt: 12,
      mag_var_deg: -2,
      frequencies: [
        {
          name: "Lausanne (La Blécherette)",
          frequency_mhz: "CONFIRM (VAC LSGL)",
          kind: "TWR",
          leg: "LSGL departure",
          note: "Departure aerodrome — call before taxi.",
        },
        {
          name: "Geneva Information",
          frequency_mhz: "CONFIRM (FIS)",
          kind: "FIS",
          leg: "enroute",
          note: "Flight information service for the enroute portion.",
        },
        {
          name: "Sion CTR",
          frequency_mhz: "CONFIRM (VAC LSGS)",
          kind: "CTR",
          leg: "LSGS arrival",
          note: "Request clearance before entering the CTR.",
        },
      ],
    },
    aircraft_profile_id: "hboji-community",
    aircraft_override: null,
    load_lb: { front_seats: 340, baggage: 20 },
    fuel_usg: 30,
    minima_profile_id: "student",
    minima_override: null,
    extra_fuel_usg: 0,
    fuel_plan: {
      trip_time_h: null,
      alternate_time_h: null,
      reserve_time_h: null,
      extra_usg: null,
    },
  };
}
