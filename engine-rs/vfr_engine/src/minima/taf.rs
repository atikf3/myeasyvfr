//! Flight window, METAR representativeness and TAF evaluation. Python
//! reference: the "flight window and TAF" part of
//! `backend/app/engine/minima.py`.
//!
//! The forecast is judged over the flight window ETD -> ETA, not "now":
//! - prevailing forecast (BASE, FM and the state after each BECMG): the same
//!   flags as a METAR (below minima = NOGO);
//! - TEMPO / PROB30 / PROB40 (incl. PROB TEMPO): NOGO conditions are flagged
//!   CAUTION (never lower);
//! - during a BECMG both the old and the new state are evaluated;
//! - a TAF missing, undecoded or not covering the window, or an unknown
//!   window: INCOMPLETE, never INFO.
//!
//! A period `[from, to)` is relevant when `from <= ETA` and `to > ETD`.

use std::collections::BTreeSet;

use crate::flag::{Flag, worst};
use crate::pycompat::{f0, py_max};

use super::pyfmt;
use super::thresholds::{Bands, MinimaThresholds, cmp_int_value};
use super::weather::{MetarDecoded, Observed, SkyCondition, TafDecoded, TafGroup, Timestamp};
use super::{MinimaRow, VERIFY_NOTE, band_flag, fmt_age, phenomena_hits, vs, wind_str};

/// Flight window when the ETA is unknown: ETD + 1 h.
pub const DEFAULT_WINDOW_MIN: i64 = 60;
/// A METAR observed more than this from the ETD does not represent it.
pub const DEFAULT_METAR_REPRESENTATIVE_MIN: f64 = 120.0;
/// Route roles whose TAF is required and evaluated.
pub const TAF_ROLES: [&str; 3] = ["dep", "dest", "altn"];
pub const TEMPORARY_NOTE: &str = "Temporary/probable (TEMPO/PROB) conditions below minima: CAUTION, not NOGO. Plan an \
     alternative.";
pub const ETA_ASSUMED_NOTE: &str = "ETA unknown: window = ETD + 1 h";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FlightWindow {
    pub start: Timestamp,
    pub end: Timestamp,
    pub eta_assumed: bool,
}

impl FlightWindow {
    fn text(&self) -> String {
        format!("{}–{}", self.start.fmt_ddhhmm_z(), self.end.fmt_ddhhmm_z())
    }
}

/// Python `flight_window`: ETD (else `now`) -> ETA; ETA unknown or before
/// ETD: ETD + 1 h, flagged as assumed. Neither ETD nor `now`: `None`.
pub fn flight_window(
    etd: Option<Timestamp>,
    eta: Option<Timestamp>,
    now: Option<Timestamp>,
) -> Option<FlightWindow> {
    let start = etd.or(now)?;
    match eta {
        Some(end) if end.minutes_since(start) >= 0.0 => Some(FlightWindow {
            start,
            end,
            eta_assumed: false,
        }),
        _ => Some(FlightWindow {
            start,
            end: start.plus_minutes(DEFAULT_WINDOW_MIN),
            eta_assumed: true,
        }),
    }
}

/// Python `_etd_gap`: why the METAR is not representative of the ETD, or
/// `None` (also when the observation time is unknown).
pub fn etd_gap(m: &MetarDecoded, etd: Option<Timestamp>, limit: f64) -> Option<String> {
    let etd = etd?;
    let Observed::Known(observed) = m.observed else {
        return None;
    };
    let gap = etd.minutes_since(observed);
    if gap.abs() <= limit {
        return None;
    }
    let side = if gap > 0.0 { "before" } else { "after" };
    Some(format!("observed {} {side} ETD", fmt_age(gap.abs())))
}

/// One element check of a forecast period.
struct Part {
    flag: Flag,
    value: String,
    threshold: String,
}

fn part(flag: Flag, value: impl Into<String>, threshold: &str) -> Option<Part> {
    Some(Part {
        flag,
        value: value.into(),
        threshold: threshold.to_string(),
    })
}

fn vis_part(c: &MetarDecoded, t: &MinimaThresholds, b: &Bands, full: bool) -> Option<Part> {
    let min = t.visibility_min_km?;
    let threshold = format!("vis ≥ {} km", min.fmt_g());
    match c.visibility_km {
        Observed::Missing if full => part(Flag::Incomplete, "vis n/a", &threshold),
        Observed::Missing => None,
        Observed::Known(v) => {
            let v = v.get();
            let flag = band_flag(vs(v, min), b.visibility_caution_km.map(|c| vs(v, c)), true);
            part(flag, format!("vis {} km", pyfmt::fmt_g(v)), &threshold)
        }
    }
}

