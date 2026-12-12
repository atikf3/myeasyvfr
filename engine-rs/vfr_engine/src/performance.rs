//! Performance helpers (ISA pressure / density altitude, AFM table lookup).
//! Python reference: `backend/app/engine/performance.py`.
//!
//! The formulas are the same expressions in the same order. Where Python's
//! `**` would produce a complex number (negative base, e.g. an elevation
//! above ~145 000 ft) or raise `ZeroDivisionError` (OAT = -273.15 °C), these
//! return `Err(OutOfDomain)` instead.

use std::fmt;

use crate::units::{Celsius, Feet, Hectopascals, Meters, UnitError};

pub const ISA_P0_HPA: f64 = 1013.25;
pub const ISA_T0_K: f64 = 288.15;
pub const ISA_LAPSE_C_PER_1000FT: f64 = 1.98;

const H_P_FT: f64 = 145366.45;
const N_P: f64 = 0.190284;
const H_RHO_FT: f64 = 145442.16;
const N_RHO: f64 = 0.234969;

#[derive(Debug, Clone, PartialEq)]
pub enum PerfError {
    /// The ISA formula has no real, finite result for these inputs.
    OutOfDomain,
    Unit(UnitError),
    /// An axis is empty or not strictly ascending.
    BadAxis(&'static str),
    /// `values` is not one row per pressure altitude x one column per OAT.
    BadShape,
}

impl From<UnitError> for PerfError {
    fn from(e: UnitError) -> Self {
        PerfError::Unit(e)
    }
}

impl fmt::Display for PerfError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            PerfError::OutOfDomain => f.write_str("outside the ISA formula's domain"),
            PerfError::Unit(e) => write!(f, "{e}"),
            PerfError::BadAxis(name) => {
                write!(f, "{name} must be non-empty and strictly ascending")
            }
            PerfError::BadShape => f.write_str(
                "values must have one row per pressure altitude and one column per temperature",
            ),
        }
    }
}

impl std::error::Error for PerfError {}

fn domain(v: f64) -> Result<f64, PerfError> {
    if v.is_finite() {
        Ok(v)
    } else {
        Err(PerfError::OutOfDomain)
    }
}

pub fn isa_temp_c(pressure_altitude: Feet) -> Result<Celsius, PerfError> {
    let t = 15.0 - ISA_LAPSE_C_PER_1000FT * pressure_altitude.get() / 1000.0;
    Ok(Celsius::new(domain(t)?)?)
}

/// Pressure altitude at an aerodrome from its elevation and QNH.
pub fn pressure_altitude_ft(elevation: Feet, qnh: Hectopascals) -> Result<Feet, PerfError> {
    let base = 1.0 - elevation.get() / H_P_FT;
    if base < 0.0 {
        return Err(PerfError::OutOfDomain); // Python: complex result
    }
    let station_hpa = qnh.get() * base.powf(1.0 / N_P);
    let pa = H_P_FT * (1.0 - (station_hpa / ISA_P0_HPA).powf(N_P));
    Ok(Feet::new(domain(pa)?)?)
}

/// Density altitude (dry air) from pressure altitude and OAT.
pub fn density_altitude_ft(pressure_altitude: Feet, oat: Celsius) -> Result<Feet, PerfError> {
    let base = 1.0 - pressure_altitude.get() / H_P_FT;
    let kelvin = oat.get() + 273.15;
    if base < 0.0 || kelvin == 0.0 {
        return Err(PerfError::OutOfDomain); // Python: complex / ZeroDivisionError
    }
    let pressure_ratio = base.powf(1.0 / N_P);
    let density_ratio = pressure_ratio * ISA_T0_K / kelvin;
    if density_ratio < 0.0 {
        return Err(PerfError::OutOfDomain); // below absolute zero: complex
    }
    let da = H_RHO_FT * (1.0 - density_ratio.powf(N_RHO));
    Ok(Feet::new(domain(da)?)?)
}

/// A digitised AFM chart: value (metres) by pressure altitude x OAT.
#[derive(Debug, Clone, PartialEq)]
pub struct PerfTable {
    pressure_altitudes_ft: Vec<f64>,
    temperatures_c: Vec<f64>,
    values: Vec<Vec<Meters>>,
}

fn check_axis(axis: &[f64], name: &'static str) -> Result<(), PerfError> {
    if axis.is_empty()
        || axis.iter().any(|x| !x.is_finite())
        || axis.windows(2).any(|w| !matches!(w, [a, b] if b > a))
    {
        return Err(PerfError::BadAxis(name));
    }
    Ok(())
}

