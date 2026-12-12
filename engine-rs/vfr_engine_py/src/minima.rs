//! Binding of `vfr_engine::minima` (phase 2), for
//! `backend/tests/test_engine_rs_minima_differential.py`.
//!
//! METARs and TAFs are read by attribute, so the test passes the very same
//! `MetarDecoded` / `TafDecoded` objects to both engines. Thresholds, DABS
//! hits and NOTAMs are the same dicts Python takes. Rows come back as dicts
//! with the `MinimaRow` field names (`flag` as its string value).
//!
//! A NaN/inf METAR number (or a negative visibility / wind / gust) is read as
//! missing, like Python's `MetarDecoded` validators; an invalid threshold of
//! any type is rejected and reported, like Python's `sanitize_thresholds`.
//! Refused (`OverflowError`): a cloud base outside `i64`.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyList, PyString};

use vfr_engine::flag::Flag;
use vfr_engine::minima::taf::DEFAULT_METAR_REPRESENTATIVE_MIN;
use vfr_engine::minima::thresholds::{MinimaThresholds, Num, RawThresholds, RawValue, Sanitized};
use vfr_engine::minima::weather::{
    CloudLayer, Cover, MetarDecoded, Observed, Reading, SkyCondition, TafDecoded, TafGroup,
    TafKind, Timestamp, reading_or_missing,
};
use vfr_engine::minima::{self, DabsHit, MinimaRow, Notam, WeatherInputs};

fn val_err(e: impl std::fmt::Display) -> PyErr {
    PyValueError::new_err(e.to_string())
}

// --- inputs -------------------------------------------------------------------

/// A reading attribute: `None`, NaN/inf and (for a magnitude) a negative
/// value are all `Missing`, exactly like Python's `MetarDecoded` validators.
fn opt_reading(
    obj: &Bound<'_, PyAny>,
    attr: &'static str,
    magnitude: bool,
) -> PyResult<Observed<Reading>> {
    let v: Option<f64> = obj.getattr(attr)?.extract()?;
    Ok(reading_or_missing(v, magnitude))
}

fn timestamp(v: &Bound<'_, PyAny>) -> PyResult<Timestamp> {
    let field = |name: &str| -> PyResult<i64> { v.getattr(name)?.extract() };
    let offset = v.call_method0("utcoffset")?;
    let offset_us = if offset.is_none() {
        if !v.getattr("tzinfo")?.is_none() {
            return Err(val_err("datetime: tzinfo without a UTC offset"));
        }
        None
    } else {
        let days: i64 = offset.getattr("days")?.extract()?;
        let secs: i64 = offset.getattr("seconds")?.extract()?;
        let us: i64 = offset.getattr("microseconds")?.extract()?;
        Some((days * 86_400 + secs) * 1_000_000 + us)
    };
    Timestamp::from_fields(
        field("year")?,
        field("month")?,
        field("day")?,
        field("hour")?,
        field("minute")?,
        field("second")?,
        field("microsecond")?,
        offset_us,
    )
    .ok_or_else(|| val_err("datetime out of range"))
}

fn opt_timestamp(v: Option<&Bound<'_, PyAny>>) -> PyResult<Option<Timestamp>> {
    match v {
        Some(v) if !v.is_none() => Ok(Some(timestamp(v)?)),
        _ => Ok(None),
    }
}

fn clouds_from(obj: &Bound<'_, PyAny>) -> PyResult<Vec<CloudLayer>> {
    let mut clouds = Vec::new();
    for c in obj.getattr("clouds")?.try_iter()? {
        let c = c?;
        let base = c.getattr("base_ft_agl")?;
        clouds.push(CloudLayer {
            cover: Cover::parse(&c.getattr("cover")?.extract::<String>()?),
            base_ft_agl: if base.is_none() {
                Observed::Missing
            } else {
                Observed::Known(base.extract::<i64>()?)
            },
        });
    }
    Ok(clouds)
}

