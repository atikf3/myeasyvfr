//! Nav log: wind triangle per leg (spec 6.3). Python reference:
//! `backend/app/engine/navlog.py`.
//!
//! ```text
//! wca = asin(ws * sin(wind_dir - tc) / tas)
//! th  = tc + wca
//! gs  = tas*cos(wca) - ws*cos(wind_dir - tc)   <- MINUS: documented deviation
//! mh  = th + mag_var                            (WEST positive, EAST negative)
//! ete_min = distance / gs * 60 ; fuel = ete_min / 60 * burn
//! ```
//!
//! An unflyable leg is the [`LegOutcome::Infeasible`] variant: there is no
//! "GS = inf" or "WCA = None" to forget to check, and a [`FeasibleLeg`] can
//! only hold finite, validated quantities. Route totals are a
//! [`RouteTotals`] enum for the same reason.

use std::fmt;

use crate::pycompat::{f0, py_max, py_sum};
use crate::units::{
    Bearing, Degrees, Knots, Minutes, NauticalMiles, SignedDegrees, UnitError, UsGallons,
    UsGallonsPerHour,
};

/// Ground speeds at or below this mean "no progress along the course".
pub const MIN_GROUND_SPEED_KT: f64 = 1e-6;

const DEG_PER_RAD: f64 = 180.0 / std::f64::consts::PI; // Python math.degrees
const RAD_PER_DEG: f64 = std::f64::consts::PI / 180.0; // Python math.radians

/// One leg as entered: validated course and distance.
#[derive(Debug, Clone, PartialEq)]
pub struct Leg {
    pub from_wp: String,
    pub to_wp: String,
    pub true_course: Bearing,
    pub distance: NauticalMiles,
}

impl Leg {
    /// Course: any finite angle, kept as entered. Distance: finite and `> 0`
    /// (the Python `Leg` model's `gt=0`).
    pub fn new(
        from_wp: impl Into<String>,
        to_wp: impl Into<String>,
        true_course_deg: f64,
        distance_nm: f64,
    ) -> Result<Leg, UnitError> {
        Ok(Leg {
            from_wp: from_wp.into(),
            to_wp: to_wp.into(),
            true_course: Bearing::new(true_course_deg)?,
            distance: NauticalMiles::new_positive(distance_nm)?,
        })
    }
}

/// Route-wide inputs of the wind triangle, validated.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WindTriangle {
    /// `> 0`.
    pub tas: Knots,
    pub wind_dir: Bearing,
    pub wind_speed: Knots,
    pub mag_var: SignedDegrees,
    pub burn: UsGallonsPerHour,
}

/// Why a leg cannot be flown (or computed). `Display` gives the exact
/// Python `infeasible_reason` text.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum InfeasibleReason {
    /// Some input was NaN / infinite.
    InvalidNonFinite,
    /// TAS or distance not `> 0`, or wind speed / burn negative.
    InvalidRange,
    /// `|ws * sin(wind_dir - tc)| > tas`: no heading holds the course.
    CrosswindExceedsTas { crosswind_kt: f64, tas_kt: f64 },
    /// Ground speed `<= MIN_GROUND_SPEED_KT`.
    NoProgress {
        ground_speed_kt: f64,
        headwind_kt: f64,
        tas_kt: f64,
    },
    /// ETE or leg fuel would overflow.
    NonFiniteLegTime,
}

impl fmt::Display for InfeasibleReason {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match *self {
            InfeasibleReason::InvalidNonFinite => f.write_str("invalid input (non-finite number)"),
            InfeasibleReason::InvalidRange => {
                f.write_str("invalid input (TAS/distance must be > 0, wind/burn >= 0)")
            }
            InfeasibleReason::CrosswindExceedsTas {
                crosswind_kt,
                tas_kt,
            } => write!(
                f,
                "crosswind component {} kt exceeds TAS {} kt — course cannot be held",
                f0(crosswind_kt.abs()),
                f0(tas_kt)
            ),
            InfeasibleReason::NoProgress {
                ground_speed_kt,
                headwind_kt,
                tas_kt,
            } => write!(
                f,
                "ground speed {} kt: headwind {} kt at or above TAS {} kt — no progress along the course",
                f0(py_max(ground_speed_kt, 0.0)),
                f0(headwind_kt),
                f0(tas_kt)
            ),
            InfeasibleReason::NonFiniteLegTime => {
                f.write_str("ground speed too low for a finite leg time")
            }
        }
    }
}

