"""Engine backend selection: the Python engine or its Rust port (engine-rs/).

The assemblers call the functions of this module instead of the engine modules,
so the choice is made in one place. ``ENGINE_BACKEND`` (settings.py) selects:

  python  (default) the Python engine modules, unchanged.
  rust    the PyO3 extension ``vfr_engine_py``; its results are converted back
          into the same Python result objects (``NavLogResult``, ``FuelResult``,
          ``WBResult``, ``MinimaResult``, floats), so sections, JSON and PDF are
          identical. The differential tests check the two engines bit for bit.
  shadow  compute with Python (the answer served) AND Rust, compare, and report
          any difference (a structured warning log, plus Sentry when
          configured: main.py installs observability.report_engine_divergence).
          The response never changes.

Fallback, so the Rust engine can never 500 a briefing or soften a verdict: if
the extension cannot be imported, every call runs Python (one warning at
startup); if a Rust call (or the conversion of its result) raises, that call
runs Python and the first failure per function is logged at warning. A Rust
result is used only when it was produced without error; it is never mixed with
a partial Python result.

This module is the only place that imports the extension. The engine modules
stay pure (no I/O, no configuration); this adapter owns the logging and state.
"""

from __future__ import annotations

import importlib
import logging
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime
from enum import Enum, StrEnum
from types import ModuleType
from typing import Any

from .. import settings
from ..models.aircraft import Aircraft
from ..models.briefing import Flag
from ..models.flight import Leg
from ..models.weather import MetarDecoded, TafDecoded
from . import fuel as py_fuel
from . import minima as py_minima
from . import navlog as py_navlog
from . import performance as py_perf
from . import weight_balance as py_wb

_log = logging.getLogger("myeasyvfr.engine")

EXTENSION_MODULE = "vfr_engine_py"

DivergenceReporter = Callable[[str, str, str], None]  # (function, kind, detail)


class Backend(StrEnum):
    PYTHON = "python"
    RUST = "rust"
    SHADOW = "shadow"


@dataclass
class _State:
    configured: Backend | None = None  # None: not configured yet (lazy)
    extension: ModuleType | None = None
    import_error: str | None = None
    failed_functions: set[str] = field(default_factory=set)
    mismatches: int = 0


def log_divergence(function: str, kind: str, detail: str) -> None:
    """The structured warning record for a shadow-mode divergence."""
    _log.warning(
        "engine %s in %s: %s", kind, function, detail,
        extra={"engine_function": function, "engine_divergence": kind,
               "engine_detail": detail},
    )


_state = _State()
# Where shadow-mode divergences go. main.py installs
# observability.report_engine_divergence (log + Sentry when configured); the
# default is the same structured warning log without Sentry, so this package
# needs no observability dependency.
_reporter: DivergenceReporter = log_divergence


# --- configuration ------------------------------------------------------------------


def _import_extension() -> tuple[ModuleType | None, str | None]:
    try:
        return importlib.import_module(EXTENSION_MODULE), None
    except Exception as exc:  # noqa: BLE001 - any import failure means "use Python"
        return None, f"{type(exc).__name__}: {exc}"


def configure(
    backend: Backend | str | None = None,
    *,
    extension: ModuleType | None = None,
    reporter: DivergenceReporter | None = None,
) -> Backend:
    """Select the backend (default: ``settings.engine_backend()``) and load the
    extension when needed. Called once at startup (main.py); tests call it
    directly, optionally with a stand-in ``extension`` module. ``reporter``
    replaces the shadow-mode divergence reporter (kept when None).

    Raises ``settings.ConfigError`` for an unknown ENGINE_BACKEND value, so a
    typo fails the startup instead of silently disabling the Rust check.
    """
    global _reporter
    chosen = Backend(backend if backend is not None else settings.engine_backend())
    if reporter is not None:
        _reporter = reporter
    _state.configured = chosen
    _state.extension = None
    _state.import_error = None
    _state.failed_functions = set()
    _state.mismatches = 0
    if chosen is Backend.PYTHON:
        return chosen
    if extension is not None:
        _state.extension = extension
    else:
        _state.extension, _state.import_error = _import_extension()
    if _state.extension is None:
        _log.warning(
            "ENGINE_BACKEND=%s but the Rust extension %s cannot be imported (%s); "
            "running the Python engine.", chosen.value, EXTENSION_MODULE, _state.import_error,
        )
    else:
        _log.info("Deterministic engine: ENGINE_BACKEND=%s (Rust extension loaded).",
                  chosen.value)
    return chosen