/// `clouds_reported`: `None` / `True` / `False`.
fn sky_from(obj: &Bound<'_, PyAny>) -> PyResult<SkyCondition> {
    let reported = obj.getattr("clouds_reported")?;
    Ok(if reported.is_none() {
        SkyCondition::Unspecified
    } else if reported.extract::<bool>()? {
        SkyCondition::Reported
    } else {
        SkyCondition::NotReported
    })
}

/// The `WeatherConditions` fields of a METAR or a TAF group; `icao`, `raw`,
/// `observed` and `qnh_hpa` empty.
fn conditions_from(obj: &Bound<'_, PyAny>) -> PyResult<MetarDecoded> {
    Ok(MetarDecoded {
        icao: String::new(),
        raw: String::new(),
        observed: Observed::Missing,
        wind_dir_deg: opt_reading(obj, "wind_dir_deg", false)?,
        wind_speed_kt: opt_reading(obj, "wind_speed_kt", true)?,
        wind_gust_kt: opt_reading(obj, "wind_gust_kt", true)?,
        wind_variable: obj.getattr("wind_variable")?.is_truthy()?,
        visibility_km: opt_reading(obj, "visibility_km", true)?,
        clouds: clouds_from(obj)?,
        sky: sky_from(obj)?,
        phenomena: obj.getattr("phenomena")?.extract()?,
        qnh_hpa: Observed::Missing,
    })
}

fn metar_from(obj: &Bound<'_, PyAny>) -> PyResult<MetarDecoded> {
    let observed = obj.getattr("observed")?;
    Ok(MetarDecoded {
        icao: obj.getattr("icao")?.extract()?,
        raw: obj.getattr("raw")?.extract()?,
        observed: Observed::from_option(opt_timestamp(Some(&observed))?),
        qnh_hpa: opt_reading(obj, "qnh_hpa", false)?,
        ..conditions_from(obj)?
    })
}

fn attr_timestamp(obj: &Bound<'_, PyAny>, attr: &str) -> PyResult<Option<Timestamp>> {
    opt_timestamp(Some(&obj.getattr(attr)?))
}

fn taf_group_from(obj: &Bound<'_, PyAny>) -> PyResult<TafGroup> {
    Ok(TafGroup {
        kind: TafKind::parse(&obj.getattr("kind")?.extract::<String>()?),
        label: obj.getattr("label")?.extract()?,
        valid_from: attr_timestamp(obj, "valid_from")?,
        valid_to: attr_timestamp(obj, "valid_to")?,
        wx: conditions_from(obj)?,
        phenomena_reported: obj.getattr("phenomena_reported")?.is_truthy()?,
    })
}

fn taf_from(obj: &Bound<'_, PyAny>) -> PyResult<TafDecoded> {
    let mut groups = Vec::new();
    for g in obj.getattr("groups")?.try_iter()? {
        groups.push(taf_group_from(&g?)?);
    }
    Ok(TafDecoded {
        icao: obj.getattr("icao")?.extract()?,
        valid_from: attr_timestamp(obj, "valid_from")?,
        valid_to: attr_timestamp(obj, "valid_to")?,
        groups,
    })
}

fn raw_value(v: &Bound<'_, PyAny>) -> PyResult<RawValue> {
    if v.is_none() {
        Ok(RawValue::Null)
    } else if v.is_instance_of::<PyBool>() {
        Ok(RawValue::Bool(v.extract()?))
    } else if v.is_instance_of::<PyInt>() {
        // An int beyond i64 exceeds 1e9 too: an invalid limit, not an error.
        Ok(match v.extract::<i64>() {
            Ok(i) => RawValue::Num(Num::Int(i)),
            Err(_) => RawValue::HugeInt,
        })
    } else if v.is_instance_of::<PyFloat>() {
        Ok(RawValue::Num(Num::Float(v.extract()?)))
    } else if v.is_instance_of::<PyString>() {
        Ok(RawValue::Text(v.extract()?))
    } else if let Ok(list) = v.cast::<PyList>() {
        // Only a list of strings is a valid code list.
        let mut items = Vec::new();
        for item in list.iter() {
            if !item.is_instance_of::<PyString>() {
                return Ok(RawValue::Other);
            }
            items.push(item.extract::<String>()?);
        }
        Ok(RawValue::StrList(items))
    } else if let Ok(d) = v.cast::<PyDict>() {
        Ok(RawValue::Map(map_entries(d, false)?))
    } else {
        Ok(RawValue::Other)
    }
}

