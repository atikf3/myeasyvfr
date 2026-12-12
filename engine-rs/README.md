# engine-rs — Rust port of the deterministic engine (phases 1 and 2)

A Rust port of `backend/app/engine/`: units, weight & balance, fuel, nav log and
performance (phase 1) and the minima / GO-NO-GO rules engine `minima.py` with the
decoded-weather inputs of `models/weather.py` (phase 2). The Python engine stays the source of truth and the runtime default. At runtime
the port is used only behind the `ENGINE_BACKEND=rust|shadow` flag, through
`backend/app/engine/backend.py` (the only importer; it falls back to Python if
the extension is missing or a call fails). The API Docker image builds and ships
the extension; it is not a dependency in `backend/pyproject.toml`.

```
engine-rs/
  Cargo.toml            workspace: pinned lints (unsafe forbidden, no unwrap/expect/panic/indexing)
  vfr_engine/           pure library: no I/O, no unsafe, no panics, no dependencies
    src/units.rs        validated newtypes + the only unit conversions
    src/flag.rs         Flag (Ord = severity) and worst()
    src/navlog.rs       wind triangle; LegOutcome::{Feasible, Infeasible}
    src/fuel.rs         club fuel table, hours_to_hhmm
    src/weight_balance.rs  Aircraft / CgEnvelope validation, W&B, point-in-polygon
    src/performance.rs  ISA pressure/density altitude, AFM table lookup
    src/pycompat.rs     CPython numeric behaviour (f-string rounding, max(), sum())
    src/minima/mod.rs   minima rules: rows, evaluate_station, evaluate, wx_components
    src/minima/weather.rs     MetarDecoded / TafDecoded / TafGroup with Observed<T> (Known | Missing)
    src/minima/taf.rs         flight window, METAR-vs-ETD, TAF groups over the window
    src/minima/thresholds.rs  raw profile dict -> validated MinimaThresholds (+ rejected keys)
    src/minima/pyfmt.rs CPython text behaviour (format "g", float repr, strip, upper,
                        exact int/float compare, timedelta.total_seconds)
    tests/properties.rs proptest invariants (same as tests/test_properties_engine.py)
    tests/minima_properties.rs  minima: no panic, missing never OK, overall = worst()
  vfr_engine_py/        thin PyO3 binding (abi3-py312), built with maturin
    src/minima.rs       minima functions (registered from src/lib.rs)
```

## Build and test

```sh
# Rust: format, lint, unit + property tests
cd engine-rs
cargo fmt --all --check
cargo clippy --locked --workspace --all-targets -- -D warnings
cargo test --locked --workspace

# Build the extension into the backend's venv (tests, or ENGINE_BACKEND=rust locally)
cd ../backend
uv sync --extra dev
VIRTUAL_ENV="$PWD/.venv" uvx maturin==1.16.0 develop --uv --release --locked \
  -m ../engine-rs/vfr_engine_py/Cargo.toml

# Differential tests: Python engine vs Rust engine (>= 600 hypothesis examples per property)
uv run --extra dev pytest -q tests/test_engine_rs_differential.py \
  tests/test_engine_rs_minima_differential.py
```

The test modules are skipped when `vfr_engine_py` is not installed, so the normal
backend suite needs no Rust toolchain. Environment switches:

| variable | effect |
| --- | --- |
| `VFR_REQUIRE_RS=1` | fail (not skip) if the extension is missing (set in CI) |
| `VFR_DIFF_EXACT=1` | floats must match **bit for bit** instead of within 1e-9 (set in CI) |
| `VFR_DIFF_EXAMPLES=N` | examples per function / property (default 600) for a longer soak |

CI: the **Rust engine** job in `.github/workflows/ci.yml` runs all of the above.

## How the types prevent the audit bug classes (v0.18.0)

