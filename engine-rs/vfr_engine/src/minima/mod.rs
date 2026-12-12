//! Minima / GO-NO-GO rules engine (spec 6.4). Python reference:
//! `backend/app/engine/minima.py`.
//!
//! A transparent rules engine: every row carries the observed value, the
//! threshold and the resulting flag, and the overall verdict is
//! [`worst`] of the row flags (INFO never wins). Missing or unusable data is
//! INCOMPLETE ("verify manually"), which ranks above OK, so a briefing with
//! gaps never reads GO. The reference time for METAR staleness is injected.
//!
//! The rows match Python row for row (label, value text, threshold text,
//! flag, note, order); `backend/tests/test_engine_rs_minima_differential.py`
//! proves it. Python quirks that are matched on purpose are listed in
//! `engine-rs/README.md`.

pub mod pyfmt;
pub mod taf;
pub mod thresholds;
pub mod weather;

use std::cmp::Ordering;
use std::collections::BTreeSet;

use crate::flag::{Flag, worst};
use crate::pycompat::{f0, py_max};

use pyfmt::{py_strip, py_upper};
use thresholds::{Bands, Limit, MinimaThresholds, Sanitized, cmp_int_value, cmp_value};
use weather::{MetarDecoded, Observed, TafDecoded, Timestamp};

pub const VERIFY_NOTE: &str = "verify manually";
pub const NOT_EVALUATED: &str = "not evaluated";
pub const NO_LIMIT: &str = "no limit in profile";

/// ICAO present-weather descriptors (2 letters, at most one per group).
const WX_DESCRIPTORS: [&str; 8] = ["MI", "BC", "PR", "DR", "BL", "SH", "TS", "FZ"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MinimaRow {
    pub label: String,
    pub value: String,
    pub threshold: String,
    pub flag: Flag,
    pub note: Option<String>,
}

impl MinimaRow {
    fn new(label: String, value: String, threshold: impl Into<String>, flag: Flag) -> Self {
        MinimaRow {
            label,
            value,
            threshold: threshold.into(),
            flag,
            note: None,
        }
    }

    fn with_note(mut self, note: impl Into<String>) -> Self {
        self.note = Some(note.into());
        self
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MinimaResult {
    pub rows: Vec<MinimaRow>,
    pub overall: Flag,
    pub available: bool,
    pub source: Option<String>,
}

/// A DABS area near the route (Python: a dict with optional keys).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct DabsHit {
    /// `None` = key absent (label "DABS ?").
    pub area: Option<String>,
    /// `None` = key absent ("active").
    pub summary: Option<String>,
    /// `None` = key absent (CAUTION).
    pub flag: Option<Flag>,
    pub note: Option<String>,
}

/// A relevant NOTAM (Python: a dict with optional keys).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Notam {
    pub id: Option<String>,
    pub summary: Option<String>,
    /// `None` = key absent (INFO).
    pub flag: Option<Flag>,
}

/// Everything `evaluate` reads besides the thresholds.
#[derive(Debug, Clone, Copy)]
pub struct WeatherInputs<'a> {
    pub metars: &'a [MetarDecoded],
    pub tafs: &'a [TafDecoded],
    pub dabs_hits: &'a [DabsHit],
    pub notams: &'a [Notam],
    /// Route aerodromes in order (`{"LSGL": "dep", ...}`); keys unique.
    pub roles: &'a [(String, String)],
    pub available: bool,
    pub source: Option<&'a str>,
    /// Reference time for METAR staleness; `None` disables the check.
    pub now: Option<Timestamp>,
    /// Flight window start (ETD); `None`: `now` is used, and METARs are not
    /// checked for representativeness.
    pub etd: Option<Timestamp>,
    /// Flight window end (ETA); `None`: ETD + 1 h, flagged as assumed.
    pub eta: Option<Timestamp>,
    /// A METAR observed more than this many minutes from the ETD is context
    /// only ([`taf::DEFAULT_METAR_REPRESENTATIVE_MIN`]).
    pub metar_representative_min: f64,
}

// --- helpers ------------------------------------------------------------------

/// `_band_flag` from the value's comparisons with the hard limit and the
/// optional caution limit.
fn band_flag(vs_hard: Ordering, vs_caution: Option<Ordering>, higher_is_better: bool) -> Flag {
    let worse = if higher_is_better {
        Ordering::Less
    } else {
        Ordering::Greater
    };
    if vs_hard == worse {
        Flag::Nogo
    } else if vs_caution == Some(worse) {
        Flag::Caution
    } else {
        Flag::Ok
    }
}

