//! Decoded weather inputs of the minima engine. Python reference:
//! `backend/app/models/weather.py` (`MetarDecoded`, `TafDecoded`,
//! `CloudLayer`).
//!
//! Missing data is a variant, not a sentinel: every observed quantity is an
//! [`Observed`] (`Known` or `Missing`), and a known number is a [`Reading`],
//! which cannot be NaN or infinite. The rules in `minima` must therefore
//! `match` on each field, and each `Missing` arm produces an INCOMPLETE row
//! (or no row, exactly where Python produces none). A NaN can never slip
//! through a comparison and read OK, which it does in Python (see
//! `engine-rs/README.md`, "Deliberate divergences").

use std::cmp::Ordering;

use crate::units::UnitError;

use super::pyfmt::{micros_to_seconds, py_strip};

/// An observed field: reported, or explicitly not reported.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Observed<T> {
    Known(T),
    Missing,
}

impl<T> Observed<T> {
    /// `Some(v)` -> `Known(v)`, `None` -> `Missing` (the Python `None`).
    pub fn from_option(v: Option<T>) -> Self {
        match v {
            Some(v) => Observed::Known(v),
            None => Observed::Missing,
        }
    }

    pub fn is_missing(&self) -> bool {
        matches!(self, Observed::Missing)
    }
}

/// A finite reported number (any sign: Python compares a negative value as
/// given, so the port does too). Only [`Reading::new`] builds one.
#[derive(Debug, Clone, Copy, PartialEq, PartialOrd)]
pub struct Reading(f64);

impl Reading {
    pub fn new(v: f64, quantity: &'static str) -> Result<Self, UnitError> {
        if v.is_finite() {
            Ok(Reading(v))
        } else {
            Err(UnitError::NonFinite { quantity })
        }
    }

    pub fn get(self) -> f64 {
        self.0
    }
}

/// A raw provider number as an observation, with the rules of Python's
/// `MetarDecoded` validators (since `d17f4f1`): NaN or ±inf is not a
/// reading, and a negative magnitude (visibility, wind speed, gust; pass
/// `magnitude = true`) is not one either. Both become `Missing`, so the rules
/// report INCOMPLETE ("n/a"), never OK. `-0.0` is kept, as in Python.
pub fn reading_or_missing(v: Option<f64>, magnitude: bool) -> Observed<Reading> {
    match v {
        Some(v) if v.is_finite() && !(magnitude && v < 0.0) => Observed::Known(Reading(v)),
        _ => Observed::Missing,
    }
}

/// Cloud cover code. Only the covers that form a VFR ceiling are named;
/// anything else (FEW, SCT, SKC, lower case, garbage) is `Other` and never
/// forms a ceiling, as in Python (`cover in CEILING_COVERS` is exact).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Cover {
    Bkn,
    Ovc,
    /// aviationweather.gov's encoding of an obscured sky (vertical visibility).
    Ovx,
    /// Raw METAR vertical visibility group (VV002).
    Vv,
    Other(String),
}

impl Cover {
    pub fn parse(s: &str) -> Cover {
        match s {
            "BKN" => Cover::Bkn,
            "OVC" => Cover::Ovc,
            "OVX" => Cover::Ovx,
            "VV" => Cover::Vv,
            other => Cover::Other(other.to_string()),
        }
    }

    /// `cover in CEILING_COVERS`.
    pub fn forms_ceiling(&self) -> bool {
        !matches!(self, Cover::Other(_))
    }

