//! Minima profile thresholds: the raw profile dict, its validation
//! (`sanitize_thresholds` in Python, with the rules of
//! `backend/app/models/minima_schema.py`) and the typed result the rules read.
//!
//! A profile is free-form YAML/JSON in Python (`MinimaProfile.thresholds:
//! dict`). [`RawThresholds`] mirrors that dict; [`MinimaThresholds::from_raw`]
//! applies the strict rules for every key the engine knows:
//!
//! * numeric keys: an `int` or `float` (not `bool`), `0 <= v <= 1e9`;
//! * list keys (`phenomena_*`): a `list` of `str`;
//! * `bands`: a dict whose every value follows the numeric rule;
//!
//! An offending value is dropped and its key reported (a band by its own
//! name) in the INCOMPLETE "Minima profile" row. Unknown keys pass untouched.
//! The guard is total, so the typed result cannot hold a wrong type: a
//! [`Limit`] is always finite and within range, and a NaN limit (which
//! compares false against everything and would silently pass a check)
//! cannot exist.
//!
//! A limit remembers whether the profile gave an `int` or a `float`, because
//! Python prints some thresholds with `str()` (`1500` vs `1500.0`) and
//! compares an int and a float exactly.

use std::cmp::Ordering;
use std::collections::BTreeSet;
use std::fmt;

use super::pyfmt::{cmp_f64_i64, fmt_g, py_repr, py_upper};

/// Upper bound of every numeric limit (`MAX_THRESHOLD`).
pub const MAX_THRESHOLD: f64 = 1e9;
const MAX_THRESHOLD_INT: i64 = 1_000_000_000;

/// A raw profile number: a Python `int` that fits `i64`, or a `float`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Num {
    Int(i64),
    Float(f64),
}

/// A raw profile value, classified the way the validator sees it.
#[derive(Debug, Clone, PartialEq)]
pub enum RawValue {
    /// `int` (not `bool`) or `float`.
    Num(Num),
    /// An `int` outside `i64`: never a valid limit (it exceeds 1e9).
    HugeInt,
    /// `None`.
    Null,
    /// `bool`: never a number for the validator.
    Bool(bool),
    Text(String),
    /// A Python `list` whose elements are all `str`.
    StrList(Vec<String>),
    /// A dict (only `bands` is read); keys are `str()`-ed.
    Map(Vec<(String, RawValue)>),
    /// Anything else (a tuple, a set, a list with a non-string, ...).
    Other,
}

/// The raw `thresholds` argument.
#[derive(Debug, Clone, PartialEq)]
pub enum RawThresholds {
    /// A dict, in insertion order (non-string top-level keys are dropped:
    /// Python neither reads nor rejects them).
    Mapping(Vec<(String, RawValue)>),
    /// Not a dict at all (e.g. `None`): every check runs without limits and
    /// the key `thresholds` is reported.
    NotAMapping,
}

impl Default for RawThresholds {
    fn default() -> Self {
        RawThresholds::Mapping(Vec::new())
    }
}

/// A validated limit: an int or float in `[0, 1e9]` (`-0.0` passes, as in
/// Python).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Limit(Num);

impl Limit {
    /// Python `is_valid_number` for a number.
    pub fn new(n: Num) -> Option<Limit> {
        let ok = match n {
            Num::Int(i) => (0..=MAX_THRESHOLD_INT).contains(&i),
            Num::Float(f) => (0.0..=MAX_THRESHOLD).contains(&f),
        };
        ok.then_some(Limit(n))
    }

    pub fn num(self) -> Num {
        self.0
    }

    fn as_f64(self) -> f64 {
        match self.0 {
            // Exact: |i| <= 1e9.
            Num::Int(i) => i as f64,
            Num::Float(f) => f,
        }
    }

    /// Python `format(limit, "g")`.
    pub fn fmt_g(self) -> String {
        fmt_g(self.as_f64())
    }

    /// Python's exact comparison of two limits.
    pub fn cmp_limit(self, other: Limit) -> Ordering {
        match (self.0, other.0) {
            (Num::Int(a), Num::Int(b)) => a.cmp(&b),
            (Num::Float(a), Num::Int(b)) => cmp_f64_i64(a, b).unwrap_or(Ordering::Equal),
            (Num::Int(a), Num::Float(b)) => cmp_f64_i64(b, a).unwrap_or(Ordering::Equal).reverse(),
            (Num::Float(a), Num::Float(b)) => a.partial_cmp(&b).unwrap_or(Ordering::Equal),
        }
    }
}