| audit finding | how it is unrepresentable here |
| --- | --- |
| NaN / inf reaching output (headwind ≥ TAS gave ETE = inf, a NaN threshold disabled a check) | Every quantity is a newtype (`Pounds`, `Inches`, `UsGallons`, `Knots`, `NauticalMiles`, `Hours`, `Minutes`, ...) with a private field and a fallible `new` that rejects non-finite values (and negatives for magnitudes). There is no `From<f64>`. Arithmetic results are re-validated, so an overflow is an `Err`, never `inf`. |
| Plausible-but-impossible leg (crosswind > TAS clamped into a WCA) | A leg is `LegOutcome::Feasible(FeasibleLeg)` or `LegOutcome::Infeasible { reason }`. A `FeasibleLeg` holds only validated values; there is no `Option<f64>` per field to forget to check and no `inf` sentinel. Route totals are `RouteTotals::{Flyable, NotFlyable}`. |
| Heading 360.0 (`_norm360(-7e-15)`) | `Degrees` can only be built through `norm360`, so every heading is in `[0, 360)`. The input course and wind direction are `Bearing`s (finite, as entered), because Python's wind triangle uses them unnormalised. |
| Mixing kg / lb, USG / lb | Conversions exist only as `Kilograms::to_pounds()` and `UsGallons::to_pounds(FuelDensity)`; the density is its own positive type. |
| Unknown load station silently at arm 0 | Unknown keys go to `unknown_stations` and an arm-less row (`arm: Option<Inches>` = `None`), and the flag is NOGO. |
| Degenerate / self-intersecting CG envelope, closing vertex | `CgEnvelope::new` applies the Python model's checks and stores the cleaned polygon. `point_in_polygon` only accepts a `CgEnvelope`. |
| INFO hiding a missing source | `Flag` derives `Ord` from its declaration order (INFO < OK < INCOMPLETE < CAUTION < NOGO), and `worst()` ignores INFO. |
| Panics / 500s on odd input | `#![forbid(unsafe_code)]`, and clippy denies `unwrap`, `expect`, `panic!` and slice indexing. A proptest feeds arbitrary `f64`s (NaN, ±inf, subnormals) to every entry point. |

## Matching Python exactly

The port mirrors Python's semantics, including the documented deviations from the spec:
the nav-log GS minus sign, mag var WEST-positive (`mh = th + var`), MTOW tolerance
1e-6, on-edge = inside (tolerance 1e-9), consecutive and closing duplicate vertices
dropped, unknown station = NOGO, the `_norm360` fold, crosswind tolerance 1e-12,
min GS 1e-6, the reserve-CAUTION tolerance 1e-9, and negative extra clamped to 0.
It also reproduces CPython's numerics: compensated `sum()` (3.12+), `max()` keeping its
first argument, f-string rounding, `round()` ties-to-even.
With these, the differential test passes **bit for bit**.

**No remaining divergences.** Five cases once differed (Python let a non-finite or
meaningless value through, Rust refused). Python was made safe and Rust now returns the
same result; `tests/test_engine_rs_differential.py` compares them with ordinary equality:

- W&B overflow (fuel ~ 1e308 USG): a clean NOGO with zeroed rows/totals and a
  `"total (not finite)"` entry in `invalid_loads`.
- Nav-log total distance overflow: `total_distance_nm` is `None` and every total is
  `None`; `feasible` is false whenever a total is missing.
- A NaN, infinite or negative default reserve: reported as `default_reserve_invalid`
  and at least CAUTION (NOGO if the fuel is insufficient); never ignored.
- `hours_to_hhmm`: negative, non-finite or > `MAX_DISPLAY_HOURS` (1e6 h) renders "—".
- Performance formulas outside their real, finite domain (elevation above ~145 000 ft,
  OAT = -273.15 C, non-finite input, negative QNH) return `None` ("not computed").

## Phase 2: minima (`vfr_engine::minima`)

