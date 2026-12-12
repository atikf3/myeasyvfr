//! Thin PyO3 binding of `vfr_engine`, used only by the differential test
//! (`backend/tests/test_engine_rs_differential.py`). Not a runtime
//! dependency of the app.
//!
//! Each function takes the same raw arguments as its Python counterpart in
//! `backend/app/engine/` and returns a dict with the same field names as the
//! Python dataclass, so the test can compare them field by field. Values the
//! Rust engine refuses (a non-finite result Python would have returned, an
//! invalid aircraft) raise `ValueError`.

#![forbid(unsafe_code)]

mod minima;

use std::collections::BTreeMap;

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyList};

use vfr_engine::flag::{Flag, worst};
use vfr_engine::fuel::{self, FuelInputs};
use vfr_engine::navlog::{self, Leg, LegOutcome, RouteTotals};
use vfr_engine::performance::{self, PerfTable};
use vfr_engine::units::{
    Celsius, Feet, FuelDensity, Hectopascals, Hours, Kilograms, Pounds, UsGallons,
};
use vfr_engine::weight_balance::{self, Aircraft, CgEnvelope, Station};

fn val_err(e: impl std::fmt::Display) -> PyErr {
    PyValueError::new_err(e.to_string())
}

// --- units -------------------------------------------------------------------

#[pyfunction]
fn kg_to_lb(kg: f64) -> PyResult<f64> {
    let kg = Kilograms::new(kg).map_err(val_err)?;
    Ok(kg.to_pounds().map_err(val_err)?.get())
}

#[pyfunction]
fn lb_to_kg(lb: f64) -> PyResult<f64> {
    Ok(Pounds::new(lb).map_err(val_err)?.to_kilograms().get())
}

#[pyfunction]
#[pyo3(signature = (usg, density_lb_per_usg = 6.0))]
fn usg_to_lb(usg: f64, density_lb_per_usg: f64) -> PyResult<f64> {
    let d = FuelDensity::new(density_lb_per_usg).map_err(val_err)?;
    let usg = UsGallons::new(usg).map_err(val_err)?;
    Ok(usg.to_pounds(d).map_err(val_err)?.get())
}

// --- flags -------------------------------------------------------------------

fn parse_flag(s: &str) -> PyResult<Flag> {
    Flag::parse(s).ok_or_else(|| val_err(format!("unknown flag {s:?}")))
}

#[pyfunction]
fn flag_worst(flags: Vec<String>) -> PyResult<String> {
    let parsed = flags
        .iter()
        .map(|s| parse_flag(s))
        .collect::<PyResult<Vec<_>>>()?;
    Ok(worst(&parsed).as_str().to_string())
}

#[pyfunction]
fn flag_severity(flag: &str) -> PyResult<u8> {
    Ok(parse_flag(flag)?.severity())
}

// --- nav log -----------------------------------------------------------------

fn leg_dict<'py>(
    py: Python<'py>,
    from_wp: &str,
    to_wp: &str,
    true_course_deg: f64,
    distance_nm: f64,
    outcome: &LegOutcome,
) -> PyResult<Bound<'py, PyDict>> {
    let d = PyDict::new(py);
    d.set_item("from_wp", from_wp)?;
    d.set_item("to_wp", to_wp)?;
    d.set_item("true_course_deg", true_course_deg)?;
    d.set_item("distance_nm", distance_nm)?;
    match outcome {
        LegOutcome::Feasible(f) => {
            d.set_item("wca_deg", f.wca.get())?;
            d.set_item("true_heading_deg", f.true_heading.get())?;
            d.set_item("mag_heading_deg", f.mag_heading.get())?;
            d.set_item("ground_speed_kt", f.ground_speed.get())?;
            d.set_item("ete_min", f.ete.get())?;
            d.set_item("fuel_usg", f.fuel.get())?;
            d.set_item("feasible", true)?;
            d.set_item("infeasible_reason", py.None())?;
        }
        LegOutcome::Infeasible { reason } => {
            for k in [
                "wca_deg",
                "true_heading_deg",
                "mag_heading_deg",
                "ground_speed_kt",
                "ete_min",
                "fuel_usg",
            ] {
                d.set_item(k, py.None())?;
            }
            d.set_item("feasible", false)?;
            d.set_item("infeasible_reason", reason.to_string())?;
        }
    }
    Ok(d)
}