    /// `cover in ("VV", "OVX")`: the ceiling is a vertical visibility.
    pub fn is_vertical_visibility(&self) -> bool {
        matches!(self, Cover::Vv | Cover::Ovx)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CloudLayer {
    pub cover: Cover,
    /// Feet AGL. Python stores an unbounded `int`; the binding refuses one
    /// outside `i64`.
    pub base_ft_agl: Observed<i64>,
}

/// Did the report state the sky condition (`clouds_reported`)?
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SkyCondition {
    /// `True`: cloud groups, CAVOK, NSC, SKC, CLR or NCD were present, so an
    /// empty layer list means "no cloud".
    Reported,
    /// `False`: nothing about the sky in the report; no layers = unknown.
    NotReported,
    /// `None` (legacy / hand-built): trust the layer list.
    Unspecified,
}

/// A point in time as Python's `datetime` holds it: the wall-clock reading
/// (microseconds since 0001-01-01T00:00, proleptic Gregorian) and, when the
/// datetime is aware, its UTC offset in microseconds.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Timestamp {
    wall_us: i64,
    utc_offset_us: Option<i64>,
}

impl Timestamp {
    pub fn naive(wall_us: i64) -> Self {
        Timestamp {
            wall_us,
            utc_offset_us: None,
        }
    }

    pub fn aware(wall_us: i64, utc_offset_us: i64) -> Self {
        Timestamp {
            wall_us,
            utc_offset_us: Some(utc_offset_us),
        }
    }

    /// From calendar fields; `None` if a field is out of `datetime`'s range.
    #[allow(clippy::too_many_arguments)]
    pub fn from_fields(
        year: i64,
        month: i64,
        day: i64,
        hour: i64,
        minute: i64,
        second: i64,
        microsecond: i64,
        utc_offset_us: Option<i64>,
    ) -> Option<Self> {
        if !(1..=9999).contains(&year)
            || !(1..=12).contains(&month)
            || !(1..=31).contains(&day)
            || !(0..24).contains(&hour)
            || !(0..60).contains(&minute)
            || !(0..60).contains(&second)
            || !(0..1_000_000).contains(&microsecond)
        {
            return None;
        }
        // Days since 0001-01-01 (Howard Hinnant's days_from_civil, shifted).
        let y = if month <= 2 { year - 1 } else { year };
        let era = y.div_euclid(400);
        let yoe = y - era * 400;
        let mp = (month + 9) % 12;
        let doy = (153 * mp + 2) / 5 + day - 1;
        let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
        let days_since_unix = era * 146_097 + doe - 719_468;
        let days = days_since_unix + 719_162; // 0001-01-01 is day 0
        let secs = days * 86_400 + hour * 3_600 + minute * 60 + second;
        Some(Timestamp {
            wall_us: secs.checked_mul(1_000_000)?.checked_add(microsecond)?,
            utc_offset_us,
        })
    }

    /// `self + timedelta(minutes=minutes)`: the wall clock moves, the offset stays.
    pub fn plus_minutes(self, minutes: i64) -> Timestamp {
        Timestamp {
            wall_us: self
                .wall_us
                .saturating_add(minutes.saturating_mul(60_000_000)),
            utc_offset_us: self.utc_offset_us,
        }
    }

    /// Python `f"{dt:%d%H%M}Z"` after `astimezone(UTC)` when aware (a naive
    /// timestamp is taken as UTC).
    pub fn fmt_ddhhmm_z(self) -> String {
        let utc_us = self.wall_us.saturating_sub(self.utc_offset_us.unwrap_or(0));
        let secs = utc_us.div_euclid(1_000_000);
        let days = secs.div_euclid(86_400);
        let sod = secs.rem_euclid(86_400);
        // Inverse of `from_fields` (Howard Hinnant's civil_from_days).
        let doe = (days - 719_162 + 719_468).rem_euclid(146_097);
        let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
        let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
        let mp = (5 * doy + 2) / 153;
        let day = doy - (153 * mp + 2) / 5 + 1;
        format!("{day:02}{:02}{:02}Z", sod / 3_600, sod % 3_600 / 60)
    }

