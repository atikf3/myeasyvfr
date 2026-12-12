// Weight-unit handling for the UI only. The backend is always canonical in
// pounds (lb) — matching the AFM / Gyronimo — so we convert at the input
// boundary and never send kg to the API.

export type WeightUnit = "lb" | "kg";

const LB_PER_KG = 2.20462;

export function lbToDisplay(lb: number, unit: WeightUnit): number {
  return unit === "kg" ? lb / LB_PER_KG : lb;
}

export function displayToLb(value: number, unit: WeightUnit): number {
  return unit === "kg" ? value * LB_PER_KG : value;
}

/** Round for display without trailing noise (1 dp in kg, integer in lb). */
export function roundDisplay(value: number, unit: WeightUnit): number {
  return unit === "kg" ? Math.round(value * 10) / 10 : Math.round(value);
}

export const unitLabel = (unit: WeightUnit) => unit;