/// Python `str(limit)` (`1500`, `1500.0`, `1e-05`).
impl fmt::Display for Limit {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.0 {
            Num::Int(i) => write!(f, "{i}"),
            Num::Float(x) => f.write_str(&py_repr(x)),
        }
    }
}

/// Python's exact `value <op> limit` for a float value. `None` only if
/// `value` is NaN, which no caller can pass (readings are finite; a gust
/// spread of two finite readings is at worst infinite).
pub fn cmp_value(value: f64, limit: Limit) -> Option<Ordering> {
    match limit.0 {
        Num::Int(i) => cmp_f64_i64(value, i),
        Num::Float(f) => value.partial_cmp(&f),
    }
}

/// Python's exact `value <op> limit` for an int value (a ceiling in ft).
pub fn cmp_int_value(value: i64, limit: Limit) -> Ordering {
    match limit.0 {
        Num::Int(i) => value.cmp(&i),
        Num::Float(f) => cmp_f64_i64(f, value)
            .map(Ordering::reverse)
            .unwrap_or(Ordering::Equal),
    }
}

/// Optional CAUTION bands (`thresholds["bands"]`).
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Bands {
    pub visibility_caution_km: Option<Limit>,
    pub ceiling_caution_ft_agl: Option<Limit>,
    pub wind_caution_kt: Option<Limit>,
    pub crosswind_caution_kt: Option<Limit>,
    pub gust_spread_caution_kt: Option<Limit>,
}

/// The typed thresholds the rules read (after the guard). `None` = no limit
/// in the profile, which the rules report as "not evaluated" (INCOMPLETE).
#[derive(Debug, Clone, PartialEq)]
pub struct MinimaThresholds {
    pub visibility_min_km: Option<Limit>,
    pub ceiling_min_ft_agl: Option<Limit>,
    pub wind_max_kt: Option<Limit>,
    pub crosswind_max_kt: Option<Limit>,
    /// `0` is a real limit ("no gusts").
    pub gust_spread_max_kt: Option<Limit>,
    /// Default 90 (`DEFAULT_METAR_MAX_AGE_MIN`) when absent or invalid.
    pub metar_max_age_min: Limit,
    /// Upper-cased (`str(c).upper()`).
    pub phenomena_nogo: BTreeSet<String>,
    pub phenomena_caution: BTreeSet<String>,
    pub bands: Bands,
}

pub const DEFAULT_METAR_MAX_AGE_MIN: i64 = 90;

impl Default for MinimaThresholds {
    fn default() -> Self {
        MinimaThresholds {
            visibility_min_km: None,
            ceiling_min_ft_agl: None,
            wind_max_kt: None,
            crosswind_max_kt: None,
            gust_spread_max_kt: None,
            metar_max_age_min: Limit(Num::Int(DEFAULT_METAR_MAX_AGE_MIN)),
            phenomena_nogo: BTreeSet::new(),
            phenomena_caution: BTreeSet::new(),
            bands: Bands::default(),
        }
    }
}

/// Thresholds after the guard, with the keys it rejected (in dict order;
/// Python sorts them when it prints the row).
#[derive(Debug, Clone, PartialEq)]
pub struct Sanitized {
    pub thresholds: MinimaThresholds,
    pub rejected: Vec<String>,
}

/// Numeric keys checked by the validator (`reserve_time_h` is checked but
/// read by the fuel section, not here).
const NUMERIC_KEYS: [&str; 7] = [
    "visibility_min_km",
    "ceiling_min_ft_agl",
    "wind_max_kt",
    "crosswind_max_kt",
    "gust_spread_max_kt",
    "metar_max_age_min",
    "reserve_time_h",
];
const LIST_KEYS: [&str; 2] = ["phenomena_nogo", "phenomena_caution"];
const BANDS_KEY: &str = "bands";

fn valid_number(v: &RawValue) -> Option<Limit> {
    match v {
        RawValue::Num(n) => Limit::new(*n),
        _ => None,
    }
}

fn upper_set(items: &[String]) -> BTreeSet<String> {
    items.iter().map(|s| py_upper(s)).collect()
}