/// Dict entries in order. A non-string top-level key is skipped (Python
/// neither reads nor rejects it); a nested (band) key is `str()`-ed, as in
/// Python's `f"bands.{key}"`.
fn map_entries(d: &Bound<'_, PyDict>, top_level: bool) -> PyResult<Vec<(String, RawValue)>> {
    let mut out = Vec::new();
    for (k, v) in d.iter() {
        let key: String = if k.is_instance_of::<PyString>() {
            k.extract()?
        } else if top_level {
            continue;
        } else {
            k.str()?.extract()?
        };
        out.push((key, raw_value(&v)?));
    }
    Ok(out)
}

/// The thresholds argument: a dict, or anything else (`None` included),
/// which Python reports as an invalid `thresholds`.
fn sanitized(thresholds: Option<&Bound<'_, PyAny>>) -> PyResult<Sanitized> {
    let raw = match thresholds.map(|t| t.cast::<PyDict>()) {
        Some(Ok(d)) => RawThresholds::Mapping(map_entries(d, true)?),
        _ => RawThresholds::NotAMapping,
    };
    Ok(MinimaThresholds::from_raw(&raw))
}

fn flag_from(v: &Bound<'_, PyAny>) -> PyResult<Flag> {
    let s: String = v.extract()?;
    Flag::parse(&s).ok_or_else(|| val_err(format!("{s:?} is not a valid Flag")))
}

/// `str(d[key])` if the key is present.
fn opt_str_of(d: &Bound<'_, PyDict>, key: &str) -> PyResult<Option<String>> {
    d.get_item(key)?
        .map(|v| v.str()?.extract::<String>())
        .transpose()
}

/// `d[key]`, which must be a string, if present.
fn opt_string(d: &Bound<'_, PyDict>, key: &str) -> PyResult<Option<String>> {
    d.get_item(key)?.map(|v| v.extract::<String>()).transpose()
}

fn dabs_from(d: &Bound<'_, PyDict>) -> PyResult<DabsHit> {
    let note = match d.get_item("note")? {
        Some(v) if !v.is_none() => Some(v.extract::<String>()?),
        _ => None,
    };
    Ok(DabsHit {
        area: opt_str_of(d, "area")?,
        summary: opt_string(d, "summary")?,
        flag: d.get_item("flag")?.map(|v| flag_from(&v)).transpose()?,
        note,
    })
}

fn notam_from(d: &Bound<'_, PyDict>) -> PyResult<Notam> {
    Ok(Notam {
        id: opt_str_of(d, "id")?,
        summary: opt_string(d, "summary")?,
        flag: d.get_item("flag")?.map(|v| flag_from(&v)).transpose()?,
    })
}

// --- outputs ------------------------------------------------------------------

fn row_dict<'py>(py: Python<'py>, r: &MinimaRow) -> PyResult<Bound<'py, PyDict>> {
    let d = PyDict::new(py);
    d.set_item("label", &r.label)?;
    d.set_item("value", &r.value)?;
    d.set_item("threshold", &r.threshold)?;
    d.set_item("flag", r.flag.as_str())?;
    d.set_item("note", r.note.as_deref())?;
    Ok(d)
}

fn rows_list<'py>(py: Python<'py>, rows: &[MinimaRow]) -> PyResult<Bound<'py, PyList>> {
    let list = PyList::empty(py);
    for r in rows {
        list.append(row_dict(py, r)?)?;
    }
    Ok(list)
}

// --- functions ------------------------------------------------------------------

/// Python `wx_components(code)`, as a sorted list.
#[pyfunction]
fn minima_wx_components(code: &str) -> Vec<String> {
    minima::wx_components(code).into_iter().collect()
}

/// The rejected keys of Python `sanitize_thresholds(thresholds)` (dict order).
#[pyfunction]
fn minima_rejected_thresholds(thresholds: &Bound<'_, PyAny>) -> PyResult<Vec<String>> {
    Ok(sanitized(Some(thresholds))?.rejected)
}