fn ceiling_part(c: &MetarDecoded, t: &MinimaThresholds, b: &Bands, full: bool) -> Option<Part> {
    let ceil_min = t.ceiling_min_ft_agl?;
    let threshold = format!("ceiling ≥ {ceil_min} ft AGL");
    if c.clouds.is_empty() && c.sky != SkyCondition::Reported {
        // Sky not stated: unchanged in a change group, unknown in BASE/FM.
        return if full {
            part(Flag::Incomplete, "sky n/a", &threshold)
        } else {
            None
        };
    }
    let ceiling = c.ceiling();
    let Some(lowest) = ceiling.lowest_ft_agl else {
        return if ceiling.base_unknown {
            part(Flag::Incomplete, "ceiling base unknown", &threshold)
        } else {
            part(Flag::Ok, "no BKN/OVC", &threshold)
        };
    };
    let flag = band_flag(
        cmp_int_value(lowest, ceil_min),
        b.ceiling_caution_ft_agl.map(|c| cmp_int_value(lowest, c)),
        true,
    );
    if ceiling.base_unknown && flag == Flag::Ok {
        return part(
            Flag::Incomplete,
            format!("ceiling {lowest} ft; another layer has no base"),
            &threshold,
        );
    }
    part(flag, format!("ceiling {lowest} ft"), &threshold)
}

fn wind_part(c: &MetarDecoded, t: &MinimaThresholds, b: &Bands, full: bool) -> Option<Part> {
    let wind_max = t.wind_max_kt?;
    let threshold = format!("wind ≤ {wind_max} kt");
    match c.wind_speed_kt {
        Observed::Missing if full => part(Flag::Incomplete, "wind n/a", &threshold),
        Observed::Missing => None,
        Observed::Known(s) => {
            let s = s.get();
            let flag = band_flag(vs(s, wind_max), b.wind_caution_kt.map(|c| vs(s, c)), false);
            part(flag, format!("wind {}", wind_str(c, s)), &threshold)
        }
    }
}

fn gust_part(c: &MetarDecoded, t: &MinimaThresholds, b: &Bands) -> Option<Part> {
    let gust_max = t.gust_spread_max_kt?;
    let (Observed::Known(gust), Observed::Known(speed)) = (c.wind_gust_kt, c.wind_speed_kt) else {
        return None;
    };
    let spread = gust.get() - speed.get();
    let flag = band_flag(
        vs(spread, gust_max),
        b.gust_spread_caution_kt.map(|c| vs(spread, c)),
        false,
    );
    part(
        flag,
        format!("gust spread {} kt (G{})", f0(spread), f0(gust.get())),
        &format!("gust spread ≤ {gust_max} kt"),
    )
}

/// The METAR crosswind rule (no runway data in the tool).
fn xwind_part(c: &MetarDecoded, t: &MinimaThresholds, b: &Bands) -> Option<Part> {
    let xw_max = t.crosswind_max_kt?;
    let Observed::Known(speed) = c.wind_speed_kt else {
        return None;
    };
    let speed = speed.get();
    // `gust or 0`
    let gust = match c.wind_gust_kt {
        Observed::Known(g) if g.get() != 0.0 => g.get(),
        _ => 0.0,
    };
    let worst_case = py_max(speed, gust);
    let ok_bound = match b.crosswind_caution_kt {
        Some(caution) if caution.cmp_limit(xw_max) != std::cmp::Ordering::Greater => caution,
        _ => xw_max,
    };
    let threshold = format!("xwind ≤ {} kt", xw_max.fmt_g());
    if vs(worst_case, ok_bound) != std::cmp::Ordering::Greater {
        return None;
    }
    let variable = c.wind_variable || c.wind_dir_deg.is_missing();
    if variable && vs(worst_case, xw_max) == std::cmp::Ordering::Greater {
        return part(
            Flag::Caution,
            format!("xwind VRB {} kt", f0(worst_case)),
            &threshold,
        );
    }
    part(
        Flag::Incomplete,
        format!(
            "xwind not evaluated ({}{})",
            wind_str(c, speed),
            if gust != 0.0 {
                format!(" G{}", f0(gust))
            } else {
                String::new()
            }
        ),
        &threshold,
    )
}

