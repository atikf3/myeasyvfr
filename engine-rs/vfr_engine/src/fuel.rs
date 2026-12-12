//! Club fuel table (spec 6.2). Python reference: `backend/app/engine/fuel.py`.
//!
//! ```text
//! trip = trip_h * burn ; alternate = altn_h * burn ; reserve = reserve_h * burn
//! minimum = trip + alternate + reserve ; extra = max(0, extra) ; block = minimum + extra
//! ```
//! NOGO if `block > usable + 1e-6`; CAUTION if the reserve is below the
//! profile default (by more than 1e-9 h); invalid inputs are NOGO with every
//! row zeroed.

use crate::flag::Flag;
use crate::units::{Hours, UsGallons};

/// Python `NOT_COMPUTED`.
pub const NOT_COMPUTED: &str = "—";

/// Python `MAX_DISPLAY_HOURS`: beyond this (~114 years) a time is nonsense.
pub const MAX_DISPLAY_HOURS: f64 = 1e6;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FuelRowKind {
    Trip,
    Alternate,
    Reserve,
    Minimum,
    Extra,
    Block,
}

impl FuelRowKind {
    pub const ALL: [FuelRowKind; 6] = [
        FuelRowKind::Trip,
        FuelRowKind::Alternate,
        FuelRowKind::Reserve,
        FuelRowKind::Minimum,
        FuelRowKind::Extra,
        FuelRowKind::Block,
    ];

    pub fn label(self) -> &'static str {
        match self {
            FuelRowKind::Trip => "Trip",
            FuelRowKind::Alternate => "Alternate",
            FuelRowKind::Reserve => "Reserve",
            FuelRowKind::Minimum => "Minimum",
            FuelRowKind::Extra => "Extra",
            FuelRowKind::Block => "Block",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FuelRow {
    pub kind: FuelRowKind,
    /// `None` only in the zeroed table of an invalid input.
    pub time: Option<Hours>,
    pub usg: UsGallons,
}

impl FuelRow {
    /// Python `FuelRow.time_hhmm`.
    pub fn time_hhmm(&self) -> Option<String> {
        self.time.map(|t| hours_to_hhmm(Some(t)))
    }
}

/// The six inputs, named as in Python (also the `invalid_inputs` entries).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FuelInput {
    BurnGph,
    UsableFuelUsg,
    TripTimeH,
    AlternateTimeH,
    ReserveTimeH,
    ExtraUsg,
}

impl FuelInput {
    pub fn name(self) -> &'static str {
        match self {
            FuelInput::BurnGph => "burn_gph",
            FuelInput::UsableFuelUsg => "usable_fuel_usg",
            FuelInput::TripTimeH => "trip_time_h",
            FuelInput::AlternateTimeH => "alternate_time_h",
            FuelInput::ReserveTimeH => "reserve_time_h",
            FuelInput::ExtraUsg => "extra_usg",
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct FuelResult {
    pub rows: [FuelRow; 6],
    pub block_usg: UsGallons,
    pub block_time: Hours,
    pub usable_fuel_usg: UsGallons,
    pub sufficient: bool,
    pub flag: Flag,
    pub reserve_below_default: bool,
    /// `None` when absent or invalid.
    pub default_reserve_time: Option<Hours>,
    /// The default reserve was NaN, infinite or negative (at least CAUTION).
    pub default_reserve_invalid: bool,
    pub invalid_inputs: Vec<FuelProblem>,
}

/// A computed quantity that can overflow even when every input is valid.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Computed {
    Trip,
    Alternate,
    Reserve,
    Minimum,
    Block,
    MinimumTime,
    ExtraTime,
    BlockTime,
}

impl Computed {
    pub fn name(self) -> &'static str {
        match self {
            Computed::Trip => "trip",
            Computed::Alternate => "alternate",
            Computed::Reserve => "reserve",
            Computed::Minimum => "minimum",
            Computed::Block => "block",
            Computed::MinimumTime => "minimum_time",
            Computed::ExtraTime => "extra_time",
            Computed::BlockTime => "block_time",
        }
    }
}

/// Why the table could not be computed (Python `invalid_inputs` entries).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FuelProblem {
    /// Missing, non-finite or negative input: Python's input name.
    Input(FuelInput),
    /// A result overflowed: Python's `"<name> (not finite)"`.
    NotFinite(Computed),
}