impl PerfTable {
    /// Python `PerformanceTable` validation: finite, strictly ascending,
    /// non-empty axes; finite, non-negative cells; consistent shape.
    pub fn new(
        pressure_altitudes_ft: Vec<f64>,
        temperatures_c: Vec<f64>,
        values: Vec<Vec<f64>>,
    ) -> Result<PerfTable, PerfError> {
        check_axis(&pressure_altitudes_ft, "pressure_altitudes_ft")?;
        check_axis(&temperatures_c, "temperatures_c")?;
        if values.len() != pressure_altitudes_ft.len()
            || values.iter().any(|r| r.len() != temperatures_c.len())
        {
            return Err(PerfError::BadShape);
        }
        let values = values
            .into_iter()
            .map(|r| {
                r.into_iter()
                    .map(Meters::new)
                    .collect::<Result<Vec<_>, _>>()
            })
            .collect::<Result<Vec<_>, _>>()?;
        Ok(PerfTable {
            pressure_altitudes_ft,
            temperatures_c,
            values,
        })
    }

    fn cell(&self, r: usize, c: usize) -> f64 {
        // Indices come from `bracket`, always in range; 0.0 is unreachable.
        self.values
            .get(r)
            .and_then(|row| row.get(c))
            .map_or(0.0, |m| m.get())
    }

    /// Python `table_lookup`: bilinear interpolation, `None` outside the
    /// table (never extrapolates) or for a non-finite coordinate.
    pub fn lookup(&self, pressure_altitude: f64, oat_c: f64) -> Option<Meters> {
        if !(pressure_altitude.is_finite() && oat_c.is_finite()) {
            return None;
        }
        let (r0, r1, wr) = bracket(&self.pressure_altitudes_ft, pressure_altitude)?;
        let (c0, c1, wc) = bracket(&self.temperatures_c, oat_c)?;
        let low = self.cell(r0, c0) * (1.0 - wc) + self.cell(r0, c1) * wc;
        let high = self.cell(r1, c0) * (1.0 - wc) + self.cell(r1, c1) * wc;
        Meters::new(low * (1.0 - wr) + high * wr).ok()
    }
}

/// Python `_bracket`: indices around `x` on an ascending axis and the
/// weight of the upper one; `None` outside `[axis[0], axis[-1]]`.
fn bracket(axis: &[f64], x: f64) -> Option<(usize, usize, f64)> {
    let (first, last) = (*axis.first()?, *axis.last()?);
    if x < first || x > last {
        return None;
    }
    if axis.len() == 1 {
        return Some((0, 0, 0.0));
    }
    let j = axis.partition_point(|a| *a <= x).clamp(1, axis.len() - 1); // bisect_right
    let i = j - 1;
    let (ai, aj) = (*axis.get(i)?, *axis.get(j)?);
    Some((i, j, (x - ai) / (aj - ai)))
}

#[cfg(test)]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;

    #[test]
    fn isa_sea_level() {
        let pa = pressure_altitude_ft(Feet::new(0.0).unwrap(), Hectopascals::new(1013.25).unwrap())
            .unwrap();
        assert!(pa.get().abs() < 1e-6);
        let da = density_altitude_ft(Feet::new(0.0).unwrap(), Celsius::new(15.0).unwrap()).unwrap();
        assert!(da.get().abs() < 1.0);
        assert_eq!(isa_temp_c(Feet::new(1000.0).unwrap()).unwrap().get(), 13.02);
    }

    #[test]
    fn out_of_domain() {
        let q = Hectopascals::new(1013.0).unwrap();
        assert!(pressure_altitude_ft(Feet::new(2e5).unwrap(), q).is_err());
        assert!(
            density_altitude_ft(Feet::new(0.0).unwrap(), Celsius::new(-273.15).unwrap()).is_err()
        );
        assert!(
            density_altitude_ft(Feet::new(0.0).unwrap(), Celsius::new(-300.0).unwrap()).is_err()
        );
    }

    #[test]
    fn lookup() {
        let t = PerfTable::new(
            vec![0.0, 2000.0, 4000.0],
            vec![-10.0, 10.0, 30.0],
            vec![
                vec![300.0, 320.0, 340.0],
                vec![340.0, 360.0, 380.0],
                vec![380.0, 400.0, 420.0],
            ],
        )
        .unwrap();
        assert_eq!(t.lookup(1000.0, 0.0).unwrap().get(), 330.0);
        assert_eq!(t.lookup(4000.0, 30.0).unwrap().get(), 420.0);
        assert!(t.lookup(4000.1, 30.0).is_none());
        assert!(t.lookup(f64::NAN, 0.0).is_none());
        assert!(PerfTable::new(vec![0.0, 0.0], vec![0.0], vec![vec![1.0], vec![1.0]]).is_err());
        assert!(PerfTable::new(vec![], vec![0.0], vec![]).is_err());
        assert!(PerfTable::new(vec![0.0], vec![0.0, 1.0], vec![vec![1.0]]).is_err());
        let single = PerfTable::new(vec![0.0], vec![5.0], vec![vec![7.0]]).unwrap();
        assert_eq!(single.lookup(0.0, 5.0).unwrap().get(), 7.0);
    }
}