/// Comparison of a finite (or infinite, never NaN) value with a limit.
fn vs(value: f64, limit: Limit) -> Ordering {
    // `None` would need a NaN value, which no caller can produce.
    cmp_value(value, limit).unwrap_or(Ordering::Equal)
}

/// Python `wx_components`: decompose a present-weather group into matchable
/// components ("+TSRAGR" -> {"TSRAGR", "TS", "RA", "GR", "TSRA", "TSGR"}).
pub fn wx_components(code: &str) -> BTreeSet<String> {
    let upper = py_upper(py_strip(code));
    let mut code: &str = upper.trim_start_matches(['+', '-']);
    for prefix in ["VC", "RE"] {
        code = code.strip_prefix(prefix).unwrap_or(code);
    }
    let mut out = BTreeSet::new();
    if !code.is_empty() {
        out.insert(code.to_string());
    }
    let chars: Vec<char> = code.chars().collect();
    let head: String = chars.iter().take(2).collect();
    let (descriptor, rest) = if WX_DESCRIPTORS.contains(&head.as_str()) {
        out.insert(head.clone());
        (Some(head), chars.get(2..).unwrap_or(&[]))
    } else {
        (None, chars.as_slice())
    };
    // range(0, len - 1, 2): pairs starting at even offsets; a trailing odd
    // character is ignored.
    for pair in rest.chunks_exact(2) {
        let phen: String = pair.iter().collect();
        if let Some(d) = &descriptor {
            out.insert(format!("{d}{phen}"));
        }
        out.insert(phen);
    }
    out
}

/// Reported codes any of whose components is on the profile list.
fn phenomena_hits(present: &BTreeSet<String>, wanted: &BTreeSet<String>) -> BTreeSet<String> {
    present
        .iter()
        .filter(|code| wx_components(code).iter().any(|c| wanted.contains(c)))
        .cloned()
        .collect()
}

/// A core check whose limit is absent from the profile: never silently
/// dropped, always INCOMPLETE.
fn no_limit_row(label: String) -> MinimaRow {
    MinimaRow::new(label, NOT_EVALUATED.into(), NO_LIMIT, Flag::Incomplete).with_note(format!(
        "{VERIFY_NOTE} (the minima profile sets no limit for this check)"
    ))
}

// --- per-station rows -------------------------------------------------------------

fn visibility_row(m: &MetarDecoded, t: &MinimaThresholds, b: &Bands, icao: &str) -> MinimaRow {
    let label = format!("{icao} visibility");
    let Some(min) = t.visibility_min_km else {
        return no_limit_row(label);
    };
    let threshold = format!("≥ {} km", min.fmt_g());
    match m.visibility_km {
        Observed::Missing => {
            MinimaRow::new(label, "n/a".into(), threshold, Flag::Incomplete).with_note(VERIFY_NOTE)
        }
        Observed::Known(v) => {
            let v = v.get();
            let flag = band_flag(vs(v, min), b.visibility_caution_km.map(|c| vs(v, c)), true);
            MinimaRow::new(label, format!("{} km", pyfmt::fmt_g(v)), threshold, flag)
        }
    }
}

fn ceiling_row(m: &MetarDecoded, t: &MinimaThresholds, b: &Bands, icao: &str) -> Option<MinimaRow> {
    let label = format!("{icao} ceiling");
    let Some(ceil_min) = t.ceiling_min_ft_agl else {
        return Some(no_limit_row(label));
    };
    let threshold = format!("≥ {ceil_min} ft AGL");
    let ceiling = m.ceiling();
    let Some(lowest) = ceiling.lowest_ft_agl else {
        if !ceiling.base_unknown {
            if m.sky == weather::SkyCondition::NotReported {
                // Sky condition not stated at all: no layers is not "clear".
                return Some(
                    MinimaRow::new(label, "not reported".into(), threshold, Flag::Incomplete)
                        .with_note(VERIFY_NOTE),
                );
            }
            // No BKN/OVC/VV layer = no ceiling = good for VFR.
            return Some(MinimaRow::new(
                label,
                "no BKN/OVC".into(),
                threshold,
                Flag::Ok,
            ));
        }
        // Only base-less ceiling layers: could be lower than anything known.
        return Some(
            MinimaRow::new(label, "base unknown".into(), threshold, Flag::Incomplete)
                .with_note("Ceiling layer reported without a base height: verify manually."),
        );
    };
    let flag = band_flag(
        cmp_int_value(lowest, ceil_min),
        b.ceiling_caution_ft_agl.map(|c| cmp_int_value(lowest, c)),
        true,
    );
    let vv = if m.ceiling_is_vertical_visibility(lowest) {
        " (vertical visibility)"
    } else {
        ""
    };
    let value = format!("{lowest} ft{vv}");
    if ceiling.base_unknown && flag == Flag::Ok {
        return Some(
            MinimaRow::new(
                label,
                format!("{value}; another layer has no base"),
                threshold,
                Flag::Incomplete,
            )
            .with_note("Ceiling layer reported without a base height: verify manually."),
        );
    }
    Some(MinimaRow::new(label, value, threshold, flag))
}