def _configured() -> Backend:
    if _state.configured is None:
        try:
            configure()
        except settings.ConfigError as exc:
            # main.py fails the startup on this; a caller outside the app
            # (script, test) gets the Python engine rather than an error.
            _log.warning("%s; running the Python engine.", exc)
            configure(Backend.PYTHON)
    assert _state.configured is not None  # for mypy: configure() always sets it
    return _state.configured


def status() -> dict[str, Any]:
    """The configured and the effective backend, for /healthz."""
    configured = _configured()
    loaded = _state.extension is not None
    active = configured if loaded else Backend.PYTHON
    return {
        "configured": configured.value,
        "active": active.value,
        "extension_loaded": loaded,
        "fell_back": configured is not Backend.PYTHON
        and (not loaded or bool(_state.failed_functions)),
        "fallback_functions": sorted(_state.failed_functions),
        "shadow_mismatches": _state.mismatches,
    }


# --- dispatch -----------------------------------------------------------------------


def _note_failure(name: str, exc: BaseException) -> None:
    if name not in _state.failed_functions:
        _state.failed_functions.add(name)
        _log.warning("Rust engine call %s failed (%s: %s); using the Python engine.",
                     name, type(exc).__name__, exc)


def _rust_or_python[T](name: str, ext: ModuleType,
                       py_call: Callable[[], T], rs_call: Callable[[ModuleType], T]) -> T:
    try:
        return rs_call(ext)
    except Exception as exc:  # noqa: BLE001 - never 500 a briefing on a Rust failure
        _note_failure(name, exc)
        return py_call()


def _shadow[T](name: str, ext: ModuleType,
               py_call: Callable[[], T], rs_call: Callable[[ModuleType], T]) -> T:
    result = py_call()  # authoritative; computed first and always returned
    try:
        candidate = rs_call(ext)
    except Exception as exc:  # noqa: BLE001 - a shadow failure never affects the answer
        _note_failure(name, exc)
        _reporter(name, "error", f"{type(exc).__name__}: {exc}")
        return result
    diff = first_difference(result, candidate)
    if diff is not None:
        _state.mismatches += 1
        _reporter(name, "mismatch", diff)
    return result


def _run[T](name: str, py_call: Callable[[], T], rs_call: Callable[[ModuleType], T]) -> T:
    backend = _configured()
    ext = _state.extension
    if backend is Backend.PYTHON or ext is None:
        return py_call()
    if backend is Backend.RUST:
        return _rust_or_python(name, ext, py_call, rs_call)
    return _shadow(name, ext, py_call, rs_call)


# --- comparison (shadow mode) -------------------------------------------------------


def _is_number(x: Any) -> bool:
    return isinstance(x, int | float) and not isinstance(x, bool | Enum)


def _same_scalar(a: Any, b: Any) -> bool:
    """Numbers by value (an int 0 equals 0.0; NaN equals NaN); else type and value."""
    if _is_number(a) and _is_number(b):
        return bool(a == b) or (math.isnan(a) and math.isnan(b))
    return type(a) is type(b) and a == b


def _children(value: Any) -> list[tuple[str, Any]] | None:
    """(path suffix, child) pairs of a container, or None for a scalar."""
    if is_dataclass(value) and not isinstance(value, type):
        return [(f".{f.name}", getattr(value, f.name)) for f in fields(value)]
    if isinstance(value, Mapping):
        return [(f"[{k!r}]", v) for k, v in value.items()]
    if isinstance(value, list | tuple):
        return [(f"[{i}]", v) for i, v in enumerate(value)]
    return None


def _kind(value: Any) -> object:
    """Containers compare by kind: the dataclass type, "mapping" or "sequence"."""
    if is_dataclass(value):
        return type(value)
    return "mapping" if isinstance(value, Mapping) else "sequence"


