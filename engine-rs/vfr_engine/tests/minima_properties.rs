//! Property tests for the minima port: no panic on any input, missing data
//! never reads OK, invalid limits are always reported, and the overall flag
//! is `worst()` of the rows.

#![allow(
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::indexing_slicing,
    clippy::panic
)]

use proptest::prelude::*;
use vfr_engine::minima::taf::DEFAULT_METAR_REPRESENTATIVE_MIN;
use vfr_engine::minima::thresholds::{MinimaThresholds, Num, RawThresholds, RawValue};
use vfr_engine::minima::weather::{
    CloudLayer, Cover, MetarDecoded, Observed, Reading, SkyCondition, TafDecoded, TafGroup,
    TafKind, Timestamp,
};
use vfr_engine::minima::{WeatherInputs, evaluate, evaluate_station, wx_components};
use vfr_engine::{Flag, worst};

fn config() -> ProptestConfig {
    ProptestConfig {
        cases: 500,
        failure_persistence: None,
        ..ProptestConfig::default()
    }
}

fn reading() -> impl Strategy<Value = Observed<Reading>> {
    prop_oneof![
        Just(Observed::Missing),
        (-1e3..1e3f64).prop_map(|v| Observed::Known(Reading::new(v, "t").unwrap())),
        any::<f64>().prop_map(|v| Observed::from_option(Reading::new(v, "t").ok())),
    ]
}

fn num() -> impl Strategy<Value = RawValue> {
    prop_oneof![
        any::<i64>().prop_map(|i| RawValue::Num(Num::Int(i))),
        (-10i64..40).prop_map(|i| RawValue::Num(Num::Int(i))),
        any::<f64>().prop_map(|f| RawValue::Num(Num::Float(f))),
        Just(RawValue::Null),
    ]
}

fn metar() -> impl Strategy<Value = MetarDecoded> {
    let cloud = (
        prop::sample::select(vec!["FEW", "BKN", "OVC", "OVX", "VV", "x"]),
        prop::option::of(any::<i64>()),
    )
        .prop_map(|(c, b)| CloudLayer {
            cover: Cover::parse(c),
            base_ft_agl: Observed::from_option(b),
        });
    (
        (reading(), reading(), reading(), reading(), reading()),
        any::<bool>(),
        prop::collection::vec(cloud, 0..4),
        prop::sample::select(vec![
            SkyCondition::Reported,
            SkyCondition::NotReported,
            SkyCondition::Unspecified,
        ]),
        prop::collection::vec(".{0,6}", 0..3),
        prop::option::of(-1_000_000_000_000i64..1_000_000_000_000),
        ".{0,3}",
    )
        .prop_map(
            |((dir, speed, gust, vis, qnh), vrb, clouds, sky, phen, obs, raw)| MetarDecoded {
                icao: "LSGG".into(),
                raw,
                observed: Observed::from_option(
                    obs.map(|m| Timestamp::aware(63_900_000_000_000_000 + m * 60, 0)),
                ),
                wind_dir_deg: dir,
                wind_speed_kt: speed,
                wind_gust_kt: gust,
                wind_variable: vrb,
                visibility_km: vis,
                clouds,
                sky,
                phenomena: phen,
                qnh_hpa: qnh,
            },
        )
}

const T0: i64 = 63_900_000_000_000_000;

fn at(minutes: i64) -> Timestamp {
    Timestamp::aware(T0 + minutes * 60_000_000, 0)
}

/// A TAF group of any kind with conditions from `metar()`, around T0.
fn taf_group() -> impl Strategy<Value = TafGroup> {
    (
        prop::sample::select(vec!["BASE", "FM", "BECMG", "TEMPO", "PROB", "XX"]),
        metar(),
        prop::option::of(-600i64..600),
        0i64..900,
        any::<bool>(),
    )
        .prop_map(|(kind, wx, start, len, wx_reported)| TafGroup {
            kind: TafKind::parse(kind),
            label: String::new(),
            valid_from: start.map(at),
            valid_to: start.map(|s| at(s + len)),
            wx,
            phenomena_reported: wx_reported,
        })
}

fn taf() -> impl Strategy<Value = TafDecoded> {
    (
        prop::collection::vec(taf_group(), 0..5),
        prop::option::of(-600i64..0),
        prop::option::of(0i64..900),
    )
        .prop_map(|(groups, from, to)| TafDecoded {
            icao: "LSGG".into(),
            valid_from: from.map(at),
            valid_to: to.map(at),
            groups,
        })
}