/// Every derived quantity of a flyable leg; all finite by construction.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FeasibleLeg {
    /// In `[-90, 90]`.
    pub wca: SignedDegrees,
    pub true_heading: Degrees,
    pub mag_heading: Degrees,
    /// `> MIN_GROUND_SPEED_KT`.
    pub ground_speed: Knots,
    pub ete: Minutes,
    pub fuel: UsGallons,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum LegOutcome {
    Feasible(FeasibleLeg),
    Infeasible { reason: InfeasibleReason },
}

impl LegOutcome {
    pub fn is_feasible(&self) -> bool {
        matches!(self, LegOutcome::Feasible(_))
    }
}

fn infeasible(reason: InfeasibleReason) -> LegOutcome {
    LegOutcome::Infeasible { reason }
}

/// Validate raw numbers in Python's order: first "all finite", then ranges.
/// The course is returned normalised.
pub fn validate(
    true_course_deg: f64,
    distance_nm: f64,
    tas_kt: f64,
    wind_dir_deg: f64,
    wind_speed_kt: f64,
    mag_var_deg: f64,
    burn_gph: f64,
) -> Result<(Bearing, NauticalMiles, WindTriangle), InfeasibleReason> {
    use InfeasibleReason::{InvalidNonFinite, InvalidRange};
    let all = [
        true_course_deg,
        distance_nm,
        tas_kt,
        wind_dir_deg,
        wind_speed_kt,
        mag_var_deg,
        burn_gph,
    ];
    if !all.iter().all(|x| x.is_finite()) {
        return Err(InvalidNonFinite);
    }
    let range = |_| InvalidRange;
    let tas = Knots::new_positive(tas_kt).map_err(range)?;
    let wind_speed = Knots::new(wind_speed_kt).map_err(range)?;
    let distance = NauticalMiles::new_positive(distance_nm).map_err(range)?;
    let burn = UsGallonsPerHour::new(burn_gph).map_err(range)?;
    // Finite was checked above, so these cannot fail; map anyway (no panics).
    let tc = Bearing::new(true_course_deg).map_err(|_| InvalidNonFinite)?;
    let wind_dir = Bearing::new(wind_dir_deg).map_err(|_| InvalidNonFinite)?;
    let mag_var = SignedDegrees::new(mag_var_deg).map_err(|_| InvalidNonFinite)?;
    Ok((
        tc,
        distance,
        WindTriangle {
            tas,
            wind_dir,
            wind_speed,
            mag_var,
            burn,
        },
    ))
}

/// Wind triangle for one leg, on validated inputs.
pub fn compute_leg(tc: Bearing, distance: NauticalMiles, w: &WindTriangle) -> LegOutcome {
    let tas = w.tas.get();
    let ws = w.wind_speed.get();
    let wind_angle = (w.wind_dir.get() - tc.get()) * RAD_PER_DEG;

    // |sin_wca| > 1: crosswind exceeds TAS. Not clamped into a plausible WCA.
    let crosswind = ws * wind_angle.sin();
    let sin_wca = crosswind / tas;
    if sin_wca.abs() > 1.0 + 1e-12 {
        return infeasible(InfeasibleReason::CrosswindExceedsTas {
            crosswind_kt: crosswind,
            tas_kt: tas,
        });
    }
    let sin_wca = sin_wca.clamp(-1.0, 1.0); // only rounding noise past this point
    let wca = sin_wca.asin() * DEG_PER_RAD;

    let headwind = ws * wind_angle.cos();
    let gs = tas * (wca * RAD_PER_DEG).cos() - headwind;
    // Python `not gs > MIN`: also catches NaN (incomparable).
    if gs.partial_cmp(&MIN_GROUND_SPEED_KT) != Some(std::cmp::Ordering::Greater) {
        return infeasible(InfeasibleReason::NoProgress {
            ground_speed_kt: gs,
            headwind_kt: headwind,
            tas_kt: tas,
        });
    }

    let ete_min = distance.get() / gs * 60.0;
    let fuel = ete_min / 60.0 * w.burn.get();

    let parts = (
        SignedDegrees::new(wca),
        Degrees::new(tc.get() + wca),
        Knots::new(gs),
        Minutes::new(ete_min),
        UsGallons::new(fuel),
    );
    let (Ok(wca), Ok(th), Ok(gs), Ok(ete), Ok(fuel)) = parts else {
        return infeasible(InfeasibleReason::NonFiniteLegTime);
    };
    let Ok(mh) = Degrees::new(th.get() + w.mag_var.get()) else {
        return infeasible(InfeasibleReason::NonFiniteLegTime);
    };
    LegOutcome::Feasible(FeasibleLeg {
        wca,
        true_heading: th,
        mag_heading: mh,
        ground_speed: gs,
        ete,
        fuel,
    })
}