def first_difference(python: Any, rust: Any, path: str = "result") -> str | None:
    """The first field where the two results differ (exact; NaN equals NaN),
    as ``"<path>: python <repr> != rust <repr>"``, or None when identical."""
    py_kids, rs_kids = _children(python), _children(rust)
    if py_kids is None or rs_kids is None:
        if py_kids is None and rs_kids is None and _same_scalar(python, rust):
            return None
        return f"{path}: python {python!r} != rust {rust!r}"
    if _kind(python) != _kind(rust) or len(py_kids) != len(rs_kids):
        return f"{path}: python {python!r} != rust {rust!r}"
    for (key_py, a), (key_rs, b) in zip(py_kids, rs_kids, strict=True):
        if key_py != key_rs:
            return f"{path}: python key {key_py} != rust key {key_rs}"
        diff = first_difference(a, b, path + key_py)
        if diff is not None:
            return diff
    return None


# --- nav log ------------------------------------------------------------------------


def _navlog_from_rs(d: Mapping[str, Any]) -> py_navlog.NavLogResult:
    return py_navlog.NavLogResult(
        legs=[py_navlog.NavLegResult(**leg) for leg in d["legs"]],
        total_distance_nm=d["total_distance_nm"],
        total_ete_min=d["total_ete_min"],
        total_fuel_usg=d["total_fuel_usg"],
    )


def compute_navlog(
    legs: list[Leg],
    tas_kt: float,
    wind_dir_deg: float,
    wind_speed_kt: float,
    mag_var_deg: float,
    burn_gph: float,
) -> py_navlog.NavLogResult:
    args = (tas_kt, wind_dir_deg, wind_speed_kt, mag_var_deg, burn_gph)

    def rs_call(ext: ModuleType) -> py_navlog.NavLogResult:
        raw = [(leg.from_wp, leg.to_wp, leg.true_course_deg, leg.distance_nm) for leg in legs]
        return _navlog_from_rs(ext.compute_navlog(raw, *args))

    return _run("compute_navlog", lambda: py_navlog.compute_navlog(legs, *args), rs_call)


# --- fuel ---------------------------------------------------------------------------


def _fuel_from_rs(d: Mapping[str, Any]) -> py_fuel.FuelResult:
    return py_fuel.FuelResult(
        rows=[py_fuel.FuelRow(label=r["label"], time_h=r["time_h"], usg=r["usg"])
              for r in d["rows"]],
        block_usg=d["block_usg"],
        block_time_h=d["block_time_h"],
        usable_fuel_usg=d["usable_fuel_usg"],
        sufficient=d["sufficient"],
        flag=Flag(d["flag"]),
        reserve_below_default=d["reserve_below_default"],
        default_reserve_time_h=d["default_reserve_time_h"],
        default_reserve_invalid=d["default_reserve_invalid"],
        invalid_inputs=list(d["invalid_inputs"]),
    )


def compute_fuel(
    burn_gph: float,
    usable_fuel_usg: float,
    trip_time_h: float,
    alternate_time_h: float = 0.0,
    reserve_time_h: float = 0.5,
    extra_usg: float = 0.0,
    default_reserve_time_h: float | None = None,
) -> py_fuel.FuelResult:
    args = (burn_gph, usable_fuel_usg, trip_time_h, alternate_time_h, reserve_time_h,
            extra_usg, default_reserve_time_h)
    return _run(
        "compute_fuel",
        lambda: py_fuel.compute_fuel(*args),
        lambda ext: _fuel_from_rs(ext.compute_fuel(*args)),
    )


def hours_to_hhmm(hours: float | None) -> str:
    def rs_call(ext: ModuleType) -> str:
        out = ext.hours_to_hhmm(hours)
        if not isinstance(out, str):
            raise TypeError(f"hours_to_hhmm returned {type(out).__name__}")
        return out

    return _run("hours_to_hhmm", lambda: py_fuel.hours_to_hhmm(hours), rs_call)


# --- weight & balance ---------------------------------------------------------------


def _wb_from_rs(d: Mapping[str, Any]) -> py_wb.WBResult:
    return py_wb.WBResult(
        rows=[py_wb.WBRow(name=r["name"], weight_lb=r["weight_lb"], arm_in=r["arm_in"])
              for r in d["rows"]],
        total_weight_lb=d["total_weight_lb"],
        total_moment_in_lb=d["total_moment_in_lb"],
        cg_in=d["cg_in"],
        mtow_lb=d["mtow_lb"],
        within_mtow=d["within_mtow"],
        within_envelope=d["within_envelope"],
        station_overloads=list(d["station_overloads"]),
        flag=Flag(d["flag"]),
        unknown_stations=list(d["unknown_stations"]),
        invalid_loads=list(d["invalid_loads"]),
    )