`evaluate` and `evaluate_station` return the same rows as Python: label, value text,
threshold text, flag, note and order, plus `overall`, `available` and `source`.
`backend/tests/test_engine_rs_minima_differential.py` checks this with four
hypothesis properties of 600+ examples each (`evaluate`, `evaluate_station`,
`wx_components`, the rejected-key list), replays the three minima profiles in
`backend/app/config/minima/` against 12 realistic METAR scenarios with three role
sets, and pins the edge cases that once diverged.

### Types

| Python | Rust |
| --- | --- |
| `float \| None` reading | `Observed<Reading>`: `Known(Reading)` or `Missing`. A `Reading` is finite, so a NaN cannot pass a comparison and read OK; `reading_or_missing` maps NaN/inf (and a negative visibility, wind speed or gust) to `Missing`, like Python's validators. Each `Missing` arm yields INCOMPLETE, or no row exactly where Python yields none. |
| `CloudLayer.cover` / `base_ft_agl` | `Cover::{Bkn, Ovc, Ovx, Vv, Other}` (`forms_ceiling`, `is_vertical_visibility`) and `Observed<i64>` |
| `clouds_reported: bool \| None` | `SkyCondition::{Reported, NotReported, Unspecified}` |
| `observed`, `now`, `etd`, `eta: datetime` | `Timestamp` (wall clock + optional UTC offset); all injected. Mixed naive/aware comparisons follow the staleness rule (a naive side takes the other's tzinfo) |
| `TafGroup` (`WeatherConditions` + kind/validity) | `TafGroup { kind: TafKind, wx: MetarDecoded, .. }`: the elements reuse the METAR type |
| `thresholds: dict` | `RawThresholds::{Mapping, NotAMapping}` -> `MinimaThresholds::from_raw` (total, the rules of `models/minima_schema.py`) -> `Sanitized { thresholds, rejected }`. A `Limit` is an int or float in `[0, 1e9]` and remembers which (Python prints `1500` vs `1500.0` and compares int/float exactly). A missing core limit is `None`, rendered "not evaluated" / "no limit in profile" (INCOMPLETE). |
| DABS / NOTAM dicts | `DabsHit`, `Notam` with `Option` per key (absent = Python default) |

### Python behaviour matched on purpose (questionable, worth a look)

- A TAF group kind is matched exactly (`"tempo"` is an unknown kind: the TAF reads "not decoded").
- Duplicate METARs for a station: a route aerodrome uses the last one; a non-route
  station has every copy evaluated.
- An empty role (`""`) drops the role from the labels and skips the crosswind check
  (no "not evaluated" row either), but the "no METAR" row still reads `LSGL () METAR`.
- A missing gust spread limit gives a "not evaluated" row even when no gust is reported.
- Absurd but finite gust/speed readings can give an infinite gust spread ("inf kt", NOGO).
- A naive datetime takes the other side's tzinfo before subtracting.

Fixed in Python and mirrored here: missing core limits are "not evaluated"
(INCOMPLETE) rows instead of disappearing; a METAR without wind speed gets the
INCOMPLETE wind row even with only a crosswind limit; `gust_spread_max_kt: 0` is a real
limit; `bands.gust_spread_caution_kt` is a CAUTION band; wrongly typed, null, NaN,
negative or > 1e9 thresholds (and non-list code lists, non-dict `bands` or a
non-dict `thresholds`) are rejected and reported.

### Divergences (minima)

These cases now agree and are compared with ordinary equality:

- NaN/inf and negative readings (`d17f4f1`): both read them as missing (INCOMPLETE "n/a");
  Python used to read a NaN visibility or wind **OK**.
- Wrongly typed thresholds and ints beyond 64 bits (`9e0bc55`): both reject and report
  them; Python used to treat a bool as 0/1 or crash, and Rust raised `ValueError`.

What remains, pinned by `test_divergence_*`:

- A cloud base outside `i64`: Python keeps the unbounded int; the binding raises
  `OverflowError`.
- Two aware datetimes sharing one *zoneinfo* object across a DST change: Python
  subtracts wall clocks; Rust subtracts in UTC (identical for fixed offsets, which is
  all the decoder produces).
