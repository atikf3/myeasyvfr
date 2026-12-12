//! Weight & balance (spec 6.1). Python reference:
//! `backend/app/engine/weight_balance.py` (+ the `Aircraft` / `CGEnvelope`
//! validation of `backend/app/models/aircraft.py`).
//!
//! An [`Aircraft`] can only be built through [`Aircraft::new`], which applies
//! the Python model's checks (positive weights/density, finite arms, unique
//! station names, a simple non-degenerate CG polygon). Loads arrive as raw
//! numbers and are validated one by one: a non-finite or negative load is
//! reported in `invalid_loads` and counted as 0 lb (NOGO), a load on a key
//! that is not a station is reported in `unknown_stations` (NOGO, never
//! placed at an invented arm).

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

use crate::flag::Flag;
use crate::pycompat::{f0, f1, py_sum};
use crate::units::{FuelDensity, Inches, Pounds, UnitError, UsGallons};

/// Weight tolerance on the MTOW check (lb), as in Python.
pub const MTOW_TOLERANCE_LB: f64 = 1e-6;
/// Maximum number of raw envelope vertices (Python `max_length=64`).
pub const MAX_ENVELOPE_VERTICES: usize = 64;
/// Maximum number of stations (Python `max_length=32`).
pub const MAX_STATIONS: usize = 32;

#[derive(Debug, Clone, PartialEq)]
pub enum AircraftError {
    Unit(UnitError),
    EmptyStationName,
    DuplicateStations(Vec<String>),
    TooManyStations,
    TooManyVertices,
    TooFewVertices,
    DegenerateEnvelope,
    SelfIntersectingEnvelope,
}

impl From<UnitError> for AircraftError {
    fn from(e: UnitError) -> Self {
        AircraftError::Unit(e)
    }
}

impl fmt::Display for AircraftError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            AircraftError::Unit(e) => write!(f, "{e}"),
            AircraftError::EmptyStationName => f.write_str("station name must not be empty"),
            AircraftError::DuplicateStations(d) => write!(f, "duplicate station name(s): {d:?}"),
            AircraftError::TooManyStations => write!(f, "at most {MAX_STATIONS} stations"),
            AircraftError::TooManyVertices => {
                write!(f, "at most {MAX_ENVELOPE_VERTICES} envelope vertices")
            }
            AircraftError::TooFewVertices => {
                f.write_str("CG envelope needs at least 3 distinct vertices, each used once")
            }
            AircraftError::DegenerateEnvelope => {
                f.write_str("CG envelope is degenerate (zero area)")
            }
            AircraftError::SelfIntersectingEnvelope => {
                f.write_str("CG envelope polygon is self-intersecting")
            }
        }
    }
}

impl std::error::Error for AircraftError {}

/// A loadable position with a fixed arm, from the AFM.
#[derive(Debug, Clone, PartialEq)]
pub struct Station {
    name: String,
    arm: Inches,
    max_weight: Option<Pounds>,
}

impl Station {
    pub fn new(
        name: impl Into<String>,
        arm_in: f64,
        max_weight_lb: Option<f64>,
    ) -> Result<Station, AircraftError> {
        let name = name.into();
        if name.is_empty() {
            return Err(AircraftError::EmptyStationName);
        }
        Ok(Station {
            name,
            arm: Inches::new(arm_in)?,
            max_weight: max_weight_lb.map(Pounds::new).transpose()?,
        })
    }

    pub fn name(&self) -> &str {
        &self.name
    }

    pub fn arm(&self) -> Inches {
        self.arm
    }

    pub fn max_weight(&self) -> Option<Pounds> {
        self.max_weight
    }
}

/// A finite (weight, cg) vertex. Any sign, as in the Python model.
pub type Vertex = (f64, f64);

/// Certified CG envelope: a validated simple polygon in (weight, cg) space.
#[derive(Debug, Clone, PartialEq)]
pub struct CgEnvelope {
    vertices: Vec<Vertex>,
}

fn cross(o: Vertex, a: Vertex, b: Vertex) -> f64 {
    (a.0 - o.0) * (b.1 - o.1) - (a.1 - o.1) * (b.0 - o.0)
}