/// `_wind_str`: "270°/12 kt" or "VRB/3 kt".
fn wind_str(m: &MetarDecoded, speed: f64) -> String {
    let direction = match (m.wind_variable, m.wind_dir_deg) {
        (false, Observed::Known(d)) => format!("{}°", f0(d.get())),
        _ => "VRB".to_string(),
    };
    format!("{direction}/{} kt", f0(speed))
}

fn wind_row(m: &MetarDecoded, t: &MinimaThresholds, b: &Bands, icao: &str) -> MinimaRow {
    let label = format!("{icao} wind");
    let threshold = t.wind_max_kt.map(|w| format!("≤ {w} kt"));
    match (m.wind_speed_kt, t.wind_max_kt) {
        // Missing data is reported whether or not a wind limit exists (a
        // crosswind limit alone still needs the wind).
        (Observed::Missing, _) => MinimaRow::new(
            label,
            "n/a".into(),
            threshold.unwrap_or_else(|| NO_LIMIT.to_string()),
            Flag::Incomplete,
        )
        .with_note(VERIFY_NOTE),
        (Observed::Known(_), None) => no_limit_row(label),
        (Observed::Known(s), Some(wind_max)) => {
            let s = s.get();
            let flag = band_flag(vs(s, wind_max), b.wind_caution_kt.map(|c| vs(s, c)), false);
            MinimaRow::new(label, wind_str(m, s), format!("≤ {wind_max} kt"), flag)
        }
    }
}

/// Gust spread (gust - steady wind) against the limit; `0` means "no gusts".
fn gust_row(m: &MetarDecoded, t: &MinimaThresholds, b: &Bands, icao: &str) -> Option<MinimaRow> {
    let label = format!("{icao} gust spread");
    let Some(gust_max) = t.gust_spread_max_kt else {
        return Some(no_limit_row(label));
    };
    let (Observed::Known(gust), Observed::Known(speed)) = (m.wind_gust_kt, m.wind_speed_kt) else {
        return None;
    };
    // Two finite readings: the difference is finite or ±inf, never NaN.
    let spread = gust.get() - speed.get();
    let caution = b.gust_spread_caution_kt;
    let flag = band_flag(vs(spread, gust_max), caution.map(|c| vs(spread, c)), false);
    let mut threshold = format!("≤ {gust_max} kt");
    if let Some(c) = caution {
        threshold.push_str(&format!(" (caution > {})", c.fmt_g()));
    }
    Some(MinimaRow::new(
        label,
        format!("{} kt (G{})", f0(spread), f0(gust.get())),
        threshold,
        flag,
    ))
}

/// Crosswind against the profile limit WITHOUT runway data (none in the
/// repository; spec 11 forbids inventing it). The component never exceeds
/// the total wind (gust if reported), so: worst case within the caution band
/// (or the limit) -> OK on any runway; VRB above the limit -> CAUTION;
/// otherwise INCOMPLETE ("not evaluated").
fn crosswind_row(
    m: &MetarDecoded,
    t: &MinimaThresholds,
    b: &Bands,
    icao: &str,
) -> Option<MinimaRow> {
    let Some(xw_max) = t.crosswind_max_kt else {
        return Some(no_limit_row(format!("{icao} crosswind")));
    };
    // Missing wind: the wind row carries the INCOMPLETE.
    let Observed::Known(speed) = m.wind_speed_kt else {
        return None;
    };
    let speed = speed.get();
    // `metar.wind_gust_kt or 0`: a missing or zero gust counts as 0.
    let gust = match m.wind_gust_kt {
        Observed::Known(g) if g.get() != 0.0 => Some(g.get()),
        _ => None,
    };
    let worst_case = py_max(speed, gust.unwrap_or(0.0));
    let caution = b.crosswind_caution_kt;
    let ok_bound = match caution {
        Some(c) if c.cmp_limit(xw_max) != Ordering::Greater => c,
        _ => xw_max,
    };
    let label = format!("{icao} crosswind");
    let mut threshold = format!("≤ {} kt", xw_max.fmt_g());
    if let Some(c) = caution {
        threshold.push_str(&format!(" (caution > {})", c.fmt_g()));
    }
    let gust_s = gust.map_or_else(String::new, |g| format!(" G{}", f0(g)));
    if vs(worst_case, ok_bound) != Ordering::Greater {
        return Some(MinimaRow::new(
            label,
            format!("≤ {} kt any rwy", f0(worst_case)),
            format!("≤ {} kt", xw_max.fmt_g()),
            Flag::Ok,
        ));
    }
    let variable = m.wind_variable || m.wind_dir_deg.is_missing();
    if variable && vs(worst_case, xw_max) == Ordering::Greater {
        return Some(
            MinimaRow::new(
                label,
                format!("VRB {} kt{gust_s}", f0(speed)),
                threshold,
                Flag::Caution,
            )
            .with_note(
                "Variable wind above the crosswind limit: the component on the runway in use \
                 may exceed it at any moment.",
            ),
        );
    }
    Some(
        MinimaRow::new(
            label,
            format!("not evaluated ({}{gust_s})", wind_str(m, speed)),
            threshold,
            Flag::Incomplete,
        )
        .with_note(format!(
            "Crosswind not evaluated — verify against runway in use (limit {} kt). No runway \
             data in the tool.",
            xw_max.fmt_g()
        )),
    )
}