impl MinimaThresholds {
    /// Python `sanitize_thresholds` followed by typing the keys the engine
    /// reads. Total: every invalid value is dropped and reported.
    pub fn from_raw(raw: &RawThresholds) -> Sanitized {
        let RawThresholds::Mapping(entries) = raw else {
            return Sanitized {
                thresholds: MinimaThresholds::default(),
                rejected: vec!["thresholds".to_string()],
            };
        };
        let mut t = MinimaThresholds::default();
        let mut rejected = Vec::new();
        for (key, value) in entries {
            let key = key.as_str();
            if NUMERIC_KEYS.contains(&key) {
                let Some(limit) = valid_number(value) else {
                    rejected.push(key.to_string());
                    continue;
                };
                match key {
                    "visibility_min_km" => t.visibility_min_km = Some(limit),
                    "ceiling_min_ft_agl" => t.ceiling_min_ft_agl = Some(limit),
                    "wind_max_kt" => t.wind_max_kt = Some(limit),
                    "crosswind_max_kt" => t.crosswind_max_kt = Some(limit),
                    "gust_spread_max_kt" => t.gust_spread_max_kt = Some(limit),
                    "metar_max_age_min" => t.metar_max_age_min = limit,
                    _ => {} // reserve_time_h: validated only
                }
            } else if LIST_KEYS.contains(&key) {
                let RawValue::StrList(items) = value else {
                    rejected.push(key.to_string());
                    continue;
                };
                if key == "phenomena_nogo" {
                    t.phenomena_nogo = upper_set(items);
                } else {
                    t.phenomena_caution = upper_set(items);
                }
            } else if key == BANDS_KEY {
                let RawValue::Map(bands) = value else {
                    rejected.push(key.to_string());
                    continue;
                };
                for (bkey, bval) in bands {
                    let Some(limit) = valid_number(bval) else {
                        rejected.push(bkey.clone());
                        continue;
                    };
                    match bkey.as_str() {
                        "visibility_caution_km" => t.bands.visibility_caution_km = Some(limit),
                        "ceiling_caution_ft_agl" => t.bands.ceiling_caution_ft_agl = Some(limit),
                        "wind_caution_kt" => t.bands.wind_caution_kt = Some(limit),
                        "crosswind_caution_kt" => t.bands.crosswind_caution_kt = Some(limit),
                        "gust_spread_caution_kt" => t.bands.gust_spread_caution_kt = Some(limit),
                        _ => {}
                    }
                }
            }
        }
        Sanitized {
            thresholds: t,
            rejected,
        }
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;

    fn raw(entries: Vec<(&str, RawValue)>) -> RawThresholds {
        RawThresholds::Mapping(
            entries
                .into_iter()
                .map(|(k, v)| (k.to_string(), v))
                .collect(),
        )
    }

    #[test]
    fn invalid_limits_are_rejected_by_name() {
        let r = raw(vec![
            ("visibility_min_km", RawValue::Num(Num::Float(f64::NAN))),
            ("wind_max_kt", RawValue::Num(Num::Int(-1))),
            ("ceiling_min_ft_agl", RawValue::Bool(true)),
            ("metar_max_age_min", RawValue::Null),
            ("crosswind_max_kt", RawValue::Num(Num::Float(1e9 + 1.0))),
            ("phenomena_nogo", RawValue::Text("TS".into())),
            ("foo", RawValue::Num(Num::Float(f64::INFINITY))),
            (
                "bands",
                RawValue::Map(vec![(
                    "wind_caution_kt".into(),
                    RawValue::Num(Num::Float(-0.5)),
                )]),
            ),
        ]);
        let s = MinimaThresholds::from_raw(&r);
        assert_eq!(
            s.rejected,
            vec![
                "visibility_min_km",
                "wind_max_kt",
                "ceiling_min_ft_agl",
                "metar_max_age_min",
                "crosswind_max_kt",
                "phenomena_nogo",
                "wind_caution_kt"
            ]
        );
        assert_eq!(s.thresholds.visibility_min_km, None);
        assert_eq!(s.thresholds.metar_max_age_min.to_string(), "90");
    }

    #[test]
    fn int_and_float_print_like_python() {
        let i = Limit::new(Num::Int(1500)).unwrap();
        let f = Limit::new(Num::Float(1500.0)).unwrap();
        assert_eq!(i.to_string(), "1500");
        assert_eq!(f.to_string(), "1500.0");
        assert_eq!(i.cmp_limit(f), Ordering::Equal);
        assert!(Limit::new(Num::Float(-0.0)).is_some());
        assert!(Limit::new(Num::Int(1_000_000_000)).is_some());
        assert!(Limit::new(Num::Int(1_000_000_001)).is_none());
    }

    #[test]
    fn not_a_mapping_and_bad_bands() {
        let s = MinimaThresholds::from_raw(&RawThresholds::NotAMapping);
        assert_eq!(s.rejected, vec!["thresholds"]);
        let s = MinimaThresholds::from_raw(&raw(vec![("bands", RawValue::Null)]));
        assert_eq!(s.rejected, vec!["bands"]);
    }
}
