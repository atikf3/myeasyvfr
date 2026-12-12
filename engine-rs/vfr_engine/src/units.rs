//! Validated quantities and the only sanctioned unit conversions.
//!
//! Each newtype has a private field and a fallible constructor, so a value of
//! that type is *always* finite (and, for magnitudes, non-negative). There is
//! no `From<f64>`: every raw number crosses the boundary through `new`, which
//! is where NaN, infinity and negatives are caught (audit bug class: "a NaN
//! threshold silently disabled a check").
//!
//! Conversions exist only as named methods (`Kilograms::to_pounds`,
//! `UsGallons::to_pounds(density)`), so lb and kg, or USG and lb, cannot be
//! mixed by accident. Python reference: `backend/app/engine/units.py`.

use std::fmt;

/// kg -> lb factor used by the club (spec 6.1). Same constant as Python.
pub const KG_TO_LB: f64 = 2.20462;

/// Why a raw number was refused at the boundary.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UnitError {
    /// NaN or ±infinity (including the result of an overflowing operation).
    NonFinite { quantity: &'static str },
    /// Negative where only `>= 0` makes sense.
    Negative { quantity: &'static str },
    /// Zero or negative where only `> 0` makes sense.
    NotPositive { quantity: &'static str },
}

impl fmt::Display for UnitError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            UnitError::NonFinite { quantity } => write!(f, "{quantity}: not a finite number"),
            UnitError::Negative { quantity } => write!(f, "{quantity}: must be >= 0"),
            UnitError::NotPositive { quantity } => write!(f, "{quantity}: must be > 0"),
        }
    }
}

impl std::error::Error for UnitError {}

fn finite(v: f64, quantity: &'static str) -> Result<f64, UnitError> {
    if v.is_finite() {
        Ok(v)
    } else {
        Err(UnitError::NonFinite { quantity })
    }
}

fn non_negative(v: f64, quantity: &'static str) -> Result<f64, UnitError> {
    let v = finite(v, quantity)?;
    // `-0.0 < 0.0` is false: negative zero is accepted, as in Python.
    if v < 0.0 {
        Err(UnitError::Negative { quantity })
    } else {
        Ok(v)
    }
}

fn positive(v: f64, quantity: &'static str) -> Result<f64, UnitError> {
    let v = finite(v, quantity)?;
    if v > 0.0 {
        Ok(v)
    } else {
        Err(UnitError::NotPositive { quantity })
    }
}