fn phenomena_row(m: &MetarDecoded, t: &MinimaThresholds, icao: &str) -> Option<MinimaRow> {
    let present: BTreeSet<String> = m.phenomena.iter().cloned().collect();
    if present.is_empty() {
        return None;
    }
    let hit_nogo = phenomena_hits(&present, &t.phenomena_nogo);
    let hit_caution = phenomena_hits(&present, &t.phenomena_caution);
    let (flag, hits) = if !hit_nogo.is_empty() {
        (Flag::Nogo, hit_nogo)
    } else if !hit_caution.is_empty() {
        (Flag::Caution, hit_caution)
    } else {
        (Flag::Info, present)
    };
    let value = hits.into_iter().collect::<Vec<_>>().join(", ");
    Some(MinimaRow::new(
        format!("{icao} phenomena"),
        value,
        "no significant wx",
        flag,
    ))
}

/// `_fmt_age`: "45 min" / "2 h 05 min" (Python `round()`: ties to even).
fn fmt_age(minutes: f64) -> String {
    // |minutes| is bounded by the datetime range (< 5.3e9), so the cast is exact.
    let m = minutes.round_ties_even() as i64;
    if m >= 60 {
        format!("{} h {:02} min", m.div_euclid(60), m.rem_euclid(60))
    } else {
        format!("{m} min")
    }
}

fn age_problem(m: &MetarDecoded, max_age: Limit, now: Option<Timestamp>) -> Option<String> {
    let now = now?;
    let Observed::Known(observed) = m.observed else {
        return Some("observation time unknown".to_string());
    };
    let age_min = now.minutes_since(observed);
    if age_min < -10.0 {
        return Some(format!("observed {} in the future", fmt_age(-age_min)));
    }
    if vs(age_min, max_age) == Ordering::Greater {
        return Some(format!("METAR {} old (stale)", fmt_age(age_min)));
    }
    None
}

fn reports_row(
    m: &MetarDecoded,
    t: &MinimaThresholds,
    icao: &str,
    now: Option<Timestamp>,
    taf_missing: bool,
) -> Option<MinimaRow> {
    let max_age = t.metar_max_age_min;
    let mut problems = Vec::new();
    if let Some(p) = age_problem(m, max_age, now) {
        problems.push(p);
    }
    if taf_missing {
        problems.push("TAF unavailable".to_string());
    }
    if problems.is_empty() {
        return None;
    }
    Some(
        MinimaRow::new(
            format!("{icao} METAR/TAF"),
            problems.join(" · "),
            format!(
                "METAR ≤ {} min{}",
                max_age.fmt_g(),
                if taf_missing { " · TAF" } else { "" }
            ),
            Flag::Incomplete,
        )
        .with_note(VERIFY_NOTE),
    )
}

fn qnh_row(m: &MetarDecoded, icao: &str) -> Option<MinimaRow> {
    let Observed::Known(q) = m.qnh_hpa else {
        return None;
    };
    Some(MinimaRow::new(
        format!("{icao} QNH"),
        format!("{} hPa", f0(q.get())),
        "info",
        Flag::Info,
    ))
}

/// Python `_as_context`: a METAR decision row turned into context (INFO)
/// because the observation is not representative of the ETD. A missing
/// profile limit stays INCOMPLETE.
fn as_context(mut row: MinimaRow, gap: &str) -> MinimaRow {
    let no_limit = row.value == NOT_EVALUATED && row.threshold == NO_LIMIT;
    if row.flag != Flag::Info && !no_limit {
        row.flag = Flag::Info;
        row.note = Some(format!("context only: {gap}"));
    }
    row
}