/// Python `_segments_touch`: closed segments share at least one point.
fn segments_touch(p1: Vertex, p2: Vertex, q1: Vertex, q2: Vertex) -> bool {
    let d1 = cross(q1, q2, p1);
    let d2 = cross(q1, q2, p2);
    let d3 = cross(p1, p2, q1);
    let d4 = cross(p1, p2, q2);
    if ((d1 > 0.0) != (d2 > 0.0))
        && d1 != 0.0
        && d2 != 0.0
        && ((d3 > 0.0) != (d4 > 0.0))
        && d3 != 0.0
        && d4 != 0.0
    {
        return true;
    }
    let on = |a: Vertex, b: Vertex, c: Vertex, d: f64| {
        d == 0.0
            && a.0.min(b.0) <= c.0
            && c.0 <= a.0.max(b.0)
            && a.1.min(b.1) <= c.1
            && c.1 <= a.1.max(b.1)
    };
    on(q1, q2, p1, d1) || on(q1, q2, p2, d2) || on(p1, p2, q1, d3) || on(p1, p2, q2, d4)
}

impl CgEnvelope {
    /// Python `CGEnvelope._simple_polygon`: drop consecutive duplicates and
    /// a closing vertex equal to the first; then require >= 3 distinct
    /// vertices each used once, non-zero area (scale-aware), and no
    /// self-intersection.
    pub fn new(raw: &[Vertex]) -> Result<CgEnvelope, AircraftError> {
        if raw.len() > MAX_ENVELOPE_VERTICES {
            return Err(AircraftError::TooManyVertices);
        }
        for &(x, y) in raw {
            if !x.is_finite() || !y.is_finite() {
                return Err(UnitError::NonFinite {
                    quantity: "CG envelope vertex",
                }
                .into());
            }
        }
        let mut pts: Vec<Vertex> = Vec::with_capacity(raw.len());
        for &p in raw {
            if pts.last() != Some(&p) {
                pts.push(p);
            }
        }
        if pts.len() > 1 && pts.first() == pts.last() {
            pts.pop();
        }
        let n = pts.len();
        let mut distinct = 0;
        for (i, p) in pts.iter().enumerate() {
            if !pts.iter().take(i).any(|q| q == p) {
                distinct += 1;
            }
        }
        if distinct < 3 || distinct != n {
            return Err(AircraftError::TooFewVertices);
        }
        let next = |i: usize| pts.get((i + 1) % n).copied().unwrap_or((0.0, 0.0));
        let at = |i: usize| pts.get(i).copied().unwrap_or((0.0, 0.0));
        let area2 = py_sum((0..n).map(|i| {
            let (a, b) = (at(i), next(i));
            a.0 * b.1 - b.0 * a.1
        }));
        let fold = |f: fn(f64, f64) -> f64, init: f64, sel: fn(&Vertex) -> f64| {
            pts.iter().map(sel).fold(init, f)
        };
        let span_x =
            fold(f64::max, f64::NEG_INFINITY, |p| p.0) - fold(f64::min, f64::INFINITY, |p| p.0);
        let span_y =
            fold(f64::max, f64::NEG_INFINITY, |p| p.1) - fold(f64::min, f64::INFINITY, |p| p.1);
        let scale = (span_x * span_y).max(1e-300);
        if !area2.is_finite() || area2.abs() <= 1e-9 * scale {
            return Err(AircraftError::DegenerateEnvelope);
        }
        for i in 0..n {
            for j in (i + 1)..n {
                if j == i + 1 || (i == 0 && j == n - 1) {
                    continue; // adjacent edges share a vertex by construction
                }
                if segments_touch(at(i), next(i), at(j), next(j)) {
                    return Err(AircraftError::SelfIntersectingEnvelope);
                }
            }
        }
        Ok(CgEnvelope { vertices: pts })
    }

    pub fn vertices(&self) -> &[Vertex] {
        &self.vertices
    }
}

/// Python `_on_segment` (tolerance 1e-9, scaled by the edge length).
fn on_segment(px: f64, py: f64, a: Vertex, b: Vertex) -> bool {
    const TOL: f64 = 1e-9;
    let (x1, y1) = a;
    let (x2, y2) = b;
    let c = (x2 - x1) * (py - y1) - (y2 - y1) * (px - x1);
    if c.abs() > TOL * 1.0_f64.max((x2 - x1).abs() + (y2 - y1).abs()) {
        return false;
    }
    x1.min(x2) - TOL <= px
        && px <= x1.max(x2) + TOL
        && y1.min(y2) - TOL <= py
        && py <= y1.max(y2) + TOL
}