    /// `(self - earlier).total_seconds() / 60` with the minima engine's
    /// naive/aware rule: a naive side takes the other side's tzinfo
    /// (`replace(tzinfo=...)`), and two datetimes sharing a tzinfo subtract
    /// as wall clocks. Two aware datetimes subtract in UTC. (Python also
    /// subtracts wall clocks when both carry the *same* tzinfo object; with
    /// fixed offsets that is the same thing.)
    pub fn minutes_since(self, earlier: Timestamp) -> f64 {
        let (now, then) = (i128::from(self.wall_us), i128::from(earlier.wall_us));
        let us = match (self.utc_offset_us, earlier.utc_offset_us) {
            (Some(a), Some(b)) => (now - i128::from(a)) - (then - i128::from(b)),
            _ => now - then,
        };
        // Any two `datetime`s are < 2^59 us apart; the fallback only serves
        // timestamps built outside that range through the Rust API.
        match i64::try_from(us) {
            Ok(us) => micros_to_seconds(us) / 60.0,
            Err(_) => us as f64 / 1e6 / 60.0,
        }
    }
}

/// Python `MetarDecoded`, restricted to the fields the minima engine reads.
#[derive(Debug, Clone, PartialEq)]
pub struct MetarDecoded {
    pub icao: String,
    pub raw: String,
    pub observed: Observed<Timestamp>,
    pub wind_dir_deg: Observed<Reading>,
    pub wind_speed_kt: Observed<Reading>,
    pub wind_gust_kt: Observed<Reading>,
    /// VRB: direction variable.
    pub wind_variable: bool,
    pub visibility_km: Observed<Reading>,
    pub clouds: Vec<CloudLayer>,
    pub sky: SkyCondition,
    /// Present-weather groups as reported, e.g. `["-RA", "BR"]`.
    pub phenomena: Vec<String>,
    pub qnh_hpa: Observed<Reading>,
}

/// The operative VFR ceiling of a report.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Ceiling {
    /// Lowest BKN/OVC/OVX/VV base, if any layer has one.
    pub lowest_ft_agl: Option<i64>,
    /// A ceiling-forming layer was reported without a base.
    pub base_unknown: bool,
}

impl MetarDecoded {
    /// `ceiling_ft_agl()` and `ceiling_base_unknown()` together.
    pub fn ceiling(&self) -> Ceiling {
        let mut lowest: Option<i64> = None;
        let mut base_unknown = false;
        for layer in self.clouds.iter().filter(|c| c.cover.forms_ceiling()) {
            match layer.base_ft_agl {
                Observed::Known(b) => {
                    lowest = Some(lowest.map_or(b, |l| l.min(b)));
                }
                Observed::Missing => base_unknown = true,
            }
        }
        Ceiling {
            lowest_ft_agl: lowest,
            base_unknown,
        }
    }

    /// Is the ceiling a vertical visibility (a VV/OVX layer at that base)?
    pub fn ceiling_is_vertical_visibility(&self, ceiling: i64) -> bool {
        self.clouds.iter().any(|c| {
            c.cover.is_vertical_visibility()
                && matches!(c.base_ft_agl, Observed::Known(b) if b.cmp(&ceiling) == Ordering::Equal)
        })
    }

    /// No usable observation at all (blank or garbled report).
    pub fn is_empty(&self) -> bool {
        py_strip(&self.raw).is_empty()
            && self.visibility_km.is_missing()
            && self.wind_speed_kt.is_missing()
            && self.clouds.is_empty()
            && self.phenomena.is_empty()
            && self.qnh_hpa.is_missing()
    }
}

/// Python `TafGroup.kind`. An unknown kind makes the TAF "not decoded".
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TafKind {
    /// The opening forecast.
    Base,
    /// FMddhhmm: every element replaced from its time on.
    Fm,
    /// The elements it states change during its period and then persist.
    Becmg,
    /// Temporary deviation (also PROB30/PROB40 TEMPO).
    Tempo,
    /// PROB30 / PROB40 alone.
    Prob,
    Other(String),
}

impl TafKind {
    pub fn parse(s: &str) -> TafKind {
        match s {
            "BASE" => TafKind::Base,
            "FM" => TafKind::Fm,
            "BECMG" => TafKind::Becmg,
            "TEMPO" => TafKind::Tempo,
            "PROB" => TafKind::Prob,
            other => TafKind::Other(other.to_string()),
        }
    }