/// Python `compute_leg` on raw numbers (the course and distance are echoed
/// as given; invalid input is an infeasible leg, as in Python).
#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn compute_leg<'py>(
    py: Python<'py>,
    from_wp: &str,
    to_wp: &str,
    true_course_deg: f64,
    distance_nm: f64,
    tas_kt: f64,
    wind_dir_deg: f64,
    wind_speed_kt: f64,
    mag_var_deg: f64,
    burn_gph: f64,
) -> PyResult<Bound<'py, PyDict>> {
    let outcome = navlog::compute_leg_raw(
        true_course_deg,
        distance_nm,
        tas_kt,
        wind_dir_deg,
        wind_speed_kt,
        mag_var_deg,
        burn_gph,
    );
    leg_dict(py, from_wp, to_wp, true_course_deg, distance_nm, &outcome)
}

/// Python `compute_navlog`. `legs`: (from_wp, to_wp, true_course_deg,
/// distance_nm) tuples; an invalid leg raises (the Python `Leg` model would).
#[pyfunction]
fn compute_navlog<'py>(
    py: Python<'py>,
    legs: Vec<(String, String, f64, f64)>,
    tas_kt: f64,
    wind_dir_deg: f64,
    wind_speed_kt: f64,
    mag_var_deg: f64,
    burn_gph: f64,
) -> PyResult<Bound<'py, PyDict>> {
    let legs = legs
        .into_iter()
        .map(|(f, t, tc, d)| Leg::new(f, t, tc, d))
        .collect::<Result<Vec<_>, _>>()
        .map_err(val_err)?;
    let nav = navlog::compute_navlog(
        legs,
        tas_kt,
        wind_dir_deg,
        wind_speed_kt,
        mag_var_deg,
        burn_gph,
    );
    let out = PyDict::new(py);
    let list = PyList::empty(py);
    for (leg, outcome) in &nav.legs {
        list.append(leg_dict(
            py,
            &leg.from_wp,
            &leg.to_wp,
            leg.true_course.get(),
            leg.distance.get(),
            outcome,
        )?)?;
    }
    out.set_item("legs", list)?;
    out.set_item("total_distance_nm", nav.total_distance.map(|d| d.get()))?;
    match nav.totals {
        RouteTotals::Flyable { ete, fuel } => {
            out.set_item("total_ete_min", ete.get())?;
            out.set_item("total_fuel_usg", fuel.get())?;
            out.set_item("total_time_h", ete.get() / 60.0)?;
        }
        RouteTotals::NotFlyable => {
            out.set_item("total_ete_min", py.None())?;
            out.set_item("total_fuel_usg", py.None())?;
            out.set_item("total_time_h", py.None())?;
        }
    }
    out.set_item("feasible", nav.feasible())?;
    Ok(out)
}

// --- fuel --------------------------------------------------------------------

/// Python `hours_to_hhmm`. `None`, non-finite, negative or absurdly large
/// (> `MAX_DISPLAY_HOURS`) hours -> "—".
#[pyfunction]
#[pyo3(signature = (hours))]
fn hours_to_hhmm(hours: Option<f64>) -> String {
    fuel::hours_to_hhmm(hours.and_then(|h| Hours::new(h).ok()))
}

/// Python `compute_fuel`. A NaN, infinite or negative `default_reserve_time_h`
/// is reported as `default_reserve_invalid` (CAUTION), not ignored.
#[pyfunction]
#[pyo3(signature = (burn_gph, usable_fuel_usg, trip_time_h, alternate_time_h = Some(0.0),
                    reserve_time_h = Some(0.5), extra_usg = Some(0.0), default_reserve_time_h = None))]