impl std::fmt::Display for FuelProblem {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            FuelProblem::Input(i) => f.write_str(i.name()),
            FuelProblem::NotFinite(c) => write!(f, "{} (not finite)", c.name()),
        }
    }
}

impl FuelResult {
    pub fn row(&self, kind: FuelRowKind) -> Option<&FuelRow> {
        self.rows.iter().find(|r| r.kind == kind)
    }
}

/// Raw inputs, `None` meaning "missing" (Python `None`).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FuelInputs {
    pub burn_gph: Option<f64>,
    pub usable_fuel_usg: Option<f64>,
    pub trip_time_h: Option<f64>,
    pub alternate_time_h: Option<f64>,
    pub reserve_time_h: Option<f64>,
    pub extra_usg: Option<f64>,
}

impl FuelInputs {
    /// Python defaults: alternate 0 h, reserve 0.5 h (VFR day), extra 0.
    pub fn new(burn_gph: f64, usable_fuel_usg: f64, trip_time_h: f64) -> Self {
        FuelInputs {
            burn_gph: Some(burn_gph),
            usable_fuel_usg: Some(usable_fuel_usg),
            trip_time_h: Some(trip_time_h),
            alternate_time_h: Some(0.0),
            reserve_time_h: Some(0.5),
            extra_usg: Some(0.0),
        }
    }
}

/// Python `hours_to_hhmm`: decimal hours -> "H.MM" (minutes after the dot);
/// `None` -> "—". Rounds minutes half-to-even like Python's `round`.
///
/// Takes [`Hours`] (finite, non-negative); hours above [`MAX_DISPLAY_HOURS`]
/// render "—" like `None` (Python also renders "—" for negative or
/// non-finite input, which the binding handles before building an `Hours`).
pub fn hours_to_hhmm(hours: Option<Hours>) -> String {
    let Some(h) = hours.filter(|h| h.get() <= MAX_DISPLAY_HOURS) else {
        return NOT_COMPUTED.to_string();
    };
    // <= 6e7 minutes: exact in u64.
    let total_min = (h.get() * 60.0).round_ties_even() as u64;
    format!("{}.{:02}", total_min / 60, total_min % 60)
}

fn zeroed(
    usable: UsGallons,
    invalid: Vec<FuelProblem>,
    default_reserve_time: Option<Hours>,
    default_reserve_invalid: bool,
) -> FuelResult {
    let rows = FuelRowKind::ALL.map(|kind| FuelRow {
        kind,
        time: None,
        usg: UsGallons::ZERO,
    });
    FuelResult {
        rows,
        block_usg: UsGallons::ZERO,
        block_time: Hours::ZERO,
        usable_fuel_usg: usable,
        sufficient: false,
        flag: Flag::Nogo,
        reserve_below_default: false,
        default_reserve_time,
        default_reserve_invalid,
        invalid_inputs: invalid,
    }
}

