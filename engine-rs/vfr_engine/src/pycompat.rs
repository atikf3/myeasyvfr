//! Small helpers that reproduce CPython's numeric behaviour bit for bit, so
//! the port matches the Python engine exactly (not just "within 1e-9").
//!
//! * `f0` / `f1`: Rust's `{:.N}` rounds the exact binary value to nearest,
//!   ties to even, and prints `-0` for negative zero, like Python's
//!   `format(x, ".Nf")`.
//! * `py_max`: Python's `max(a, b)` keeps the first argument on ties.
//! * `py_sum`: since 3.12, CPython's built-in `sum()` of floats is
//!   compensated (Neumaier). A naive `+` fold differs in the last bit, which
//!   the differential test caught on nav-log and W&B totals.

/// Python `f"{x:.0f}"`.
pub fn f0(x: f64) -> String {
    format!("{x:.0}")
}

/// Python `f"{x:.1f}"`.
pub fn f1(x: f64) -> String {
    format!("{x:.1}")
}

/// Python `max(a, b)` for floats: returns `a` unless `b > a` (so
/// `max(-0.0, 0.0)` is `-0.0`, and a NaN `a` is kept).
pub fn py_max(a: f64, b: f64) -> f64 {
    if b > a { b } else { a }
}

/// CPython >= 3.12 `sum(floats)` (start = 0): Neumaier compensated
/// summation, as in `Python/bltinmodule.c` `builtin_sum_impl`. The
/// compensation is added at the end only when non-zero and finite, so an
/// overflowed sum stays `inf` (never NaN).
pub fn py_sum(values: impl IntoIterator<Item = f64>) -> f64 {
    let mut f = 0.0_f64;
    let mut c = 0.0_f64;
    for x in values {
        let t = f + x;
        if f.abs() >= x.abs() {
            c += (f - t) + x;
        } else {
            c += (x - t) + f;
        }
        f = t;
    }
    if c != 0.0 && c.is_finite() {
        f += c;
    }
    f
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_python_format() {
        // Values checked against CPython 3.12 `format(x, ".0f")` / ".1f".
        assert_eq!(f0(0.5), "0");
        assert_eq!(f0(1.5), "2");
        assert_eq!(f0(2.5), "2");
        assert_eq!(f0(-0.3), "-0");
        assert_eq!(f0(199.99), "200");
        assert_eq!(f1(0.25), "0.2");
        assert_eq!(f1(0.35), "0.3"); // 0.35 is 0.34999... in binary
        assert_eq!(f1(48.0), "48.0");
        assert_eq!(py_max(-0.0, 0.0).to_bits(), (-0.0f64).to_bits());
        assert_eq!(py_max(-1.0, 0.0), 0.0);
    }

    #[test]
    fn sum_is_compensated_like_cpython() {
        // CPython 3.12: sum([0.1] * 10) == 1.0 (a naive fold gives 0.9999999999999999).
        assert_eq!(py_sum([0.1; 10]), 1.0);
        // sum([1e308, 1e308]) == inf, not nan.
        assert_eq!(py_sum([1e308, 1e308]), f64::INFINITY);
        assert_eq!(py_sum([1.0, 1e100, 1.0, -1e100]), 2.0);
        assert_eq!(py_sum(std::iter::empty()), 0.0);
    }
}
