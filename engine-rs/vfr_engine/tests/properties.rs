//! Property tests: the same invariants as
//! `backend/tests/test_properties_engine.py`, on the Rust engine.

#![allow(
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::indexing_slicing,
    clippy::panic
)]

use std::collections::BTreeMap;

use proptest::prelude::*;
use vfr_engine::Flag;
use vfr_engine::fuel::{FuelInputs, FuelRowKind, compute_fuel, hours_to_hhmm};
use vfr_engine::navlog::{Leg, LegOutcome, RouteTotals, compute_leg_raw, compute_navlog};
use vfr_engine::performance::PerfTable;
use vfr_engine::units::{FuelDensity, Hours, Kilograms, Pounds, UsGallons};
use vfr_engine::weight_balance::{
    Aircraft, CgEnvelope, Station, compute_weight_balance, point_in_polygon,
};

fn config() -> ProptestConfig {
    ProptestConfig {
        cases: 500,
        failure_persistence: None,
        ..ProptestConfig::default()
    }
}

fn unit(deg: f64) -> (f64, f64) {
    let r = deg.to_radians();
    (r.cos(), r.sin())
}

fn close(a: f64, b: f64, tol: f64) -> bool {
    (a - b).abs() <= tol
}

// --- nav log -------------------------------------------------------------------

proptest! {
    #![proptest_config(config())]

    #[test]
    fn navlog_leg_finite_or_infeasible(
        tc in 0.0..=360.0f64, d in 0.01..=2000.0f64, v in 1.0..=400.0f64,
        wd in 0.0..=360.0f64, ws in 0.0..=400.0f64, mv in -180.0..=180.0f64, b in 0.1..=50.0f64,
    ) {
        match compute_leg_raw(tc, d, v, wd, ws, mv, b) {
            LegOutcome::Infeasible { reason } => {
                prop_assert!(!reason.to_string().is_empty());
                let xw = (ws * (wd - tc).to_radians().sin()).abs();
                let hw = ws * (wd - tc).to_radians().cos();
                prop_assert!(xw > v * (1.0 - 1e-9) || hw >= (v * v - xw * xw).max(0.0).sqrt() - 1e-6);
            }
            LegOutcome::Feasible(f) => {
                let th = f.true_heading.get();
                prop_assert!((0.0..360.0).contains(&th));
                prop_assert!((0.0..360.0).contains(&f.mag_heading.get()));
                prop_assert!((-90.0..=90.0).contains(&f.wca.get()));
                let gs = f.ground_speed.get();
                prop_assert!(gs > 0.0 && gs <= v + ws + 1e-9);
                prop_assert!(f.ete.get() > 0.0 && f.fuel.get() >= 0.0);
                // Air vector + wind vector (blowing towards wd+180) == ground vector.
                let (hn, he) = unit(th);
                let (wn, we) = unit(wd);
                let (gn, ge) = unit(tc);
                let tol = 1e-6 * (v + ws + 1.0);
                prop_assert!(close(v * hn - ws * wn, gs * gn, tol));
                prop_assert!(close(v * he - ws * we, gs * ge, tol));
            }
        }
    }

    #[test]
    fn navlog_totals_finite_or_none(
        courses in prop::collection::vec(0.0..=360.0f64, 1..=6),
        v in 1.0..=400.0f64, wd in 0.0..=360.0f64, ws in 0.0..=400.0f64, b in 0.1..=50.0f64,
    ) {
        let legs: Vec<Leg> = courses.iter().map(|c| Leg::new("A", "B", *c, 10.0).unwrap()).collect();
        let nav = compute_navlog(legs, v, wd, ws, 0.0, b);
        match nav.totals {
            RouteTotals::Flyable { ete, fuel } => {
                prop_assert!(nav.feasible());
                let sum: f64 = nav.legs.iter().map(|(_, o)| match o {
                    LegOutcome::Feasible(f) => f.ete.get(),
                    LegOutcome::Infeasible { .. } => f64::NAN,
                }).sum();
                prop_assert!(close(ete.get(), sum, 1e-9 * sum.max(1.0)));
                prop_assert!(fuel.get().is_finite());
                let hhmm = hours_to_hhmm(Some(Hours::new(ete.get() / 60.0).unwrap()));
                prop_assert!(!hhmm.is_empty());
            }
            RouteTotals::NotFlyable => prop_assert!(!nav.feasible()),
        }
    }

    #[test]
    fn fuel_table_is_consistent(
        trip in 0.0..=20.0f64, altn in 0.0..=5.0f64, res in 0.0..=2.0f64,
        extra in 0.0..=50.0f64, b in 0.1..=50.0f64, usable in 1.0..=200.0f64,
    ) {
        let inputs = FuelInputs {
            burn_gph: Some(b), usable_fuel_usg: Some(usable), trip_time_h: Some(trip),
            alternate_time_h: Some(altn), reserve_time_h: Some(res), extra_usg: Some(extra),
        };
        let f = compute_fuel(inputs, Some(0.5));
        let usg = |k| f.row(k).unwrap().usg.get();
        let min = usg(FuelRowKind::Trip) + usg(FuelRowKind::Alternate) + usg(FuelRowKind::Reserve);
        prop_assert!(close(usg(FuelRowKind::Minimum), min, 1e-9 * min.max(1.0)));
        let block = usg(FuelRowKind::Minimum) + extra;
        prop_assert!(close(f.block_usg.get(), block, 1e-9 * block.max(1.0)));
        prop_assert_eq!(f.flag == Flag::Nogo, f.block_usg.get() > usable + 1e-6);
        if f.flag != Flag::Nogo {
            prop_assert_eq!(f.flag == Flag::Caution, res < 0.5 - 1e-9);
        }
    }
}