/// Python `evaluate_station(metar, thresholds, role, now=, taf_missing=)`.
#[pyfunction]
#[pyo3(signature = (metar, thresholds, role = None, *, now = None, taf_missing = false))]
fn minima_evaluate_station<'py>(
    py: Python<'py>,
    metar: &Bound<'py, PyAny>,
    thresholds: Option<&Bound<'py, PyAny>>,
    role: Option<&str>,
    now: Option<&Bound<'py, PyAny>>,
    taf_missing: bool,
) -> PyResult<Bound<'py, PyList>> {
    let t = sanitized(thresholds)?;
    let rows = minima::evaluate_station(
        &metar_from(metar)?,
        &t.thresholds,
        role,
        opt_timestamp(now)?,
        taf_missing,
    );
    rows_list(py, &rows)
}

/// Python `evaluate(metars, thresholds, tafs=, dabs_hits=, notams=, roles=,
/// available=, source=, now=, etd=, eta=, metar_representative_min=)` as a
/// dict of the `MinimaResult` fields.
#[pyfunction]
#[pyo3(signature = (
    metars, thresholds, *, tafs = None, dabs_hits = None, notams = None, roles = None,
    available = true, source = None, now = None, etd = None, eta = None,
    metar_representative_min = DEFAULT_METAR_REPRESENTATIVE_MIN
))]
#[allow(clippy::too_many_arguments)]
fn minima_evaluate<'py>(
    py: Python<'py>,
    metars: Vec<Bound<'py, PyAny>>,
    thresholds: Option<&Bound<'py, PyAny>>,
    tafs: Option<Vec<Bound<'py, PyAny>>>,
    dabs_hits: Option<Vec<Bound<'py, PyDict>>>,
    notams: Option<Vec<Bound<'py, PyDict>>>,
    roles: Option<&Bound<'py, PyDict>>,
    available: bool,
    source: Option<String>,
    now: Option<&Bound<'py, PyAny>>,
    etd: Option<&Bound<'py, PyAny>>,
    eta: Option<&Bound<'py, PyAny>>,
    metar_representative_min: f64,
) -> PyResult<Bound<'py, PyDict>> {
    let metars = metars
        .iter()
        .map(metar_from)
        .collect::<PyResult<Vec<_>>>()?;
    let tafs = tafs
        .unwrap_or_default()
        .iter()
        .map(taf_from)
        .collect::<PyResult<Vec<_>>>()?;
    let dabs = dabs_hits
        .unwrap_or_default()
        .iter()
        .map(dabs_from)
        .collect::<PyResult<Vec<_>>>()?;
    let notams = notams
        .unwrap_or_default()
        .iter()
        .map(notam_from)
        .collect::<PyResult<Vec<_>>>()?;
    let mut role_list = Vec::new();
    if let Some(r) = roles {
        for (k, v) in r.iter() {
            role_list.push((k.extract::<String>()?, v.extract::<String>()?));
        }
    }
    let t = sanitized(thresholds)?;
    let res = minima::evaluate(
        &WeatherInputs {
            metars: &metars,
            tafs: &tafs,
            dabs_hits: &dabs,
            notams: &notams,
            roles: &role_list,
            available,
            source: source.as_deref(),
            now: opt_timestamp(now)?,
            etd: opt_timestamp(etd)?,
            eta: opt_timestamp(eta)?,
            metar_representative_min,
        },
        &t,
    );
    let d = PyDict::new(py);
    d.set_item("rows", rows_list(py, &res.rows)?)?;
    d.set_item("overall", res.overall.as_str())?;
    d.set_item("available", res.available)?;
    d.set_item("source", res.source.as_deref())?;
    Ok(d)
}

/// Adds the minima functions to the extension module.
pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(minima_wx_components, m)?)?;
    m.add_function(wrap_pyfunction!(minima_rejected_thresholds, m)?)?;
    m.add_function(wrap_pyfunction!(minima_evaluate_station, m)?)?;
    m.add_function(wrap_pyfunction!(minima_evaluate, m)?)?;
    Ok(())
}