#[allow(clippy::too_many_arguments)] // mirrors the Python signature
fn compute_fuel<'py>(
    py: Python<'py>,
    burn_gph: Option<f64>,
    usable_fuel_usg: Option<f64>,
    trip_time_h: Option<f64>,
    alternate_time_h: Option<f64>,
    reserve_time_h: Option<f64>,
    extra_usg: Option<f64>,
    default_reserve_time_h: Option<f64>,
) -> PyResult<Bound<'py, PyDict>> {
    let inputs = FuelInputs {
        burn_gph,
        usable_fuel_usg,
        trip_time_h,
        alternate_time_h,
        reserve_time_h,
        extra_usg,
    };
    let r = fuel::compute_fuel(inputs, default_reserve_time_h);
    let out = PyDict::new(py);
    let rows = PyList::empty(py);
    for row in &r.rows {
        let d = PyDict::new(py);
        d.set_item("label", row.kind.label())?;
        d.set_item("time_h", row.time.map(|t| t.get()))?;
        d.set_item("usg", row.usg.get())?;
        d.set_item("time_hhmm", row.time_hhmm())?;
        rows.append(d)?;
    }
    out.set_item("rows", rows)?;
    out.set_item("block_usg", r.block_usg.get())?;
    out.set_item("block_time_h", r.block_time.get())?;
    out.set_item("usable_fuel_usg", r.usable_fuel_usg.get())?;
    out.set_item("sufficient", r.sufficient)?;
    out.set_item("flag", r.flag.as_str())?;
    out.set_item("reserve_below_default", r.reserve_below_default)?;
    out.set_item(
        "default_reserve_time_h",
        r.default_reserve_time.map(|h| h.get()),
    )?;
    out.set_item("default_reserve_invalid", r.default_reserve_invalid)?;
    let invalid: Vec<String> = r.invalid_inputs.iter().map(|p| p.to_string()).collect();
    out.set_item("invalid_inputs", invalid)?;
    Ok(out)
}

// --- weight & balance --------------------------------------------------------

fn req<'py, T: FromPyObjectOwned<'py>>(d: &Bound<'py, PyDict>, key: &str) -> PyResult<T> {
    d.get_item(key)?
        .ok_or_else(|| val_err(format!("aircraft: missing {key:?}")))?
        .extract::<T>()
        .map_err(|e| {
            let e: PyErr = e.into();
            val_err(format!("aircraft: {key}: {e}"))
        })
}

fn envelope_from(vertices: &[(f64, f64)]) -> PyResult<CgEnvelope> {
    CgEnvelope::new(vertices).map_err(val_err)
}

/// Aircraft from a dict shaped like `Aircraft.model_dump()`.
fn aircraft_from(d: &Bound<'_, PyDict>) -> PyResult<Aircraft> {
    let density = match d.get_item("avgas_lb_per_usg")? {
        Some(v) => FuelDensity::new(v.extract::<f64>()?).map_err(val_err)?,
        None => FuelDensity::AVGAS,
    };
    let mut stations = Vec::new();
    let raw_stations: Vec<Bound<'_, PyDict>> = req(d, "stations")?;
    for s in &raw_stations {
        let name: String = req(s, "name")?;
        let arm: f64 = req(s, "arm_in")?;
        let max: Option<f64> = match s.get_item("max_weight_lb")? {
            Some(v) => v.extract()?,
            None => None,
        };
        stations.push(Station::new(name, arm, max).map_err(val_err)?);
    }
    let env: Bound<'_, PyDict> = req(d, "cg_envelope")?;
    let vertices: Vec<(f64, f64)> = req(&env, "vertices")?;
    Aircraft::new(
        req(d, "empty_weight_lb")?,
        req(d, "empty_arm_in")?,
        req(d, "mtow_lb")?,
        req(d, "fuel_arm_in")?,
        density,
        stations,
        envelope_from(&vertices)?,
    )
    .map_err(val_err)
}

/// Python `compute_weight_balance(aircraft, load_lb, fuel_usg)`. Load values
/// that are not numbers are treated like NaN (reported as invalid).
#[pyfunction]
fn compute_weight_balance<'py>(
    py: Python<'py>,
    aircraft: &Bound<'py, PyDict>,
    load_lb: &Bound<'py, PyDict>,
    fuel_usg: f64,
) -> PyResult<Bound<'py, PyDict>> {
    let ac = aircraft_from(aircraft)?;
    let mut loads = BTreeMap::new();
    for (k, v) in load_lb.iter() {
        let value = v.extract::<f64>().unwrap_or(f64::NAN);
        loads.insert(k.extract::<String>()?, value);
    }
    let r = weight_balance::compute_weight_balance(&ac, &loads, fuel_usg);
    let out = PyDict::new(py);
    let rows = PyList::empty(py);
    for row in &r.rows {
        let d = PyDict::new(py);
        d.set_item("name", &row.name)?;
        d.set_item("weight_lb", row.weight.get())?;
        d.set_item("arm_in", row.arm.map(|a| a.get()))?;
        d.set_item("moment_in_lb", row.moment_in_lb())?;
        rows.append(d)?;
    }
    out.set_item("rows", rows)?;
    out.set_item("total_weight_lb", r.total_weight.get())?;
    out.set_item("total_moment_in_lb", r.total_moment_in_lb)?;
    out.set_item("cg_in", r.cg.get())?;
    out.set_item("mtow_lb", r.mtow.get())?;
    out.set_item("within_mtow", r.within_mtow)?;
    out.set_item("within_envelope", r.within_envelope)?;
    out.set_item("station_overloads", &r.station_overloads)?;
    out.set_item("flag", r.flag.as_str())?;
    out.set_item("unknown_stations", &r.unknown_stations)?;
    out.set_item("invalid_loads", &r.invalid_loads)?;
    out.set_item("cg_determined", r.cg_determined())?;
    out.set_item("over_by_lb", r.over_by_lb())?;
    Ok(out)
}