// --- W&B ----------------------------------------------------------------------

fn test_aircraft() -> Aircraft {
    let env = CgEnvelope::new(&[
        (1600.0, 83.0),
        (1950.0, 83.0),
        (2325.0, 87.0),
        (2325.0, 93.0),
        (1600.0, 93.0),
    ])
    .unwrap();
    Aircraft::new(
        1450.0,
        87.0,
        2325.0,
        95.0,
        FuelDensity::AVGAS,
        vec![
            Station::new("front_seats", 80.5, None).unwrap(),
            Station::new("rear_seats", 118.1, None).unwrap(),
            Station::new("baggage", 142.8, Some(200.0)).unwrap(),
        ],
        env,
    )
    .unwrap()
}

fn loads(f: f64, r: f64, bg: f64) -> BTreeMap<String, f64> {
    [("front_seats", f), ("rear_seats", r), ("baggage", bg)]
        .into_iter()
        .map(|(k, v)| (k.to_string(), v))
        .collect()
}

/// CG-envelope-like convex quadrilateral (vertical light/heavy edges).
fn trapezoid() -> impl Strategy<Value = Vec<(f64, f64)>> {
    (
        1000.0..=2000.0f64,
        50.0..=1500.0f64,
        70.0..=90.0f64,
        70.0..=90.0f64,
        1.0..=20.0f64,
        1.0..=20.0f64,
    )
        .prop_map(|(w1, dw, f1, f2, da1, da2)| {
            let w2 = w1 + dw;
            vec![(w1, f1), (w2, f2), (w2, f2 + da2), (w1, f1 + da1)]
        })
}

fn cross(o: (f64, f64), a: (f64, f64), b: (f64, f64)) -> f64 {
    (a.0 - o.0) * (b.1 - o.1) - (a.1 - o.1) * (b.0 - o.0)
}