/// Python `compute_leg` on raw numbers: invalid input is an infeasible leg.
pub fn compute_leg_raw(
    true_course_deg: f64,
    distance_nm: f64,
    tas_kt: f64,
    wind_dir_deg: f64,
    wind_speed_kt: f64,
    mag_var_deg: f64,
    burn_gph: f64,
) -> LegOutcome {
    match validate(
        true_course_deg,
        distance_nm,
        tas_kt,
        wind_dir_deg,
        wind_speed_kt,
        mag_var_deg,
        burn_gph,
    ) {
        Ok((tc, dist, w)) => compute_leg(tc, dist, &w),
        Err(reason) => infeasible(reason),
    }
}

/// Route totals exist only when every leg is flyable and the distance, time
/// and fuel sums are all finite.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum RouteTotals {
    Flyable { ete: Minutes, fuel: UsGallons },
    NotFlyable,
}

#[derive(Debug, Clone, PartialEq)]
pub struct NavLog {
    pub legs: Vec<(Leg, LegOutcome)>,
    /// `None` when the sum overflows (never infinite).
    pub total_distance: Option<NauticalMiles>,
    pub totals: RouteTotals,
}

impl NavLog {
    /// Route flyable: every leg is flyable and the totals are finite.
    pub fn feasible(&self) -> bool {
        self.legs.iter().all(|(_, o)| o.is_feasible())
            && self.total_distance.is_some()
            && matches!(self.totals, RouteTotals::Flyable { .. })
    }
}

/// Python `compute_navlog`. Route-wide inputs are raw (invalid ones make
/// every leg infeasible, as in Python); legs are already validated.
///
/// Total. If the distance sum overflows, the distance and every total are
/// `None` and the route is not flyable.
pub fn compute_navlog(
    legs: Vec<Leg>,
    tas_kt: f64,
    wind_dir_deg: f64,
    wind_speed_kt: f64,
    mag_var_deg: f64,
    burn_gph: f64,
) -> NavLog {
    let out: Vec<(Leg, LegOutcome)> = legs
        .into_iter()
        .map(|leg| {
            let outcome = compute_leg_raw(
                leg.true_course.get(),
                leg.distance.get(),
                tas_kt,
                wind_dir_deg,
                wind_speed_kt,
                mag_var_deg,
                burn_gph,
            );
            (leg, outcome)
        })
        .collect();
    // Python sums with the built-in (compensated) `sum`.
    let total_distance = NauticalMiles::new(py_sum(out.iter().map(|(l, _)| l.distance.get()))).ok();
    let feasible: Option<Vec<FeasibleLeg>> = out
        .iter()
        .map(|(_, o)| match o {
            LegOutcome::Feasible(f) => Some(*f),
            LegOutcome::Infeasible { .. } => None,
        })
        .collect();
    let totals = match feasible.filter(|_| total_distance.is_some()) {
        Some(f) => {
            let ete = Minutes::new(py_sum(f.iter().map(|l| l.ete.get())));
            let fuel = UsGallons::new(py_sum(f.iter().map(|l| l.fuel.get())));
            match (ete, fuel) {
                (Ok(ete), Ok(fuel)) => RouteTotals::Flyable { ete, fuel },
                _ => RouteTotals::NotFlyable,
            }
        }
        None => RouteTotals::NotFlyable,
    };
    NavLog {
        legs: out,
        total_distance,
        totals,
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::panic)]
mod tests {
    use super::*;

    fn w(tas: f64, wd: f64, ws: f64, mv: f64) -> WindTriangle {
        validate(0.0, 1.0, tas, wd, ws, mv, 9.0).unwrap().2
    }

    fn feasible(o: LegOutcome) -> FeasibleLeg {
        match o {
            LegOutcome::Feasible(f) => f,
            LegOutcome::Infeasible { reason } => panic!("infeasible: {reason}"),
        }
    }