/// Python `CGEnvelope` validation: the cleaned vertex list, or ValueError.
#[pyfunction]
fn validate_cg_envelope(vertices: Vec<(f64, f64)>) -> PyResult<Vec<(f64, f64)>> {
    Ok(envelope_from(&vertices)?.vertices().to_vec())
}

/// Python `point_in_polygon` (the envelope is validated first).
#[pyfunction]
fn point_in_polygon(weight: f64, cg: f64, vertices: Vec<(f64, f64)>) -> PyResult<bool> {
    Ok(weight_balance::point_in_polygon(
        weight,
        cg,
        &envelope_from(&vertices)?,
    ))
}

// --- performance -------------------------------------------------------------

/// The three ISA formulas return `None` (not computed) wherever Python does:
/// a non-finite input or a result outside the formula's real, finite domain.
#[pyfunction]
fn isa_temp_c(pressure_altitude_ft: f64) -> Option<f64> {
    let pa = Feet::new(pressure_altitude_ft).ok()?;
    Some(performance::isa_temp_c(pa).ok()?.get())
}

#[pyfunction]
fn pressure_altitude_ft(elevation_ft: f64, qnh_hpa: f64) -> Option<f64> {
    let e = Feet::new(elevation_ft).ok()?;
    let q = Hectopascals::new(qnh_hpa).ok()?;
    Some(performance::pressure_altitude_ft(e, q).ok()?.get())
}

#[pyfunction]
fn density_altitude_ft(pressure_altitude_ft: f64, oat_c: f64) -> Option<f64> {
    let pa = Feet::new(pressure_altitude_ft).ok()?;
    let t = Celsius::new(oat_c).ok()?;
    Some(performance::density_altitude_ft(pa, t).ok()?.get())
}

/// Python `table_lookup`. An invalid table raises ValueError (the Python
/// `PerformanceTable` model would reject it).
#[pyfunction]
fn table_lookup(
    pressure_altitudes_ft: Vec<f64>,
    temperatures_c: Vec<f64>,
    values: Vec<Vec<f64>>,
    pressure_altitude: f64,
    oat_c: f64,
) -> PyResult<Option<f64>> {
    let t = PerfTable::new(pressure_altitudes_ft, temperatures_c, values).map_err(val_err)?;
    Ok(t.lookup(pressure_altitude, oat_c).map(|m| m.get()))
}

#[pymodule]
fn vfr_engine_py(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(kg_to_lb, m)?)?;
    m.add_function(wrap_pyfunction!(lb_to_kg, m)?)?;
    m.add_function(wrap_pyfunction!(usg_to_lb, m)?)?;
    m.add_function(wrap_pyfunction!(flag_worst, m)?)?;
    m.add_function(wrap_pyfunction!(flag_severity, m)?)?;
    m.add_function(wrap_pyfunction!(compute_leg, m)?)?;
    m.add_function(wrap_pyfunction!(compute_navlog, m)?)?;
    m.add_function(wrap_pyfunction!(hours_to_hhmm, m)?)?;
    m.add_function(wrap_pyfunction!(compute_fuel, m)?)?;
    m.add_function(wrap_pyfunction!(compute_weight_balance, m)?)?;
    m.add_function(wrap_pyfunction!(validate_cg_envelope, m)?)?;
    m.add_function(wrap_pyfunction!(point_in_polygon, m)?)?;
    m.add_function(wrap_pyfunction!(isa_temp_c, m)?)?;
    m.add_function(wrap_pyfunction!(pressure_altitude_ft, m)?)?;
    m.add_function(wrap_pyfunction!(density_altitude_ft, m)?)?;
    m.add_function(wrap_pyfunction!(table_lookup, m)?)?;
    minima::register(m)?;
    Ok(())
}