proptest! {
    #![proptest_config(config())]

    #[test]
    fn wb_cg_between_extreme_arms(f in 0.0..=1000.0f64, r in 0.0..=1000.0f64,
                                  bg in 0.0..=1000.0f64, fu in 0.0..=60.0f64) {
        let res = compute_weight_balance(&test_aircraft(), &loads(f, r, bg), fu);
        let arms: Vec<f64> = res.rows.iter()
            .filter(|row| row.weight.get() > 0.0)
            .filter_map(|row| row.arm.map(|a| a.get()))
            .collect();
        let lo = arms.iter().copied().fold(f64::INFINITY, f64::min);
        let hi = arms.iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let cg = res.cg.get();
        prop_assert!(lo - 1e-9 <= cg && cg <= hi + 1e-9);
        let fuel_lb = UsGallons::new(fu).unwrap().to_pounds(FuelDensity::AVGAS).unwrap().get();
        let expected = 1450.0 + f + r + bg + fuel_lb;
        prop_assert!(close(res.total_weight.get(), expected, 1e-9 * expected));
    }

    #[test]
    fn wb_adding_weight_never_clears_overweight(
        f in 0.0..=1000.0f64, r in 0.0..=1000.0f64, bg in 0.0..=1000.0f64, fu in 0.0..=60.0f64,
        station in 0usize..3, more in 0.0..=500.0f64,
    ) {
        let ac = test_aircraft();
        let res = compute_weight_balance(&ac, &loads(f, r, bg), fu);
        prop_assume!(!res.within_mtow);
        prop_assert_eq!(res.flag, Flag::Nogo);
        let mut l = [f, r, bg];
        l[station] += more;
        let res2 = compute_weight_balance(&ac, &loads(l[0], l[1], l[2]), fu);
        prop_assert!(!res2.within_mtow && res2.flag == Flag::Nogo);
        let res3 = compute_weight_balance(&ac, &loads(f, r, bg), fu + 10.0);
        prop_assert_eq!(res3.flag, Flag::Nogo);
    }

    #[test]
    fn kg_lb_round_trip(x in 0.0..=1e6f64) {
        let back = Kilograms::new(x).unwrap().to_pounds().unwrap().to_kilograms().get();
        prop_assert!(close(back, x, 1e-12 * x.max(1.0)));
        let back = Pounds::new(x).unwrap().to_kilograms().to_pounds().unwrap().get();
        prop_assert!(close(back, x, 1e-12 * x.max(1.0)));
    }

    #[test]
    fn point_in_polygon_matches_half_planes(verts in trapezoid(),
                                            px in 800.0..=4000.0f64, py in 60.0..=120.0f64) {
        let env = CgEnvelope::new(&verts).unwrap();
        let n = verts.len();
        let crosses: Vec<f64> = (0..n).map(|i| cross(verts[i], verts[(i + 1) % n], (px, py))).collect();
        prop_assume!(crosses.iter().all(|c| c.abs() > 1e-6));
        let expected = crosses.iter().all(|c| *c > 0.0) || crosses.iter().all(|c| *c < 0.0);
        prop_assert_eq!(point_in_polygon(px, py, &env), expected);
    }

    #[test]
    fn convex_combination_is_inside(verts in trapezoid(),
                                    weights in prop::collection::vec(0.01..=1.0f64, 4)) {
        let s: f64 = weights.iter().sum();
        let px = weights.iter().zip(&verts).map(|(w, v)| w * v.0).sum::<f64>() / s;
        let py = weights.iter().zip(&verts).map(|(w, v)| w * v.1).sum::<f64>() / s;
        prop_assert!(point_in_polygon(px, py, &CgEnvelope::new(&verts).unwrap()));
    }

    #[test]
    fn table_lookup_finite_or_none(pa in any::<f64>(), oat in any::<f64>()) {
        let t = PerfTable::new(
            vec![0.0, 2000.0, 4000.0],
            vec![-10.0, 10.0, 30.0],
            vec![vec![300.0, 320.0, 340.0], vec![340.0, 360.0, 380.0], vec![380.0, 400.0, 420.0]],
        ).unwrap();
        if let Some(m) = t.lookup(pa, oat) {
            prop_assert!(m.get().is_finite() && (300.0..=420.0).contains(&m.get()));
        }
    }

    /// Never panics, whatever the raw input (NaN, inf, huge, negative).
    #[test]
    fn engine_is_total(a in any::<f64>(), b in any::<f64>(), c in any::<f64>(),
                       d in any::<f64>(), e in any::<f64>()) {
        let _ = compute_leg_raw(a, b, c, d, e, a, b);
        let inputs = FuelInputs {
            burn_gph: Some(a), usable_fuel_usg: Some(b), trip_time_h: Some(c),
            alternate_time_h: Some(d), reserve_time_h: Some(e), extra_usg: Some(a),
        };
        let _ = compute_fuel(inputs, None);
        let mut l = loads(a, b, c);
        l.insert("bagage".into(), d);
        let _ = compute_weight_balance(&test_aircraft(), &l, e);
        let _ = CgEnvelope::new(&[(a, b), (c, d), (e, a)]);
    }
}