/// Python `_metar_rows`: `evaluate_station`, with `context` (why the METAR
/// is not representative of the ETD) turning the decision rows into INFO.
fn metar_rows(
    metar: &MetarDecoded,
    thresholds: &MinimaThresholds,
    role: Option<&str>,
    now: Option<Timestamp>,
    taf_missing: bool,
    context: Option<&str>,
) -> Vec<MinimaRow> {
    let role = role.filter(|r| !r.is_empty());
    let icao = match role {
        Some(r) => format!("{} ({r})", metar.icao),
        None => metar.icao.clone(),
    };
    let t = thresholds;
    let b = &t.bands;

    if metar.is_empty() {
        return vec![
            MinimaRow::new(
                format!("{icao} METAR"),
                "empty report".into(),
                "—",
                Flag::Incomplete,
            )
            .with_note(VERIFY_NOTE),
        ];
    }

    let mut wind = wind_row(metar, t, b, &icao);
    let mut crosswind = role.and_then(|_| crosswind_row(metar, t, b, &icao));
    if let Some(xw) = &crosswind {
        if xw.flag == Flag::Ok && wind.flag != Flag::Incomplete {
            // Provably within limits on any runway: say so on the wind row.
            let limit: String = xw.threshold.chars().skip(2).collect();
            wind.value
                .push_str(&format!(" · xwind {} (≤ {limit})", xw.value));
            crosswind = None;
        }
    }
    let decision = [
        Some(visibility_row(metar, t, b, &icao)),
        ceiling_row(metar, t, b, &icao),
        Some(wind),
        gust_row(metar, t, b, &icao),
        crosswind,
        phenomena_row(metar, t, &icao),
    ]
    .into_iter()
    .flatten()
    .map(|row| match context {
        Some(gap) => as_context(row, gap),
        None => row,
    });
    let tail = [
        reports_row(metar, t, &icao, now, taf_missing),
        qnh_row(metar, &icao),
    ];
    decision.chain(tail.into_iter().flatten()).collect()
}

/// Python `evaluate_station`: one station's METAR against the thresholds.
///
/// `role` ("dep", "dest", "altn", ...) is appended to the label; an empty
/// role counts as none (Python tests its truthiness), and only a station
/// with a role gets the crosswind check. Row order: visibility, ceiling,
/// wind, gust spread, crosswind (own row only when not provably OK),
/// phenomena, METAR/TAF gaps, QNH.
pub fn evaluate_station(
    metar: &MetarDecoded,
    thresholds: &MinimaThresholds,
    role: Option<&str>,
    now: Option<Timestamp>,
    taf_missing: bool,
) -> Vec<MinimaRow> {
    metar_rows(metar, thresholds, role, now, taf_missing, None)
}

// --- top level ------------------------------------------------------------------

fn unavailable_result(source: Option<&str>) -> MinimaResult {
    MinimaResult {
        rows: vec![
            MinimaRow::new(
                "Weather".into(),
                "source unavailable".into(),
                "—",
                Flag::Incomplete,
            )
            .with_note("Verify METAR/TAF manually before flight."),
        ],
        overall: Flag::Incomplete,
        available: false,
        source: source.map(str::to_string),
    }
}

/// Per-briefing inputs of the station rows (Python `_Context`).
struct Context<'a> {
    now: Option<Timestamp>,
    etd: Option<Timestamp>,
    window: Option<taf::FlightWindow>,
    representative_min: f64,
    tafs: &'a [TafDecoded],
}

impl Context<'_> {
    /// `{t.icao: t for t in tafs}.get(icao)`: the last TAF per station wins.
    fn taf(&self, icao: &str) -> Option<&TafDecoded> {
        self.tafs.iter().rev().find(|t| t.icao == icao)
    }

    fn gap(&self, metar: &MetarDecoded) -> Option<String> {
        if metar.is_empty() {
            return None;
        }
        taf::etd_gap(metar, self.etd, self.representative_min)
    }
}

fn no_reports_row(icao: &str, role: &str, what: &str, note: &str) -> MinimaRow {
    MinimaRow::new(
        format!("{icao} ({role}) {what}"),
        "none issued".into(),
        "—",
        Flag::Incomplete,
    )
    .with_note(note)
}