/// Ray casting in (x = weight, y = cg). A point on an edge (within
/// tolerance) is inside: a CG on the certified limit is legal. The polygon
/// is closed implicitly (last vertex -> first).
pub fn point_in_polygon(weight: f64, cg: f64, envelope: &CgEnvelope) -> bool {
    let pts = envelope.vertices();
    let n = pts.len();
    let mut inside = false;
    for (i, &a) in pts.iter().enumerate() {
        let b = pts.get((i + 1) % n).copied().unwrap_or(a);
        if on_segment(weight, cg, a, b) {
            return true;
        }
        let (x1, y1) = a;
        let (x2, y2) = b;
        if (y1 > cg) != (y2 > cg) {
            let x_intersect = (x2 - x1) * (cg - y1) / (y2 - y1) + x1;
            if weight < x_intersect {
                inside = !inside;
            }
        }
    }
    inside
}

/// One airframe's certified W&B figures.
#[derive(Debug, Clone, PartialEq)]
pub struct Aircraft {
    empty_weight: Pounds,
    empty_arm: Inches,
    mtow: Pounds,
    fuel_arm: Inches,
    density: FuelDensity,
    stations: Vec<Station>,
    envelope: CgEnvelope,
}

impl Aircraft {
    /// Empty weight and MTOW must be `> 0` (Python `gt=0`).
    pub fn new(
        empty_weight_lb: f64,
        empty_arm_in: f64,
        mtow_lb: f64,
        fuel_arm_in: f64,
        density: FuelDensity,
        stations: Vec<Station>,
        envelope: CgEnvelope,
    ) -> Result<Aircraft, AircraftError> {
        if stations.len() > MAX_STATIONS {
            return Err(AircraftError::TooManyStations);
        }
        let mut seen = BTreeSet::new();
        let mut dupes = BTreeSet::new();
        for s in &stations {
            if !seen.insert(s.name.as_str()) {
                dupes.insert(s.name.clone());
            }
        }
        if !dupes.is_empty() {
            return Err(AircraftError::DuplicateStations(
                dupes.into_iter().collect(),
            ));
        }
        Ok(Aircraft {
            empty_weight: Pounds::new_positive(empty_weight_lb)?,
            empty_arm: Inches::new(empty_arm_in)?,
            mtow: Pounds::new_positive(mtow_lb)?,
            fuel_arm: Inches::new(fuel_arm_in)?,
            density,
            stations,
            envelope,
        })
    }

    pub fn mtow(&self) -> Pounds {
        self.mtow
    }

    pub fn envelope(&self) -> &CgEnvelope {
        &self.envelope
    }