/// Python `compute_fuel`. Total: every input gives a result.
///
/// Invalid inputs, and valid inputs whose results overflow (huge times, or a
/// subnormal burn making `extra / burn` infinite), give the zeroed NOGO
/// table with the reasons in `invalid_inputs`, as in Python.
///
/// `default_reserve_time_h` is the profile's reserve, raw: a NaN, infinite or
/// negative value is an invalid configuration. It is dropped from the
/// comparison but reported (`default_reserve_invalid`) and makes a sufficient
/// plan CAUTION; it is never silently ignored.
pub fn compute_fuel(inputs: FuelInputs, default_reserve_time_h: Option<f64>) -> FuelResult {
    let default_reserve_invalid = default_reserve_time_h.is_some_and(|d| !d.is_finite() || d < 0.0);
    let default_reserve_time = default_reserve_time_h.and_then(|d| Hours::new(d).ok());
    use FuelInput as I;
    let named = [
        (I::BurnGph, inputs.burn_gph),
        (I::UsableFuelUsg, inputs.usable_fuel_usg),
        (I::TripTimeH, inputs.trip_time_h),
        (I::AlternateTimeH, inputs.alternate_time_h),
        (I::ReserveTimeH, inputs.reserve_time_h),
        (I::ExtraUsg, inputs.extra_usg),
    ];
    let mut invalid = Vec::new();
    let mut vals = [0.0_f64; 6];
    for ((input, value), slot) in named.iter().zip(vals.iter_mut()) {
        match value {
            Some(v) if v.is_finite() && (*v >= 0.0 || *input == I::ExtraUsg) => *slot = *v,
            _ => invalid.push(FuelProblem::Input(*input)),
        }
    }
    let [burn, usable_raw, trip_h, altn_h, reserve_h, extra_raw] = vals;
    // Valid usable is finite and >= 0; an invalid one shows as 0.
    let usable = UsGallons::new(usable_raw).unwrap_or(UsGallons::ZERO);
    if !invalid.is_empty() {
        return zeroed(
            usable,
            invalid,
            default_reserve_time,
            default_reserve_invalid,
        );
    }

    let trip = trip_h * burn;
    let alternate = altn_h * burn;
    let reserve = reserve_h * burn;
    let minimum = trip + alternate + reserve;
    // Negative extra is clamped to 0 (documented Python behaviour). Python's
    // max(0.0, x) returns 0.0 unless x > 0.0.
    let extra = if extra_raw > 0.0 { extra_raw } else { 0.0 };
    let block = minimum + extra;

    let minimum_time = trip_h + altn_h + reserve_h;
    let extra_time = if burn != 0.0 { extra / burn } else { 0.0 };
    let block_time = minimum_time + extra_time;

    // Same names and order as Python's `computed` dict.
    let computed = [
        (Computed::Trip, trip),
        (Computed::Alternate, alternate),
        (Computed::Reserve, reserve),
        (Computed::Minimum, minimum),
        (Computed::Block, block),
        (Computed::MinimumTime, minimum_time),
        (Computed::ExtraTime, extra_time),
        (Computed::BlockTime, block_time),
    ];
    let overflow: Vec<FuelProblem> = computed
        .iter()
        .filter(|(_, v)| !v.is_finite())
        .map(|(c, _)| FuelProblem::NotFinite(*c))
        .collect();
    if !overflow.is_empty() {
        return zeroed(
            usable,
            overflow,
            default_reserve_time,
            default_reserve_invalid,
        );
    }

    // Everything is finite and >= 0 here; the fallbacks are unreachable but
    // keep the function total without a panic path.
    let h = |t: f64| Hours::new(t).unwrap_or(Hours::ZERO);
    let g = |u: f64| UsGallons::new(u).unwrap_or(UsGallons::ZERO);
    let row = |kind, t: f64, u: f64| FuelRow {
        kind,
        time: Some(h(t)),
        usg: g(u),
    };
    let rows = [
        row(FuelRowKind::Trip, trip_h, trip),
        row(FuelRowKind::Alternate, altn_h, alternate),
        row(FuelRowKind::Reserve, reserve_h, reserve),
        row(FuelRowKind::Minimum, minimum_time, minimum),
        row(FuelRowKind::Extra, extra_time, extra),
        row(FuelRowKind::Block, block_time, block),
    ];

    let sufficient = block <= usable_raw + 1e-6;
    let reserve_below = default_reserve_time.is_some_and(|d| reserve_h < d.get() - 1e-9);
    let flag = if !sufficient {
        Flag::Nogo
    } else if reserve_below || default_reserve_invalid {
        Flag::Caution
    } else {
        Flag::Ok
    };

    FuelResult {
        rows,
        block_usg: g(block),
        block_time: h(block_time),
        usable_fuel_usg: usable,
        sufficient,
        flag,
        reserve_below_default: reserve_below,
        default_reserve_time,
        default_reserve_invalid,
        invalid_inputs: Vec::new(),
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used)]
mod tests {
    use super::*;

    #[test]
    fn thirty_minutes_at_nine_gph_is_four_point_five() {
        let mut i = FuelInputs::new(9.0, 48.0, 1.0);
        i.reserve_time_h = Some(0.5);
        let r = compute_fuel(i, None);
        let reserve = r.row(FuelRowKind::Reserve).unwrap();
        assert_eq!(reserve.usg.get(), 4.5);
        assert_eq!(reserve.time_hhmm().as_deref(), Some("0.30"));
        assert_eq!(r.block_usg.get(), 13.5);
        assert_eq!(r.flag, Flag::Ok);
    }

