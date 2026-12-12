// Mirrors the backend Pydantic models (app/models/briefing.py, flight.py).

/** Least to most severe: INFO < OK < INCOMPLETE ("not checked") < CAUTION < NOGO. */
export type Flag = "OK" | "INCOMPLETE" | "CAUTION" | "NOGO" | "INFO";

export interface ResourceLink {
  label: string;
  url: string;
  kind: "chart" | "webcam" | "official" | "tool" | (string & {});
}

export interface BriefingItem {
  label?: string;
  value?: string;
  note?: string | null;
  threshold?: string;
  flag?: Flag;
  checkable?: boolean;
}

/** Column table for uniform rows (e.g. the nav log); cells are pre-formatted. */
export interface SectionTable {
  columns: string[];
  units?: string[] | null;
  rows: string[][];
  footer?: string[] | null;
}

export interface BriefingSection {
  title: string;
  flag: Flag;
  items: BriefingItem[];
  resources: ResourceLink[];
  source?: string | null;
  available: boolean;
  note?: string | null;
  /** When present, rendered instead of `items` (which carry the same content). */
  table?: SectionTable | null;
}

export interface Briefing {
  flight: Record<string, unknown>;
  aircraft_label: string;
  sections: BriefingSection[];
  overall: Flag;
  generated_at: string;
  disclaimer: string;
  demo_data: boolean;
}

export interface Leg {
  from_wp: string;
  to_wp: string;
  true_course_deg: number;
  distance_nm: number;
}

export type RadioKind =
  | "ATIS" | "GND" | "TWR" | "APP" | "DEP" | "INFO" | "FIS"
  | "CTR" | "TMA" | "EMERGENCY" | "OTHER";

// Mirrors backend models/flight.py RadioFrequency.
export interface RadioFrequency {
  name: string;
  frequency_mhz: string;
  kind: RadioKind | (string & {});
  note?: string | null;
  leg?: string | null;
}

// ── EFB route import (/route/import) ─────────────────────────────────────────
export interface ImportedWaypoint {
  name: string;
  raw_ident: string;
  lat: number;
  lon: number;
  is_airport: boolean;
}

export interface ImportedRoute {
  source: string;
  name: string | null;
  waypoints: ImportedWaypoint[];
  total_distance_nm: number;
  mag_var_available: boolean;
  tail_number: string | null;
  route_patch: {
    departure: string | null;
    destination: string | null;
    legs: Leg[];
    mag_var_deg?: number;
    cruise_altitude_ft?: number;
  };
}

export interface Station {
  name: string;
  arm_in: number;
  max_weight_lb: number | null;
}

export interface CGEnvelope {
  vertices: [number, number][];
}

// Mirrors backend models/aircraft.py Aircraft — the editable figures.
export interface Aircraft {
  registration: string;
  type: string;
  empty_weight_lb: number;
  empty_arm_in: number;
  mtow_lb: number;
  fuel_burn_gph: number;
  usable_fuel_usg: number;
  fuel_arm_in: number;
  avgas_lb_per_usg: number;
  stations: Station[];
  cg_envelope: CGEnvelope;
}

// Each field left null falls back to a derived/default on the backend.
export interface FuelPlan {
  trip_time_h: number | null;
  alternate_time_h: number | null;
  reserve_time_h: number | null;
  extra_usg: number | null;
}

export interface FlightRequest {
  etd_local: string;
  use_utc: boolean;
  route: {
    departure: string;
    destination: string;
    alternate: string | null;
    legs: Leg[];
    cruise_tas_kt: number;
    cruise_altitude_ft: number;
    wind_dir_deg: number;
    wind_speed_kt: number;
    mag_var_deg: number;
    frequencies: RadioFrequency[];
  };
  aircraft_profile_id: string;
  aircraft_override: Aircraft | null;
  load_lb: Record<string, number>;
  fuel_usg: number;
  minima_profile_id: string;
  minima_override: Record<string, number> | null;
  extra_fuel_usg: number;
  fuel_plan: FuelPlan;
  /** ISO-8601 UTC time the pilot confirmed checking NOTAMs manually (honoured <= 6 h). */
  notam_confirmed_at?: string | null;
}

export interface AircraftProfileSummary {
  id: string;
  registration: string;
  type: string;
  visibility: string;
  verified: boolean;
  source?: string | null;
}

export interface AircraftProfileDetail {
  id: string;
  visibility: string;
  verified: boolean;
  source?: string | null;
  aircraft: Aircraft;
}

export interface MinimaProfileSummary {
  id: string;
  name: string;
  visibility: string;
}

export interface MinimaThresholds {
  visibility_min_km: number;
  ceiling_min_ft_agl: number;
  wind_max_kt: number;
  crosswind_max_kt: number;
  gust_spread_max_kt: number;
  bands?: {
    visibility_caution_km?: number;
    ceiling_caution_ft_agl?: number;
    wind_caution_kt?: number;
    crosswind_caution_kt?: number;
  };
  [key: string]: unknown;
}

export interface AircraftProfileSummaryExtended extends AircraftProfileSummary {
  forked_from?: string | null;
}

export interface SavedRouteSummary {
  id: string;
  name: string;
  created_at: string;
  updated_at: string;
}

export interface MinimaProfileDetail {
  id: string;
  name: string;
  visibility: string;
  thresholds: MinimaThresholds;
}