    pub fn stations(&self) -> &[Station] {
        &self.stations
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct WbRow {
    pub name: String,
    pub weight: Pounds,
    /// `None`: unknown station (no arm, no moment).
    pub arm: Option<Inches>,
}

impl WbRow {
    pub fn moment_in_lb(&self) -> Option<f64> {
        self.arm.map(|a| self.weight.get() * a.get())
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct WbResult {
    pub rows: Vec<WbRow>,
    pub total_weight: Pounds,
    /// Finite (signed: arms can be negative).
    pub total_moment_in_lb: f64,
    pub cg: Inches,
    pub mtow: Pounds,
    pub within_mtow: bool,
    pub within_envelope: bool,
    pub station_overloads: Vec<String>,
    pub flag: Flag,
    pub unknown_stations: Vec<String>,
    pub invalid_loads: Vec<String>,
}

impl WbResult {
    pub fn cg_determined(&self) -> bool {
        self.unknown_stations.is_empty() && self.invalid_loads.is_empty()
    }

    pub fn over_by_lb(&self) -> f64 {
        (self.total_weight.get() - self.mtow.get()).max(0.0)
    }
}

/// The `invalid_loads` entry reported when a total overflows (Python
/// `NOT_FINITE_TOTAL`).
pub const NOT_FINITE_TOTAL: &str = "total (not finite)";

/// Python `compute_weight_balance`. `load_lb` values are raw pounds (convert
/// kg first); `fuel_usg` is raw US gallons.
///
/// Total. Valid inputs can still overflow an intermediate (fuel near 1e308
/// USG, sums of huge loads): the result is then a clean NOGO with zeroed
/// rows and totals and a [`NOT_FINITE_TOTAL`] entry in `invalid_loads`, never
/// an infinite or NaN figure (as in Python).
pub fn compute_weight_balance(
    aircraft: &Aircraft,
    load_lb: &BTreeMap<String, f64>,
    fuel_usg: f64,
) -> WbResult {
    let mut rows = vec![WbRow {
        name: "Empty aircraft".to_string(),
        weight: aircraft.empty_weight,
        arm: Some(aircraft.empty_arm),
    }];
    let mut overloads = Vec::new();
    let mut invalid = Vec::new();
    let mut overflow = false;

    let mut usable = |name: &str, value: f64| -> Pounds {
        Pounds::new(value).unwrap_or_else(|_| {
            invalid.push(name.to_string());
            Pounds::ZERO
        })
    };

    for station in &aircraft.stations {
        let w = usable(
            &station.name,
            load_lb.get(&station.name).copied().unwrap_or(0.0),
        );
        if let Some(max) = station.max_weight
            && w > max
        {
            overloads.push(format!(
                "{}: {} lb > {} lb limit",
                station.name,
                f0(w.get()),
                f0(max.get())
            ));
        }
        rows.push(WbRow {
            name: station.name.clone(),
            weight: w,
            arm: Some(station.arm),
        });
    }

    // Unknown keys, sorted (BTreeMap iterates in sorted order, matching
    // Python's sorted() on str: both order by code point).
    let mut unknown = Vec::new();
    let mut unknown_weight = Pounds::ZERO;
    for (name, &value) in load_lb {
        if aircraft.stations.iter().any(|s| s.name == *name) {
            continue;
        }
        let w = usable(name, value);
        if w > Pounds::ZERO {
            unknown.push((name.clone(), w));
            unknown_weight = unknown_weight.checked_add(w).unwrap_or_else(|_| {
                overflow = true;
                Pounds::ZERO
            });
        }
    }

    let fuel = UsGallons::new(fuel_usg).unwrap_or_else(|_| {
        invalid.push("fuel".to_string());
        UsGallons::ZERO
    });
    let fuel_lb = fuel.to_pounds(aircraft.density).unwrap_or_else(|_| {
        overflow = true;
        Pounds::ZERO
    });
    rows.push(WbRow {
        name: format!("Fuel ({} USG)", f1(fuel.get())),
        weight: fuel_lb,
        arm: Some(aircraft.fuel_arm),
    });

    // Python sums with the built-in (compensated) `sum`.
    let known_raw = py_sum(rows.iter().map(|r| r.weight.get()));
    let total_moment = py_sum(rows.iter().map(|r| r.moment_in_lb().unwrap_or(0.0)));
    // known_raw >= empty weight > 0 unless it overflowed.
    let cg_raw = total_moment / known_raw;
    let total_raw = known_raw + unknown_weight.get();
    let unknown_names: Vec<String> = unknown.iter().map(|(n, _)| n.clone()).collect();
    for (name, w) in unknown {
        rows.push(WbRow {
            name: format!("{name} (unknown station)"),
            weight: w,
            arm: None,
        });
    }

    let totals = (|| {
        Some((
            Pounds::new(total_raw).ok()?,
            Inches::new(cg_raw).ok()?,
            Pounds::new(known_raw).ok()?,
            Inches::new(total_moment).ok()?,
        ))
    })();
    let Some((total_weight, cg, _, _)) = totals.filter(|_| !overflow) else {
        invalid.push(NOT_FINITE_TOTAL.to_string());
        for row in rows.iter_mut().skip(1) {
            row.weight = Pounds::ZERO;
        }
        return WbResult {
            rows,
            total_weight: Pounds::ZERO,
            total_moment_in_lb: 0.0,
            cg: Inches::ZERO,
            mtow: aircraft.mtow,
            within_mtow: false,
            within_envelope: false,
            station_overloads: overloads,
            flag: Flag::Nogo,
            unknown_stations: unknown_names,
            invalid_loads: invalid,
        };
    };

    let within_mtow = total_weight.get() <= aircraft.mtow.get() + MTOW_TOLERANCE_LB;
    let within_envelope = unknown_names.is_empty()
        && point_in_polygon(total_weight.get(), cg.get(), &aircraft.envelope);

    let flag = if !within_mtow
        || !within_envelope
        || !overloads.is_empty()
        || !unknown_names.is_empty()
        || !invalid.is_empty()
    {
        Flag::Nogo
    } else {
        Flag::Ok
    };

    WbResult {
        rows,
        total_weight,
        total_moment_in_lb: total_moment,
        cg,
        mtow: aircraft.mtow,
        within_mtow,
        within_envelope,
        station_overloads: overloads,
        flag,
        unknown_stations: unknown_names,
        invalid_loads: invalid,
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;

    fn aircraft() -> Aircraft {
        let env = CgEnvelope::new(&[
            (1600.0, 83.0),
            (1950.0, 83.0),
            (2325.0, 87.0),
            (2325.0, 93.0),
            (1600.0, 93.0),
        ])
        .unwrap();
        Aircraft::new(
            1450.0,
            87.0,
            2325.0,
            95.0,
            FuelDensity::AVGAS,
            vec![
                Station::new("front_seats", 80.5, None).unwrap(),
                Station::new("rear_seats", 118.1, None).unwrap(),
                Station::new("baggage", 142.8, Some(200.0)).unwrap(),
            ],
            env,
        )
        .unwrap()
    }

    fn loads(pairs: &[(&str, f64)]) -> BTreeMap<String, f64> {
        pairs.iter().map(|(k, v)| (k.to_string(), *v)).collect()
    }

    #[test]
    fn normal_load_is_ok() {
        let r = compute_weight_balance(&aircraft(), &loads(&[("front_seats", 350.0)]), 30.0);
        assert_eq!(r.flag, Flag::Ok);
        assert_eq!(r.total_weight.get(), 1450.0 + 350.0 + 180.0);
        assert_eq!(r.rows.last().unwrap().name, "Fuel (30.0 USG)");
    }

    #[test]
    fn mtow_tolerance() {
        let ac = aircraft();
        // Exactly MTOW: 1450 + 875 = 2325 (rear seats moves CG aft into envelope).
        let r = compute_weight_balance(
            &ac,
            &loads(&[("front_seats", 500.0), ("rear_seats", 375.0)]),
            0.0,
        );
        assert!(r.within_mtow);
        let r = compute_weight_balance(
            &ac,
            &loads(&[("front_seats", 500.0), ("rear_seats", 375.01)]),
            0.0,
        );
        assert!(!r.within_mtow);
        assert_eq!(r.flag, Flag::Nogo);
    }

    #[test]
    fn unknown_station_is_nogo() {
        let r = compute_weight_balance(
            &aircraft(),
            &loads(&[("bagage", 20.0), ("zero", 0.0)]),
            20.0,
        );
        assert_eq!(r.flag, Flag::Nogo);
        assert_eq!(r.unknown_stations, vec!["bagage".to_string()]);
        assert!(!r.within_envelope);
        assert_eq!(r.rows.last().unwrap().name, "bagage (unknown station)");
        assert!(r.rows.last().unwrap().arm.is_none());
    }

    #[test]
    fn invalid_loads_and_overload() {
        let r = compute_weight_balance(
            &aircraft(),
            &loads(&[("front_seats", f64::NAN), ("baggage", 250.0), ("x", -1.0)]),
            f64::INFINITY,
        );
        assert_eq!(r.flag, Flag::Nogo);
        assert_eq!(r.invalid_loads, vec!["front_seats", "x", "fuel"]);
        assert_eq!(r.station_overloads, vec!["baggage: 250 lb > 200 lb limit"]);
    }

    #[test]
    fn boundary_and_closing_vertex() {
        let env = CgEnvelope::new(&[
            (0.0, 0.0),
            (10.0, 0.0),
            (10.0, 10.0),
            (0.0, 10.0),
            (0.0, 0.0),
        ])
        .unwrap();
        assert_eq!(env.vertices().len(), 4);
        assert!(point_in_polygon(10.0, 5.0, &env)); // on edge
        assert!(point_in_polygon(0.0, 0.0, &env)); // on vertex
        assert!(point_in_polygon(5.0, 5.0, &env));
        assert!(!point_in_polygon(10.0 + 1e-6, 5.0, &env));
        assert!(CgEnvelope::new(&[(0.0, 0.0), (1.0, 1.0), (2.0, 2.0)]).is_err());
        assert!(CgEnvelope::new(&[(0.0, 0.0), (1.0, 1.0), (1.0, 0.0), (0.0, 1.0)]).is_err());
        assert!(CgEnvelope::new(&[(0.0, 0.0), (1.0, 0.0)]).is_err());
        assert!(CgEnvelope::new(&[(0.0, f64::NAN), (1.0, 0.0), (1.0, 1.0)]).is_err());
    }

    #[test]
    fn overflow_is_a_clean_nogo() {
        let r = compute_weight_balance(&aircraft(), &loads(&[]), f64::MAX);
        assert_eq!(r.flag, Flag::Nogo);
        assert_eq!(r.invalid_loads, vec![NOT_FINITE_TOTAL.to_string()]);
        assert_eq!(r.total_weight.get(), 0.0);
        assert_eq!(r.cg.get(), 0.0);
        assert!(!r.within_mtow && !r.within_envelope);
        assert!(r.rows.iter().skip(1).all(|row| row.weight.get() == 0.0));
    }
}