fn wx_part(c: &MetarDecoded, t: &MinimaThresholds) -> Option<Part> {
    let present: BTreeSet<String> = c.phenomena.iter().cloned().collect();
    let hit_nogo = phenomena_hits(&present, &t.phenomena_nogo);
    let hit_caution = phenomena_hits(&present, &t.phenomena_caution);
    let (flag, hits) = if !hit_nogo.is_empty() {
        (Flag::Nogo, hit_nogo)
    } else if !hit_caution.is_empty() {
        (Flag::Caution, hit_caution)
    } else {
        return None;
    };
    let codes = hits.into_iter().collect::<Vec<_>>().join(", ");
    part(flag, format!("wx {codes}"), "no significant wx")
}

/// The failing element checks of one period, in METAR row order.
fn period_parts(c: &MetarDecoded, t: &MinimaThresholds, full: bool) -> Vec<Part> {
    let b = &t.bands;
    [
        vis_part(c, t, b, full),
        ceiling_part(c, t, b, full),
        wind_part(c, t, b, full),
        gust_part(c, t, b),
        xwind_part(c, t, b),
        wx_part(c, t),
    ]
    .into_iter()
    .flatten()
    .filter(|p| p.flag != Flag::Ok)
    .collect()
}

struct Period {
    label: String,
    cond: TafGroup,
    start: Timestamp,
    end: Timestamp,
    temporary: bool,
}

impl Period {
    fn overlaps(&self, w: &FlightWindow) -> bool {
        w.end.minutes_since(self.start) >= 0.0 && self.end.minutes_since(w.start) > 0.0
    }
}

/// Python `_merge_becmg`: the prevailing state once a BECMG has happened.
fn merge_becmg(state: &TafGroup, change: &TafGroup) -> TafGroup {
    let mut out = state.clone();
    let (to, from) = (&mut out.wx, &change.wx);
    if !from.wind_speed_kt.is_missing() {
        to.wind_dir_deg = from.wind_dir_deg;
        to.wind_speed_kt = from.wind_speed_kt;
        to.wind_gust_kt = from.wind_gust_kt;
        to.wind_variable = from.wind_variable;
    }
    if !from.visibility_km.is_missing() {
        to.visibility_km = from.visibility_km;
    }
    if !from.clouds.is_empty() || from.sky == SkyCondition::Reported {
        to.clouds = from.clouds.clone();
        to.sky = SkyCondition::Reported;
    }
    if !from.phenomena.is_empty() || change.phenomena_reported {
        to.phenomena = from.phenomena.clone();
        out.phenomena_reported = true;
    }
    out
}

fn earlier(a: Timestamp, b: Timestamp) -> Timestamp {
    if b.minutes_since(a) >= 0.0 { a } else { b }
}

/// Prevailing states of one BASE/FM segment, BECMG by BECMG (TAF order).
fn segment_periods(seg: &TafGroup, groups: &[TafGroup]) -> Vec<Period> {
    let (Some(seg_from), Some(seg_to)) = (seg.valid_from, seg.valid_to) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    let (mut state, mut start, mut label) = (seg.clone(), seg_from, seg.display_label());
    for b in groups {
        let (Some(b_from), Some(b_to)) = (b.valid_from, b.valid_to) else {
            continue;
        };
        if b.kind != super::weather::TafKind::Becmg
            || b_from.minutes_since(seg_from) < 0.0
            || seg_to.minutes_since(b_from) <= 0.0
        {
            continue;
        }
        // The old state can last until the transition ends.
        let next = merge_becmg(&state, b);
        out.push(Period {
            label,
            cond: state,
            start,
            end: earlier(b_to, seg_to),
            temporary: false,
        });
        (state, start, label) = (next, b_from, b.display_label());
    }
    out.push(Period {
        label,
        cond: state,
        start,
        end: seg_to,
        temporary: false,
    });
    out
}

/// Prevailing states first (BASE/FM with their BECMGs), then TEMPO/PROB.
fn taf_periods(groups: &[TafGroup]) -> Vec<Period> {
    let mut out: Vec<Period> = groups
        .iter()
        .filter(|g| g.kind.is_segment())
        .flat_map(|seg| segment_periods(seg, groups))
        .collect();
    for g in groups.iter().filter(|g| g.kind.is_temporary()) {
        if let (Some(start), Some(end)) = (g.valid_from, g.valid_to) {
            out.push(Period {
                label: g.display_label(),
                cond: g.clone(),
                start,
                end,
                temporary: true,
            });
        }
    }
    out
}