    #[test]
    fn nogo_caution_invalid() {
        let r = compute_fuel(FuelInputs::new(9.0, 10.0, 1.0), None);
        assert_eq!(r.flag, Flag::Nogo);
        let mut i = FuelInputs::new(9.0, 48.0, 1.0);
        i.reserve_time_h = Some(0.25);
        let r = compute_fuel(i, Some(0.5));
        assert_eq!(r.flag, Flag::Caution);
        let mut i = FuelInputs::new(f64::NAN, 48.0, -1.0);
        i.extra_usg = Some(-3.0);
        let r = compute_fuel(i, None);
        assert_eq!(r.flag, Flag::Nogo);
        let names: Vec<String> = r.invalid_inputs.iter().map(|p| p.to_string()).collect();
        assert_eq!(names, vec!["burn_gph", "trip_time_h"]);
        assert_eq!(r.usable_fuel_usg.get(), 48.0);
        assert!(r.rows.iter().all(|row| row.time.is_none()));
    }

    #[test]
    fn invalid_default_reserve_is_caution_not_ignored() {
        for bad in [f64::NAN, -1.0, f64::INFINITY, f64::NEG_INFINITY] {
            let r = compute_fuel(FuelInputs::new(9.0, 48.0, 1.0), Some(bad));
            assert_eq!(r.flag, Flag::Caution);
            assert!(r.default_reserve_invalid && !r.reserve_below_default);
            assert_eq!(r.default_reserve_time, None);
        }
        // Still NOGO when the fuel is insufficient.
        let r = compute_fuel(FuelInputs::new(9.0, 1.0, 1.0), Some(f64::NAN));
        assert_eq!(r.flag, Flag::Nogo);
        assert!(r.default_reserve_invalid);
    }

    #[test]
    fn negative_extra_clamped() {
        let mut i = FuelInputs::new(9.0, 48.0, 1.0);
        i.extra_usg = Some(-5.0);
        let r = compute_fuel(i, None);
        assert_eq!(r.row(FuelRowKind::Extra).unwrap().usg.get(), 0.0);
    }

    #[test]
    fn overflow_is_nogo_not_inf() {
        let r = compute_fuel(FuelInputs::new(f64::MAX, 48.0, 10.0), None);
        assert_eq!(r.flag, Flag::Nogo);
        let names: Vec<String> = r.invalid_inputs.iter().map(|p| p.to_string()).collect();
        assert_eq!(
            names,
            vec![
                "trip (not finite)",
                "minimum (not finite)",
                "block (not finite)"
            ]
        );
        // Subnormal burn: extra / burn = inf. Used to read OK in Python.
        let mut i = FuelInputs::new(2.225073858507e-311, 1.0, 0.0);
        i.reserve_time_h = Some(0.0);
        i.extra_usg = Some(1.0);
        let r = compute_fuel(i, None);
        assert_eq!(r.flag, Flag::Nogo);
        let names: Vec<String> = r.invalid_inputs.iter().map(|p| p.to_string()).collect();
        assert_eq!(
            names,
            vec!["extra_time (not finite)", "block_time (not finite)"]
        );
        assert_eq!(r.usable_fuel_usg.get(), 1.0);
    }

    #[test]
    fn hhmm() {
        let h = |x| Some(Hours::new(x).unwrap());
        assert_eq!(hours_to_hhmm(h(1.5)), "1.30");
        assert_eq!(hours_to_hhmm(h(0.0)), "0.00");
        assert_eq!(hours_to_hhmm(h(59.5 / 60.0)), "1.00"); // 59.5 -> 60 (even)
        assert_eq!(hours_to_hhmm(h(0.5 / 60.0)), "0.00"); // 0.5 -> 0 (even)
        assert_eq!(hours_to_hhmm(None), "—");
        assert_eq!(hours_to_hhmm(h(MAX_DISPLAY_HOURS)), "1000000.00");
        assert_eq!(hours_to_hhmm(h(MAX_DISPLAY_HOURS * 1.0000001)), "—");
        assert_eq!(hours_to_hhmm(h(f64::MAX)), "—");
    }
}
