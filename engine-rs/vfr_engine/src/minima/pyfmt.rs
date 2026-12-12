//! CPython string and number behaviour the minima rows depend on, reproduced
//! exactly so the row text matches the Python engine byte for byte.
//!
//! * [`fmt_g`]: `format(x, "g")` (6 significant digits, `%g` exponent rule).
//! * [`py_repr`]: `repr(float)` / `str(float)` (shortest round-trip digits,
//!   scientific when the exponent is `< -4` or `>= 16`).
//! * [`py_strip`]: `str.strip()` with no argument, which strips the
//!   characters for which `str.isspace()` is true. That set is Rust's
//!   `White_Space` plus U+001C..U+001F (the ASCII separators).
//! * [`py_upper`]: `str.upper()` (full Unicode case mapping, e.g. `ß` -> `SS`).
//! * [`cmp_f64_i64`]: Python's exact comparison of a float with an int
//!   (Python never rounds the int to a float before comparing).
//! * [`micros_to_seconds`]: `timedelta.total_seconds()`, a correctly rounded
//!   integer division of microseconds by 10^6.
//!
//! The `{:e}` / `{:.Ne}` formatting of Rust's standard library is correctly
//! rounded and its shortest form picks the same digits as CPython's `repr`,
//! so both helpers only rearrange those digits.

use std::cmp::Ordering;

/// Python `str.isspace()` for one character.
pub fn is_py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// Python `s.strip()` (no argument).
pub fn py_strip(s: &str) -> &str {
    s.trim_matches(is_py_space)
}

/// Python `s.upper()`.
pub fn py_upper(s: &str) -> String {
    s.to_uppercase()
}

/// Splits Rust's `{:e}` output ("-1.2345e3") into (negative, digits, exponent).
fn sci_parts(s: &str) -> Option<(bool, String, i32)> {
    let (neg, body) = match s.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, s),
    };
    let (mantissa, exp) = body.split_once('e')?;
    let exp: i32 = exp.parse().ok()?;
    let digits: String = mantissa.chars().filter(|c| *c != '.').collect();
    Some((neg, digits, exp))
}

fn special(x: f64) -> Option<String> {
    if x.is_nan() {
        Some("nan".to_string())
    } else if x.is_infinite() {
        Some(if x > 0.0 { "inf" } else { "-inf" }.to_string())
    } else {
        None
    }
}

/// Places the decimal point in `digits` (d0.d1d2... x 10^exp) for fixed
/// notation; `min_frac` is the minimum number of fraction digits.
fn fixed(digits: &str, exp: i32, min_frac: usize) -> String {
    let mut out = String::new();
    if exp < 0 {
        out.push_str("0.");
        for _ in 0..(-exp - 1) {
            out.push('0');
        }
        out.push_str(digits);
        return out;
    }
    let int_len = usize::try_from(exp).unwrap_or(0).saturating_add(1);
    let mut chars = digits.chars();
    for _ in 0..int_len {
        out.push(chars.next().unwrap_or('0'));
    }
    let frac: String = chars.collect();
    if frac.len() < min_frac {
        out.push('.');
        out.push_str(&frac);
        for _ in frac.len()..min_frac {
            out.push('0');
        }
    } else if !frac.is_empty() {
        out.push('.');
        out.push_str(&frac);
    }
    out
}

fn scientific(digits: &str, exp: i32) -> String {
    let mut chars = digits.chars();
    let mut out = String::new();
    out.push(chars.next().unwrap_or('0'));
    let rest: String = chars.collect();
    if !rest.is_empty() {
        out.push('.');
        out.push_str(&rest);
    }
    let sign = if exp < 0 { '-' } else { '+' };
    out.push_str(&format!("e{sign}{:02}", exp.unsigned_abs()));
    out
}

fn strip_trailing_zeros(digits: &str) -> String {
    let t = digits.trim_end_matches('0');
    if t.is_empty() {
        "0".to_string()
    } else {
        t.to_string()
    }
}

/// Python `format(x, "g")`.
pub fn fmt_g(x: f64) -> String {
    if let Some(s) = special(x) {
        return s;
    }
    let Some((neg, digits, exp)) = sci_parts(&format!("{x:.5e}")) else {
        return format!("{x}");
    };
    let digits = strip_trailing_zeros(&digits);
    let body = if (-4..6).contains(&exp) {
        fixed(&digits, exp, 0)
    } else {
        scientific(&digits, exp)
    };
    if neg { format!("-{body}") } else { body }
}

/// Python `repr(x)` / `str(x)` for a float.
pub fn py_repr(x: f64) -> String {
    if let Some(s) = special(x) {
        return s;
    }
    let Some((neg, digits, exp)) = sci_parts(&format!("{x:e}")) else {
        return format!("{x}");
    };
    let body = if (-4..16).contains(&exp) {
        fixed(&digits, exp, 1)
    } else {
        scientific(&digits, exp)
    };
    if neg { format!("-{body}") } else { body }
}

/// Python's exact `float` vs `int` comparison (`None` only for NaN).
pub fn cmp_f64_i64(f: f64, i: i64) -> Option<Ordering> {
    if f.is_nan() {
        return None;
    }
    // 2^63 is exactly representable; every f64 in [-2^63, 2^63) truncates
    // into an i64 without loss.
    const TWO_63: f64 = 9_223_372_036_854_775_808.0;
    if f >= TWO_63 {
        return Some(Ordering::Greater);
    }
    if f < -TWO_63 {
        return Some(Ordering::Less);
    }
    let t = f.trunc();
    let ti = t as i64;
    match ti.cmp(&i) {
        Ordering::Equal => (f - t).partial_cmp(&0.0),
        other => Some(other),
    }
}