    #[test]
    fn headwind_reduces_ground_speed() {
        let leg = Leg::new("A", "B", 90.0, 50.0).unwrap();
        let f = feasible(compute_leg(
            leg.true_course,
            leg.distance,
            &w(100.0, 90.0, 20.0, 0.0),
        ));
        assert!((f.ground_speed.get() - 80.0).abs() < 1e-9);
        assert!(f.wca.get().abs() < 1e-9);
        assert!((f.ete.get() - 37.5).abs() < 1e-9);
        let f = feasible(compute_leg(
            leg.true_course,
            leg.distance,
            &w(100.0, 270.0, 20.0, 0.0),
        ));
        assert!((f.ground_speed.get() - 120.0).abs() < 1e-9);
    }

    #[test]
    fn mag_var_west_positive() {
        let leg = Leg::new("A", "B", 10.0, 10.0).unwrap();
        let f = feasible(compute_leg(
            leg.true_course,
            leg.distance,
            &w(100.0, 0.0, 0.0, -3.0),
        ));
        assert!((f.mag_heading.get() - 7.0).abs() < 1e-9);
        let leg = Leg::new("A", "B", 1.0, 10.0).unwrap();
        let f = feasible(compute_leg(
            leg.true_course,
            leg.distance,
            &w(100.0, 0.0, 0.0, -3.0),
        ));
        assert!((f.mag_heading.get() - 358.0).abs() < 1e-9);
    }

    #[test]
    fn infeasible_cases_and_messages() {
        let o = compute_leg_raw(0.0, 10.0, 50.0, 90.0, 60.0, 0.0, 9.0);
        let LegOutcome::Infeasible { reason } = o else {
            panic!()
        };
        assert_eq!(
            reason.to_string(),
            "crosswind component 60 kt exceeds TAS 50 kt — course cannot be held"
        );
        let o = compute_leg_raw(0.0, 10.0, 50.0, 0.0, 60.0, 0.0, 9.0);
        let LegOutcome::Infeasible { reason } = o else {
            panic!()
        };
        assert_eq!(
            reason.to_string(),
            "ground speed 0 kt: headwind 60 kt at or above TAS 50 kt — no progress along the course"
        );
        let o = compute_leg_raw(0.0, 10.0, f64::NAN, 0.0, 60.0, 0.0, 9.0);
        assert_eq!(o, infeasible(InfeasibleReason::InvalidNonFinite));
        let o = compute_leg_raw(0.0, 10.0, 0.0, 0.0, 6.0, 0.0, 9.0);
        assert_eq!(o, infeasible(InfeasibleReason::InvalidRange));
        let o = compute_leg_raw(0.0, -1.0, 100.0, f64::INFINITY, 6.0, 0.0, 9.0);
        assert_eq!(o, infeasible(InfeasibleReason::InvalidNonFinite));
        // Finite per leg, but ETE overflows.
        let o = compute_leg_raw(0.0, f64::MAX, 1.0, 0.0, 0.5, 0.0, 9.0);
        assert_eq!(o, infeasible(InfeasibleReason::NonFiniteLegTime));
    }

    #[test]
    fn distance_overflow_makes_every_total_none() {
        let legs = vec![
            Leg::new("A", "B", 0.0, 1e308).unwrap(),
            Leg::new("B", "C", 0.0, 1e308).unwrap(),
        ];
        let nav = compute_navlog(legs, 1e300, 0.0, 0.0, 0.0, 9.0);
        assert_eq!(nav.total_distance, None);
        assert_eq!(nav.totals, RouteTotals::NotFlyable);
        assert!(!nav.feasible());
    }

    #[test]
    fn totals_only_when_all_feasible() {
        let legs = vec![
            Leg::new("A", "B", 0.0, 10.0).unwrap(),
            Leg::new("B", "C", 180.0, 10.0).unwrap(),
        ];
        let nav = compute_navlog(legs.clone(), 100.0, 0.0, 101.0, 0.0, 9.0);
        assert!(!nav.feasible());
        assert_eq!(nav.totals, RouteTotals::NotFlyable);
        assert_eq!(nav.total_distance.map(|d| d.get()), Some(20.0));
        let nav = compute_navlog(legs, 100.0, 0.0, 0.0, 0.0, 9.0);
        assert!(matches!(nav.totals, RouteTotals::Flyable { .. }));
    }
}