    pub fn as_str(&self) -> &str {
        match self {
            TafKind::Base => "BASE",
            TafKind::Fm => "FM",
            TafKind::Becmg => "BECMG",
            TafKind::Tempo => "TEMPO",
            TafKind::Prob => "PROB",
            TafKind::Other(s) => s,
        }
    }

    /// BASE or FM: opens a segment of the prevailing forecast.
    pub fn is_segment(&self) -> bool {
        matches!(self, TafKind::Base | TafKind::Fm)
    }

    /// TEMPO or PROB: temporary / probable, limited to its period.
    pub fn is_temporary(&self) -> bool {
        matches!(self, TafKind::Tempo | TafKind::Prob)
    }
}

/// Python `TafGroup`: one forecast group with its validity.
///
/// The weather elements live in a [`MetarDecoded`] (same fields and rules;
/// `icao`, `raw`, `observed` and `qnh_hpa` unused). A change group leaves an
/// element it does not state unchanged.
#[derive(Debug, Clone, PartialEq)]
pub struct TafGroup {
    pub kind: TafKind,
    /// e.g. "TEMPO 2814/2818"; empty -> the kind is shown.
    pub label: String,
    pub valid_from: Option<Timestamp>,
    pub valid_to: Option<Timestamp>,
    pub wx: MetarDecoded,
    /// The group stated the weather (a weather group, NSW or CAVOK).
    pub phenomena_reported: bool,
}

impl TafGroup {
    /// `label or kind`.
    pub fn display_label(&self) -> String {
        if self.label.is_empty() {
            self.kind.as_str().to_string()
        } else {
            self.label.clone()
        }
    }
}

/// Python `TafDecoded`, restricted to what the minima engine reads.
#[derive(Debug, Clone, PartialEq)]
pub struct TafDecoded {
    pub icao: String,
    pub valid_from: Option<Timestamp>,
    pub valid_to: Option<Timestamp>,
    /// Empty = not decoded (INCOMPLETE).
    pub groups: Vec<TafGroup>,
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::panic)]
mod tests {
    use super::*;

    #[test]
    fn calendar_matches_python_ordinals() {
        // datetime(1, 1, 1) is day 0; datetime(2026, 11, 28).toordinal() - 1 == 739947.
        let t0 = Timestamp::from_fields(1, 1, 1, 0, 0, 0, 0, None);
        assert_eq!(t0, Some(Timestamp::naive(0)));
        let t = Timestamp::from_fields(2026, 11, 28, 0, 0, 0, 0, None);
        assert_eq!(t, Some(Timestamp::naive(739_947 * 86_400 * 1_000_000)));
        assert_eq!(Timestamp::from_fields(0, 1, 1, 0, 0, 0, 0, None), None);
    }

    #[test]
    fn non_finite_and_negative_readings_are_missing() {
        assert!(reading_or_missing(Some(f64::NAN), false).is_missing());
        assert!(reading_or_missing(Some(f64::INFINITY), false).is_missing());
        assert!(reading_or_missing(Some(-1.0), true).is_missing());
        assert!(reading_or_missing(None, false).is_missing());
        assert_eq!(
            reading_or_missing(Some(-1.0), false),
            Observed::Known(Reading(-1.0))
        );
        assert_eq!(
            reading_or_missing(Some(-0.0), true),
            Observed::Known(Reading(-0.0))
        );
    }

    #[test]
    fn minutes_since_rules() {
        let at = |h: i64, off: Option<i64>| {
            Timestamp::from_fields(2026, 6, 1, h, 0, 0, 0, off.map(|o| o * 3_600_000_000))
        };
        let (Some(now_utc), Some(obs_plus2), Some(obs_naive)) =
            (at(12, Some(0)), at(13, Some(2)), at(11, None))
        else {
            panic!("valid dates");
        };
        // 13:00+02:00 is 11:00Z: one hour before 12:00Z.
        assert_eq!(now_utc.minutes_since(obs_plus2), 60.0);
        // Naive side takes the other tzinfo: wall clocks.
        assert_eq!(now_utc.minutes_since(obs_naive), 60.0);
    }
}