/// Exact value of `c * 2^30` as an integer, if it is one and fits.
fn scaled_2_30(c: f64) -> Option<i128> {
    let bits = c.to_bits();
    let neg = (bits >> 63) != 0;
    let exp = i32::try_from((bits >> 52) & 0x7ff).ok()?;
    let frac = i128::from(bits & ((1_u64 << 52) - 1));
    if exp == 0 || exp == 0x7ff {
        return None;
    }
    let mant = frac | (1_i128 << 52);
    let shift = exp - 1075 + 30;
    if !(0..=70).contains(&shift) {
        return None;
    }
    let v = mant.checked_shl(u32::try_from(shift).ok()?)?;
    Some(if neg { -v } else { v })
}

/// Python `timedelta(microseconds=us).total_seconds()`: `us / 10**6`
/// correctly rounded (ties to even), as CPython's int true division is.
pub fn micros_to_seconds(us: i64) -> f64 {
    const EXACT: u64 = 1 << 53;
    let approx = us as f64 / 1e6;
    if us.unsigned_abs() <= EXACT {
        // `us` is exact as an f64 and so is 1e6: one correctly rounded division.
        return approx;
    }
    // |us| > 2^53: `us as f64` was rounded. Pick, among the neighbours of the
    // estimate, the float closest to us / 10^6 (exactly, in i128).
    let target = i128::from(us) << 30;
    let err = |c: f64| -> Option<i128> {
        scaled_2_30(c)
            .and_then(|s| s.checked_mul(1_000_000))
            .map(|v| (v - target).abs())
    };
    let next_up = |x: f64| {
        f64::from_bits(if x > 0.0 {
            x.to_bits() + 1
        } else {
            x.to_bits() - 1
        })
    };
    let next_down = |x: f64| {
        f64::from_bits(if x > 0.0 {
            x.to_bits() - 1
        } else {
            x.to_bits() + 1
        })
    };
    let mut best = approx;
    let mut best_err = err(approx);
    for cand in [
        next_down(next_down(approx)),
        next_down(approx),
        next_up(approx),
        next_up(next_up(approx)),
    ] {
        let e = err(cand);
        let better = match (e, best_err) {
            (Some(e), Some(b)) => e < b || (e == b && cand.to_bits() & 1 == 0),
            (Some(_), None) => true,
            _ => false,
        };
        if better {
            best = cand;
            best_err = e;
        }
    }
    best
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::panic)]
mod tests {
    use super::*;

    #[test]
    fn g_matches_cpython() {
        // Checked against CPython 3.13 `format(x, "g")`.
        let cases = [
            (10.0, "10"),
            (1500.0, "1500"),
            (0.5, "0.5"),
            (1e17, "1e+17"),
            (0.0001, "0.0001"),
            (1e-5, "1e-05"),
            (999_999.5, "1e+06"),
            (123_456.7, "123457"),
            (-0.0, "-0"),
            (0.0, "0"),
            (12.345_678, "12.3457"),
            (f64::NAN, "nan"),
            (f64::NEG_INFINITY, "-inf"),
        ];
        for (x, want) in cases {
            assert_eq!(fmt_g(x), want, "{x}");
        }
    }

    #[test]
    fn repr_matches_cpython() {
        let cases = [
            (1e16, "1e+16"),
            (1.5e-7, "1.5e-07"),
            (123_456_789_012_345_678.0, "1.2345678901234568e+17"),
            (1_234_567_890_123_456.0, "1234567890123456.0"),
            (1500.0, "1500.0"),
            (0.1, "0.1"),
            (0.0001, "0.0001"),
            (-0.0, "-0.0"),
            (2.5, "2.5"),
        ];
        for (x, want) in cases {
            assert_eq!(py_repr(x), want, "{x}");
        }
    }

    #[test]
    fn strip_and_upper() {
        assert_eq!(py_strip("\u{1c} +RA\u{3000}"), "+RA");
        assert_eq!(py_strip("\u{200b}x"), "\u{200b}x");
        assert_eq!(py_upper("ßra"), "SSRA");
    }

    #[test]
    fn exact_int_float_compare() {
        assert_eq!(cmp_f64_i64(0.5, 0), Some(Ordering::Greater));
        assert_eq!(cmp_f64_i64(-0.5, 0), Some(Ordering::Less));
        assert_eq!(cmp_f64_i64(-0.0, 0), Some(Ordering::Equal));
        // 2^53 + 1 is not a float; Python: 9007199254740992.0 < 2**53 + 1.
        assert_eq!(
            cmp_f64_i64(9_007_199_254_740_992.0, 9_007_199_254_740_993),
            Some(Ordering::Less)
        );
        assert_eq!(
            cmp_f64_i64(f64::INFINITY, i64::MAX),
            Some(Ordering::Greater)
        );
        assert_eq!(cmp_f64_i64(f64::NAN, 0), None);
    }

    #[test]
    fn total_seconds_is_correctly_rounded() {
        assert_eq!(micros_to_seconds(1_500_000), 1.5);
        assert_eq!(micros_to_seconds(-90_000_000), -90.0);
        // CPython: timedelta(microseconds=2**60 + 1).total_seconds()
        assert_eq!(micros_to_seconds((1 << 60) + 1), 1_152_921_504_606.847);
        // CPython: (2**62 + 12345) / 10**6
        assert_eq!(micros_to_seconds((1 << 62) + 12_345), 4_611_686_018_427.4);
    }
}