/// Python `_route_metar_rows`: not representative of the ETD -> context
/// rows, and INCOMPLETE without a TAF covering the window.
fn route_metar_rows(
    metar: &MetarDecoded,
    t: &MinimaThresholds,
    role: &str,
    ctx: &Context<'_>,
    taf_covers: bool,
) -> Vec<MinimaRow> {
    let gap = ctx.gap(metar);
    let mut rows = metar_rows(metar, t, Some(role), ctx.now, false, gap.as_deref());
    if let Some(gap) = gap.filter(|_| !taf_covers) {
        let icao = if role.is_empty() {
            metar.icao.clone()
        } else {
            format!("{} ({role})", metar.icao)
        };
        rows.push(
            MinimaRow::new(
                format!("{icao} METAR vs ETD"),
                gap,
                format!("≤ {} from ETD", fmt_age(ctx.representative_min)),
                Flag::Incomplete,
            )
            .with_note(
                "Observation not representative of the ETD and no TAF covers the flight \
                 window: verify manually.",
            ),
        );
    }
    rows
}

/// Python `_route_station_rows`: METAR rows, then TAF rows (dep/dest/altn).
fn route_station_rows(
    icao: &str,
    role: &str,
    metar: Option<&MetarDecoded>,
    t: &MinimaThresholds,
    ctx: &Context<'_>,
) -> Vec<MinimaRow> {
    let taf = ctx.taf(icao);
    let wants_taf = taf::TAF_ROLES.contains(&role);
    if metar.is_none() && wants_taf && taf.is_none() {
        return vec![no_reports_row(
            icao,
            role,
            "METAR/TAF",
            "No METAR or TAF: use the nearest reporting station, ATIS/AFIS or webcams.",
        )];
    }
    let icao_label = if role.is_empty() {
        icao.to_string()
    } else {
        format!("{icao} ({role})")
    };
    let (taf_rows, covers) = if wants_taf {
        taf::taf_rows(taf, t, &icao_label, ctx.window.as_ref())
    } else {
        (Vec::new(), false)
    };
    let mut rows = match metar {
        None => vec![no_reports_row(
            icao,
            role,
            "METAR",
            "No METAR for this aerodrome: use the nearest reporting station, ATIS/AFIS or \
             webcams.",
        )],
        Some(m) => route_metar_rows(m, t, role, ctx, covers),
    };
    rows.extend(taf_rows);
    rows
}

fn station_rows(
    metars: &[MetarDecoded],
    t: &MinimaThresholds,
    roles: &[(String, String)],
    ctx: &Context<'_>,
) -> Vec<MinimaRow> {
    let mut rows = Vec::new();
    // `{m.icao: m for m in metars}`: the last report per station wins.
    let by_icao = |icao: &str| metars.iter().rev().find(|m| m.icao == icao);
    for (icao, role) in roles {
        rows.extend(route_station_rows(icao, role, by_icao(icao), t, ctx));
    }
    for metar in metars {
        if !roles.iter().any(|(icao, _)| *icao == metar.icao) {
            let gap = ctx.gap(metar);
            rows.extend(metar_rows(metar, t, None, ctx.now, false, gap.as_deref()));
        }
    }
    rows
}

/// Python `evaluate`: all stations (METAR and TAF over the flight window),
/// DABS and NOTAM rows.
///
/// Weather unavailable (or no METAR at all) -> one INCOMPLETE "Weather" row,
/// never a fake OK. Keys the threshold guard rejected -> a leading
/// INCOMPLETE "Minima profile" row naming them.
pub fn evaluate(input: &WeatherInputs<'_>, thresholds: &Sanitized) -> MinimaResult {
    if !input.available || input.metars.is_empty() {
        return unavailable_result(input.source);
    }
    let t = &thresholds.thresholds;
    let mut rows = Vec::new();
    if !thresholds.rejected.is_empty() {
        let mut rejected = thresholds.rejected.clone();
        rejected.sort();
        rows.push(
            MinimaRow::new(
                "Minima profile".into(),
                format!("invalid value for {}", rejected.join(", ")),
                "finite, ≥ 0",
                Flag::Incomplete,
            )
            .with_note(
                "Invalid minima ignored, so those checks were not made: fix the profile or \
                 override.",
            ),
        );
    }
    let ctx = Context {
        now: input.now,
        etd: input.etd,
        window: taf::flight_window(input.etd, input.eta, input.now),
        representative_min: input.metar_representative_min,
        tafs: input.tafs,
    };
    rows.extend(station_rows(input.metars, t, input.roles, &ctx));
    rows.extend(input.dabs_hits.iter().map(|hit| MinimaRow {
        label: format!("DABS {}", hit.area.as_deref().unwrap_or("?")),
        value: hit.summary.clone().unwrap_or_else(|| "active".to_string()),
        threshold: "clear of route".to_string(),
        flag: hit.flag.unwrap_or(Flag::Caution),
        note: hit.note.clone(),
    }));
    rows.extend(input.notams.iter().map(|n| {
        MinimaRow::new(
            py_strip(&format!("NOTAM {}", n.id.as_deref().unwrap_or(""))).to_string(),
            n.summary.clone().unwrap_or_default(),
            "review",
            n.flag.unwrap_or(Flag::Info),
        )
    }));
    let flags: Vec<Flag> = rows.iter().map(|r| r.flag).collect();
    MinimaResult {
        overall: worst(&flags),
        rows,
        available: true,
        source: input.source.map(str::to_string),
    }
}

