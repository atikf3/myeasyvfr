//! Deterministic engine of myEasyVFR, ported from `backend/app/engine/`
//! (phase 1: units, weight & balance, fuel, nav log, performance).
//!
//! Pure, no I/O, no `unsafe`, and no panics on any input: every fallible step
//! returns a `Result` or an enum. Every quantity inside the engine is a
//! validated newtype ([`units`]), so NaN and infinity cannot exist past the
//! boundary, and an unflyable leg is a variant ([`navlog::LegOutcome`]), not a
//! float sentinel.
//!
//! The Python engine stays the source of truth: this crate mirrors its
//! semantics exactly (proven by `backend/tests/test_engine_rs_differential.py`)
//! except where Python lets a non-finite number reach its output, which is
//! documented per function and in `engine-rs/README.md`.

#![forbid(unsafe_code)]

pub mod flag;
pub mod fuel;
pub mod minima;
pub mod navlog;
pub mod performance;
pub mod pycompat;
pub mod units;
pub mod weight_balance;

pub use flag::{Flag, worst};
pub use units::UnitError;