/// Python `_taf_decoded`.
fn taf_decoded(taf: &TafDecoded) -> bool {
    taf.valid_from.is_some()
        && taf.valid_to.is_some()
        && taf.groups.iter().any(|g| g.kind.is_segment())
        && taf.groups.iter().all(|g| {
            !matches!(g.kind, super::weather::TafKind::Other(_))
                && g.valid_from.is_some()
                && g.valid_to.is_some()
        })
}

fn period_row(p: &Period, t: &MinimaThresholds, label: &str) -> Option<MinimaRow> {
    let parts = period_parts(&p.cond.wx, t, !p.temporary);
    if parts.is_empty() {
        return None;
    }
    let flags: Vec<Flag> = parts.iter().map(|p| p.flag).collect();
    let mut flag = worst(&flags);
    let mut note = (flag == Flag::Incomplete).then_some(VERIFY_NOTE);
    if p.temporary && flag == Flag::Nogo {
        flag = Flag::Caution;
        note = Some(TEMPORARY_NOTE);
    }
    let join = |f: fn(&Part) -> &str| parts.iter().map(f).collect::<Vec<_>>().join("; ");
    Some(MinimaRow {
        label: format!("{label} {}", p.label),
        value: join(|p| &p.value),
        threshold: join(|p| &p.threshold),
        flag,
        note: note.map(str::to_string),
    })
}

fn with_window_note(mut row: MinimaRow, w: &FlightWindow) -> MinimaRow {
    if w.eta_assumed {
        row.note = Some(match row.note {
            Some(n) => format!("{n} · {ETA_ASSUMED_NOTE}"),
            None => ETA_ASSUMED_NOTE.to_string(),
        });
    }
    row
}

fn taf_window_rows(
    taf: &TafDecoded,
    t: &MinimaThresholds,
    label: &str,
    w: &FlightWindow,
) -> (Vec<MinimaRow>, bool) {
    let (Some(valid_from), Some(valid_to)) = (taf.valid_from, taf.valid_to) else {
        return (Vec::new(), false);
    };
    let covers = w.start.minutes_since(valid_from) >= 0.0 && valid_to.minutes_since(w.end) >= 0.0;
    let mut rows = Vec::new();
    if !covers {
        rows.push(
            MinimaRow::new(
                label.to_string(),
                format!(
                    "valid {}–{}",
                    valid_from.fmt_ddhhmm_z(),
                    valid_to.fmt_ddhhmm_z()
                ),
                format!("covers {}", w.text()),
                Flag::Incomplete,
            )
            .with_note("TAF does not cover the whole flight window: verify manually."),
        );
    }
    let periods: Vec<Period> = taf_periods(&taf.groups)
        .into_iter()
        .filter(|p| p.overlaps(w))
        .collect();
    rows.extend(periods.iter().filter_map(|p| period_row(p, t, label)));
    if rows.is_empty() {
        rows.push(MinimaRow::new(
            label.to_string(),
            "within minima".to_string(),
            w.text(),
            Flag::Ok,
        ));
    }
    let rows = rows.into_iter().map(|r| with_window_note(r, w)).collect();
    (rows, covers)
}

/// Python `_taf_rows`: TAF rows for one route aerodrome, and whether the TAF
/// covers the whole window.
pub fn taf_rows(
    taf: Option<&TafDecoded>,
    t: &MinimaThresholds,
    icao_label: &str,
    window: Option<&FlightWindow>,
) -> (Vec<MinimaRow>, bool) {
    let label = format!("{icao_label} TAF");
    let incomplete = |value: &str, note: &str| {
        (
            vec![
                MinimaRow::new(
                    label.clone(),
                    value.to_string(),
                    "TAF over ETD–ETA",
                    Flag::Incomplete,
                )
                .with_note(note),
            ],
            false,
        )
    };
    let Some(taf) = taf else {
        return incomplete("none issued", VERIFY_NOTE);
    };
    let Some(window) = window else {
        return incomplete("flight window unknown", VERIFY_NOTE);
    };
    if !taf_decoded(taf) {
        return incomplete("not decoded", "TAF could not be decoded: read the raw TAF.");
    }
    taf_window_rows(taf, t, &label, window)
}