#[cfg(test)]
#[allow(clippy::unwrap_used, clippy::indexing_slicing)]
mod tests {
    use super::thresholds::{Num, RawThresholds, RawValue};
    use super::weather::{CloudLayer, Cover, Reading, SkyCondition};
    use super::*;

    fn r(v: f64) -> Observed<Reading> {
        Observed::Known(Reading::new(v, "test").unwrap())
    }

    fn metar() -> MetarDecoded {
        MetarDecoded {
            icao: "LSGG".into(),
            raw: "LSGG 281150Z 27005KT 9999 FEW040 08/02 Q1021".into(),
            observed: Observed::Missing,
            wind_dir_deg: r(270.0),
            wind_speed_kt: r(5.0),
            wind_gust_kt: Observed::Missing,
            wind_variable: false,
            visibility_km: r(10.0),
            clouds: vec![CloudLayer {
                cover: Cover::parse("FEW"),
                base_ft_agl: Observed::Known(4000),
            }],
            sky: SkyCondition::Reported,
            phenomena: vec![],
            qnh_hpa: r(1021.0),
        }
    }

    fn student() -> Sanitized {
        let n = |i: i64| RawValue::Num(Num::Int(i));
        let list = |v: &[&str]| RawValue::StrList(v.iter().map(|s| s.to_string()).collect());
        let raw = RawThresholds::Mapping(vec![
            ("visibility_min_km".into(), n(10)),
            ("ceiling_min_ft_agl".into(), n(1500)),
            ("wind_max_kt".into(), n(20)),
            ("crosswind_max_kt".into(), n(12)),
            ("gust_spread_max_kt".into(), n(10)),
            ("phenomena_nogo".into(), list(&["TS", "FZFG"])),
            ("phenomena_caution".into(), list(&["BR", "RA"])),
            (
                "bands".into(),
                RawValue::Map(vec![
                    ("ceiling_caution_ft_agl".into(), n(2500)),
                    ("wind_caution_kt".into(), n(15)),
                    ("crosswind_caution_kt".into(), n(8)),
                ]),
            ),
        ]);
        MinimaThresholds::from_raw(&raw)
    }

    #[test]
    fn components_like_python() {
        let set = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<BTreeSet<_>>();
        assert_eq!(
            wx_components("+TSRAGR"),
            set(&["TSRAGR", "TS", "RA", "GR", "TSRA", "TSGR"])
        );
        assert_eq!(wx_components(" -fzfg "), set(&["FZFG", "FZ", "FG"]));
        assert_eq!(wx_components("VCSH"), set(&["SH"]));
        assert_eq!(wx_components("RAB"), set(&["RAB", "RA"]));
        assert_eq!(wx_components("+-"), BTreeSet::new());
    }

    #[test]
    fn good_day_reads_ok_with_merged_crosswind() {
        let s = student();
        let rows = evaluate_station(&metar(), &s.thresholds, Some("dep"), None, false);
        let labels: Vec<_> = rows.iter().map(|r| r.label.as_str()).collect();
        assert_eq!(
            labels,
            [
                "LSGG (dep) visibility",
                "LSGG (dep) ceiling",
                "LSGG (dep) wind",
                "LSGG (dep) QNH"
            ]
        );
        assert_eq!(rows[2].value, "270°/5 kt · xwind ≤ 5 kt any rwy (≤ 12 kt)");
        assert_eq!(rows[1].value, "no BKN/OVC");
        assert!(rows.iter().all(|r| matches!(r.flag, Flag::Ok | Flag::Info)));
    }

    #[test]
    fn missing_data_is_never_ok() {
        let s = student();
        let mut m = metar();
        m.visibility_km = Observed::Missing;
        m.clouds.clear();
        m.sky = SkyCondition::NotReported;
        m.wind_speed_kt = Observed::Missing;
        let rows = evaluate_station(&m, &s.thresholds, Some("dep"), None, true);
        for label in ["visibility", "ceiling", "wind", "METAR/TAF"] {
            let row = rows.iter().find(|r| r.label.ends_with(label)).unwrap();
            assert_eq!(row.flag, Flag::Incomplete, "{label}");
        }
    }