macro_rules! magnitude {
    ($(#[$doc:meta])* $name:ident, $label:literal) => {
        $(#[$doc])*
        #[derive(Debug, Clone, Copy, PartialEq, PartialOrd)]
        pub struct $name(f64);

        impl $name {
            pub const ZERO: Self = Self(0.0);

            /// Finite and `>= 0`, else an error.
            pub fn new(v: f64) -> Result<Self, UnitError> {
                non_negative(v, $label).map(Self)
            }

            /// Finite and `> 0`, else an error.
            pub fn new_positive(v: f64) -> Result<Self, UnitError> {
                positive(v, $label).map(Self)
            }

            pub fn get(self) -> f64 {
                self.0
            }

            /// Sum that refuses to overflow to infinity.
            pub fn checked_add(self, other: Self) -> Result<Self, UnitError> {
                Self::new(self.0 + other.0)
            }
        }
    };
}

macro_rules! signed {
    ($(#[$doc:meta])* $name:ident, $label:literal) => {
        $(#[$doc])*
        #[derive(Debug, Clone, Copy, PartialEq, PartialOrd)]
        pub struct $name(f64);

        impl $name {
            pub const ZERO: Self = Self(0.0);

            /// Finite (any sign), else an error.
            pub fn new(v: f64) -> Result<Self, UnitError> {
                finite(v, $label).map(Self)
            }

            pub fn get(self) -> f64 {
                self.0
            }
        }
    };
}

magnitude!(
    /// Mass in pounds (all internal W&B math is lb / in).
    Pounds,
    "pounds"
);
magnitude!(
    /// Mass in kilograms; only ever converted, never computed with.
    Kilograms,
    "kilograms"
);
magnitude!(
    /// Volume of fuel in US gallons.
    UsGallons,
    "US gallons"
);
magnitude!(
    /// Fuel flow in US gallons per hour.
    UsGallonsPerHour,
    "US gallons per hour"
);
magnitude!(
    /// Speed in knots (TAS, wind speed, ground speed).
    Knots,
    "knots"
);
magnitude!(
    /// Distance in nautical miles.
    NauticalMiles,
    "nautical miles"
);
magnitude!(
    /// Duration in decimal hours.
    Hours,
    "hours"
);
magnitude!(
    /// Duration in minutes.
    Minutes,
    "minutes"
);
magnitude!(
    /// Distance in metres (AFM performance tables).
    Meters,
    "metres"
);
magnitude!(
    /// Pressure in hectopascals (QNH).
    Hectopascals,
    "hectopascals"
);

signed!(
    /// Arm in inches aft of datum. Signed: a datum aft of a station gives a
    /// negative arm, which the Python model accepts (any finite value).
    Inches,
    "inches"
);
signed!(
    /// Altitude in feet (elevation, pressure / density altitude). Signed.
    Feet,
    "feet"
);
signed!(
    /// Temperature in degrees Celsius. Signed.
    Celsius,
    "degrees Celsius"
);
signed!(
    /// A signed angle that is NOT a direction: wind correction angle,
    /// magnetic variation (WEST positive, EAST negative; `mh = th + var`).
    SignedDegrees,
    "degrees"
);

signed!(
    /// A direction *as entered* (true course, wind direction): finite, not
    /// yet normalised. The wind triangle uses it as given, exactly like
    /// Python (normalising first shifts `sin`/`cos` by ~1e-16, enough to flip
    /// the sign of a printed `-0` at a feasibility boundary, found by the
    /// differential test). Derived headings are [`Degrees`].
    Bearing,
    "degrees"
);

impl Bearing {
    pub fn normalised(self) -> Degrees {
        Degrees(norm360(self.0))
    }
}

/// Fuel density in lb per US gallon (AvGas 100LL ~6.0). Strictly positive.
#[derive(Debug, Clone, Copy, PartialEq, PartialOrd)]
pub struct FuelDensity(f64);

impl FuelDensity {
    /// AvGas 100LL standard density, the Python default.
    pub const AVGAS: Self = Self(6.0);

    pub fn new(lb_per_usg: f64) -> Result<Self, UnitError> {
        positive(lb_per_usg, "fuel density").map(Self)
    }

    pub fn get(self) -> f64 {
        self.0
    }
}

/// A direction in degrees, always normalised to `[0, 360)`.
#[derive(Debug, Clone, Copy, PartialEq, PartialOrd)]
pub struct Degrees(f64);

impl Degrees {
    /// Any finite angle, folded into `[0, 360)`.
    pub fn new(v: f64) -> Result<Self, UnitError> {
        finite(v, "degrees").map(|v| Self(norm360(v)))
    }

    pub fn get(self) -> f64 {
        self.0
    }
}

/// Python `_norm360`: `deg % 360.0`, with the `360.0` that float modulo
/// returns for a tiny negative input (e.g. `-7e-15`) folded back to 0.
///
/// `rem_euclid` has the same rounding behaviour as Python's float `%` for a
/// positive divisor (fmod, then add the divisor to a negative remainder).
pub fn norm360(deg: f64) -> f64 {
    let r = deg.rem_euclid(360.0);
    if r >= 360.0 { 0.0 } else { r }
}

impl Kilograms {
    /// kg -> lb (x 2.20462). Fails only if the product overflows.
    pub fn to_pounds(self) -> Result<Pounds, UnitError> {
        Pounds::new(self.0 * KG_TO_LB)
    }
}

impl Pounds {
    /// lb -> kg. Dividing by a constant > 1 cannot overflow, so infallible.
    pub fn to_kilograms(self) -> Kilograms {
        Kilograms(self.0 / KG_TO_LB)
    }
}

impl UsGallons {
    /// USG -> lb at the given density. Fails only if the product overflows.
    pub fn to_pounds(self, density: FuelDensity) -> Result<Pounds, UnitError> {
        Pounds::new(self.0 * density.0)
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;

    #[test]
    fn rejects_nan_inf_negative() {
        assert!(Pounds::new(f64::NAN).is_err());
        assert!(Pounds::new(f64::INFINITY).is_err());
        assert!(Pounds::new(-1e-9).is_err());
        assert!(Pounds::new(0.0).is_ok());
        assert!(Pounds::new(-0.0).is_ok());
        assert!(Knots::new_positive(0.0).is_err());
        assert!(FuelDensity::new(0.0).is_err());
        assert!(Inches::new(-12.0).is_ok());
        assert!(Inches::new(f64::NEG_INFINITY).is_err());
    }

    #[test]
    fn conversions() {
        assert_eq!(
            Kilograms::new(100.0).unwrap().to_pounds().unwrap().get(),
            220.462
        );
        let lb = UsGallons::new(4.5)
            .unwrap()
            .to_pounds(FuelDensity::AVGAS)
            .unwrap();
        assert_eq!(lb.get(), 27.0);
        assert!(Kilograms::new(f64::MAX).unwrap().to_pounds().is_err());
    }

    #[test]
    fn norm360_folds_tiny_negative() {
        assert_eq!(norm360(-7e-15), 0.0);
        assert_eq!(norm360(360.0), 0.0);
        assert_eq!(norm360(-90.0), 270.0);
        assert_eq!(norm360(725.0), 5.0);
        assert!((0.0..360.0).contains(&Degrees::new(-1e-300).unwrap().get()));
    }
}