def compute_weight_balance(
    aircraft: Aircraft, load_lb: dict[str, float], fuel_usg: float
) -> py_wb.WBResult:
    return _run(
        "compute_weight_balance",
        lambda: py_wb.compute_weight_balance(aircraft, load_lb, fuel_usg),
        lambda ext: _wb_from_rs(
            ext.compute_weight_balance(aircraft.model_dump(), dict(load_lb), fuel_usg)
        ),
    )


# --- performance --------------------------------------------------------------------


def _opt_float(value: Any) -> float | None:
    if value is None or isinstance(value, float):
        return value
    raise TypeError(f"expected float or None, got {type(value).__name__}")


def isa_temp_c(pressure_altitude_ft: float) -> float | None:
    return _run(
        "isa_temp_c",
        lambda: py_perf.isa_temp_c(pressure_altitude_ft),
        lambda ext: _opt_float(ext.isa_temp_c(pressure_altitude_ft)),
    )


def pressure_altitude_ft(elevation_ft: float, qnh_hpa: float) -> float | None:
    return _run(
        "pressure_altitude_ft",
        lambda: py_perf.pressure_altitude_ft(elevation_ft, qnh_hpa),
        lambda ext: _opt_float(ext.pressure_altitude_ft(elevation_ft, qnh_hpa)),
    )


def density_altitude_ft(pressure_altitude_ft: float, oat_c: float) -> float | None:
    return _run(
        "density_altitude_ft",
        lambda: py_perf.density_altitude_ft(pressure_altitude_ft, oat_c),
        lambda ext: _opt_float(ext.density_altitude_ft(pressure_altitude_ft, oat_c)),
    )


def table_lookup(
    pressure_altitudes_ft: Sequence[float],
    temperatures_c: Sequence[float],
    values: Sequence[Sequence[float]],
    pressure_altitude: float,
    oat_c: float,
) -> float | None:
    def rs_call(ext: ModuleType) -> float | None:
        return _opt_float(ext.table_lookup(
            list(pressure_altitudes_ft), list(temperatures_c),
            [list(row) for row in values], pressure_altitude, oat_c,
        ))

    return _run(
        "table_lookup",
        lambda: py_perf.table_lookup(pressure_altitudes_ft, temperatures_c, values,
                                     pressure_altitude, oat_c),
        rs_call,
    )


# --- minima -------------------------------------------------------------------------


def _minima_from_rs(d: Mapping[str, Any]) -> py_minima.MinimaResult:
    return py_minima.MinimaResult(
        rows=[py_minima.MinimaRow(label=r["label"], value=r["value"],
                                  threshold=r["threshold"], flag=Flag(r["flag"]),
                                  note=r["note"])
              for r in d["rows"]],
        overall=Flag(d["overall"]),
        available=d["available"],
        source=d["source"],
    )


def evaluate(
    metars: list[MetarDecoded],
    thresholds: dict,
    *,
    tafs: list[TafDecoded] | None = None,
    dabs_hits: list[dict] | None = None,
    notams: list[dict] | None = None,
    roles: dict[str, str] | None = None,
    available: bool = True,
    source: str | None = None,
    now: datetime | None = None,
    etd: datetime | None = None,
    eta: datetime | None = None,
    metar_representative_min: float = py_minima.DEFAULT_METAR_REPRESENTATIVE_MIN,
) -> py_minima.MinimaResult:
    kwargs: dict[str, Any] = {
        "tafs": tafs, "dabs_hits": dabs_hits, "notams": notams, "roles": roles,
        "available": available, "source": source, "now": now,
        "etd": etd, "eta": eta, "metar_representative_min": metar_representative_min,
    }

    def rs_call(ext: ModuleType) -> py_minima.MinimaResult:
        rs_kwargs = {k: (list(v) if isinstance(v, list) else v) for k, v in kwargs.items()}
        return _minima_from_rs(ext.minima_evaluate(list(metars), thresholds, **rs_kwargs))

    return _run("minima_evaluate",
                lambda: py_minima.evaluate(metars, thresholds, **kwargs), rs_call)