    #[test]
    fn unavailable_and_rejected_rows() {
        let s = student();
        let inputs = WeatherInputs {
            metars: &[],
            tafs: &[],
            dabs_hits: &[],
            notams: &[],
            roles: &[],
            available: true,
            source: Some("x"),
            now: None,
            etd: None,
            eta: None,
            metar_representative_min: taf::DEFAULT_METAR_REPRESENTATIVE_MIN,
        };
        let res = evaluate(&inputs, &s);
        assert_eq!(res.overall, Flag::Incomplete);
        assert!(!res.available);

        let raw = RawThresholds::Mapping(vec![
            ("wind_max_kt".into(), RawValue::Num(Num::Float(f64::NAN))),
            ("ceiling_min_ft_agl".into(), RawValue::Num(Num::Int(-1))),
            ("a_key".into(), RawValue::Num(Num::Int(-1))),
        ]);
        let bad = MinimaThresholds::from_raw(&raw);
        let metars = [metar()];
        let res = evaluate(
            &WeatherInputs {
                metars: &metars,
                ..inputs
            },
            &bad,
        );
        assert_eq!(
            res.rows[0].value,
            "invalid value for ceiling_min_ft_agl, wind_max_kt"
        );
        assert_eq!(res.overall, Flag::Incomplete);
    }

    fn at(hours: i64) -> Timestamp {
        // 2026-11-28 00:00Z + hours
        Timestamp::from_fields(2026, 11, 28, 0, 0, 0, 0, Some(0))
            .unwrap()
            .plus_minutes(hours * 60)
    }

    fn group(kind: &str, from: i64, to: i64, wx: MetarDecoded) -> weather::TafGroup {
        weather::TafGroup {
            kind: weather::TafKind::parse(kind),
            label: String::new(),
            valid_from: Some(at(from)),
            valid_to: Some(at(to)),
            wx,
            phenomena_reported: true,
        }
    }

    fn inputs<'a>(
        metars: &'a [MetarDecoded],
        tafs: &'a [TafDecoded],
        roles: &'a [(String, String)],
        etd: i64,
    ) -> WeatherInputs<'a> {
        WeatherInputs {
            metars,
            tafs,
            dabs_hits: &[],
            notams: &[],
            roles,
            available: true,
            source: None,
            now: Some(at(12)),
            etd: Some(at(etd)),
            eta: Some(at(etd + 1)),
            metar_representative_min: taf::DEFAULT_METAR_REPRESENTATIVE_MIN,
        }
    }

    #[test]
    fn tempo_thunderstorm_is_caution_not_ok() {
        let s = student();
        let mut storm = metar();
        storm.phenomena = vec!["TSRA".into()];
        storm.visibility_km = r(1.5);
        let tafs = [TafDecoded {
            icao: "LSGG".into(),
            valid_from: Some(at(6)),
            valid_to: Some(at(36)),
            groups: vec![group("BASE", 6, 36, metar()), group("TEMPO", 12, 16, storm)],
        }];
        let roles = [("LSGG".to_string(), "dest".to_string())];
        let metars = [metar()];
        let res = evaluate(&inputs(&metars, &tafs, &roles, 12), &s);
        let row = res
            .rows
            .iter()
            .find(|r| r.label.contains("TAF TEMPO"))
            .unwrap();
        assert_eq!(row.flag, Flag::Caution);
        assert_eq!(row.note.as_deref(), Some(taf::TEMPORARY_NOTE));
        assert_eq!(res.overall, Flag::Caution);
    }

    #[test]
    fn far_etd_metar_is_context_and_missing_taf_incomplete() {
        let s = student();
        let roles = [("LSGG".to_string(), "dest".to_string())];
        let mut m = metar();
        m.observed = Observed::Known(at(12));
        let metars = [m];
        let res = evaluate(&inputs(&metars, &[], &roles, 36), &s);
        let vis = res
            .rows
            .iter()
            .find(|r| r.label.ends_with("visibility"))
            .unwrap();
        assert_eq!(vis.flag, Flag::Info);
        let gap = res
            .rows
            .iter()
            .find(|r| r.label.ends_with("METAR vs ETD"))
            .unwrap();
        assert_eq!(gap.value, "observed 24 h 00 min before ETD");
        assert_eq!(res.overall, Flag::Incomplete);
    }

    #[test]
    fn timestamps_format_and_shift() {
        assert_eq!(at(13).fmt_ddhhmm_z(), "281300Z");
        assert_eq!(at(24).fmt_ddhhmm_z(), "290000Z");
        let plus2 = Timestamp::from_fields(2026, 12, 1, 1, 30, 0, 0, Some(7_200_000_000));
        assert_eq!(plus2.unwrap().fmt_ddhhmm_z(), "302330Z");
        let w = taf::flight_window(Some(at(12)), None, None).unwrap();
        assert!(w.eta_assumed);
        assert_eq!(w.end, at(13));
    }
}