fn raw_thresholds() -> impl Strategy<Value = RawThresholds> {
    (
        prop::collection::vec(num(), 6),
        prop::collection::vec(num(), 4),
    )
        .prop_map(|(top, bands)| {
            let keys = [
                "visibility_min_km",
                "ceiling_min_ft_agl",
                "wind_max_kt",
                "crosswind_max_kt",
                "gust_spread_max_kt",
                "foo",
            ];
            let bkeys = [
                "visibility_caution_km",
                "ceiling_caution_ft_agl",
                "wind_caution_kt",
                "crosswind_caution_kt",
            ];
            let mut entries: Vec<(String, RawValue)> = keys
                .iter()
                .zip(top)
                .map(|(k, v)| (k.to_string(), v))
                .collect();
            entries.push((
                "bands".into(),
                RawValue::Map(
                    bkeys
                        .iter()
                        .zip(bands)
                        .map(|(k, v)| (k.to_string(), v))
                        .collect(),
                ),
            ));
            RawThresholds::Mapping(entries)
        })
}

proptest! {
    #![proptest_config(config())]

    #[test]
    fn evaluate_never_panics_and_overall_is_worst(
        metars in prop::collection::vec(metar(), 0..3),
        raw in raw_thresholds(),
        now in prop::option::of(-1_000_000_000_000i64..1_000_000_000_000),
        tafs in prop::collection::vec(taf(), 0..2),
        etd in prop::option::of(-300i64..300),
        eta in prop::option::of(-300i64..900),
    ) {
        let s = MinimaThresholds::from_raw(&raw);
        let roles = vec![("LSGG".to_string(), "dep".to_string()), ("LSGL".into(), "dest".into())];
        let res = evaluate(
            &WeatherInputs {
                metars: &metars,
                tafs: &tafs,
                dabs_hits: &[],
                notams: &[],
                roles: &roles,
                available: true,
                source: None,
                now: now.map(|m| Timestamp::naive(63_900_000_000_000_000 + m * 60)),
                etd: etd.map(at),
                eta: eta.map(at),
                metar_representative_min: DEFAULT_METAR_REPRESENTATIVE_MIN,
            },
            &s,
        );
        let flags: Vec<Flag> = res.rows.iter().map(|r| r.flag).collect();
        prop_assert_eq!(res.overall, worst(&flags));
        if metars.is_empty() {
            prop_assert_eq!(res.overall, Flag::Incomplete);
        }
        // An invalid limit is always reported (when weather is evaluated at all).
        if !s.rejected.is_empty() && !metars.is_empty() {
            prop_assert_eq!(&res.rows[0].label, "Minima profile");
            prop_assert!(res.overall >= Flag::Incomplete);
        }
        // LSGL never has a METAR here: its row keeps the verdict above OK.
        prop_assert!(res.overall >= Flag::Incomplete);
        for r in &res.rows {
            // A temporary/probable group is never NOGO, at most CAUTION.
            if r.label.contains(" TAF TEMPO") || r.label.contains(" TAF PROB") {
                prop_assert!(r.flag <= Flag::Caution, "{:?}", r);
            }
            // TAF gaps are INCOMPLETE, never INFO.
            if r.label.ends_with(" TAF") {
                prop_assert!(r.flag != Flag::Info, "{:?}", r);
            }
        }
    }

    #[test]
    fn missing_visibility_or_wind_is_never_ok(m in metar(), raw in raw_thresholds()) {
        let s = MinimaThresholds::from_raw(&raw);
        let rows = evaluate_station(&m, &s.thresholds, Some("dep"), None, false);
        for r in &rows {
            if r.value == "n/a" || r.value == "not reported" || r.value.starts_with("base unknown") {
                prop_assert_eq!(r.flag, Flag::Incomplete, "{:?}", r);
            }
            if r.label.ends_with("visibility") && m.visibility_km.is_missing() {
                prop_assert_eq!(r.flag, Flag::Incomplete);
            }
        }
    }

    #[test]
    fn wx_components_never_panics(code in ".{0,12}") {
        let parts = wx_components(&code);
        prop_assert!(parts.iter().all(|p| !p.is_empty()));
    }
}
