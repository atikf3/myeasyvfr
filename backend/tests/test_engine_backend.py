"""ENGINE_BACKEND adapter (app/engine/backend.py), without the Rust extension.

A stand-in module with the same function names and result shapes as
``vfr_engine_py`` (it computes with the Python engine and returns dicts) drives
every mode, so these tests run everywhere. The real extension is exercised by
``test_engine_rs_backend.py`` and the differential tests.
"""

from __future__ import annotations

import logging
import types
from dataclasses import asdict
from datetime import UTC, datetime

import pytest

from app import observability, settings
from app.engine import backend
from app.engine import fuel as py_fuel
from app.engine import minima as py_minima
from app.engine import navlog as py_navlog
from app.engine import performance as py_perf
from app.engine import weight_balance as py_wb
from app.engine.backend import Backend, first_difference
from app.models.aircraft import Aircraft, AircraftPerformance, CGEnvelope, Station
from app.models.briefing import Flag
from app.models.flight import Leg
from app.models.weather import CloudLayer, MetarDecoded

LEGS = [Leg(from_wp="LSGL", to_wp="Bouveret", true_course_deg=132, distance_nm=33),
        Leg(from_wp="Bouveret", to_wp="LSGS", true_course_deg=96, distance_nm=27)]
NAV_ARGS = (110.0, 270.0, 12.0, -2.0, 9.0)
FUEL_ARGS = (9.0, 48.0, 1.0, 0.25, 0.5, 2.0, 0.5)
LOADS = {"front_seats": 340.0, "baggage": 20.0}
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
TABLE = ([0.0, 4000.0], [0.0, 30.0], [[400.0, 480.0], [520.0, 640.0]], 2000.0, 15.0)
THRESHOLDS = {"visibility_min_km": 8, "ceiling_min_ft_agl": 2000, "wind_max_kt": 20}


def _aircraft() -> Aircraft:
    return Aircraft(
        registration="HB-TST", type="test", empty_weight_lb=1450, empty_arm_in=87,
        mtow_lb=2325, fuel_burn_gph=9, usable_fuel_usg=48, fuel_arm_in=95,
        stations=[Station(name="front_seats", arm_in=80.5),
                  Station(name="baggage", arm_in=142.8, max_weight_lb=200)],
        cg_envelope=CGEnvelope(vertices=[(1600, 83), (2325, 87), (2325, 93), (1600, 93)]),
        performance=AircraftPerformance(),
    )


def _metar(**kw) -> MetarDecoded:
    base = {"icao": "LSGG", "raw": "LSGG 281150Z 24012KT 9999 BKN030 08/02 Q1021",
            "observed": NOW, "wind_dir_deg": 240.0, "wind_speed_kt": 12.0,
            "visibility_km": 10.0, "clouds": [CloudLayer(cover="BKN", base_ft_agl=3000)],
            "qnh_hpa": 1021.0}
    base.update(kw)
    return MetarDecoded(**base)


# --- a stand-in for vfr_engine_py ----------------------------------------------------

def _rs_navlog(legs, *args):
    nav = py_navlog.compute_navlog(
        [Leg(from_wp=f, to_wp=t, true_course_deg=tc, distance_nm=d) for f, t, tc, d in legs],
        *args)
    return {"legs": [asdict(leg) for leg in nav.legs],
            "total_distance_nm": nav.total_distance_nm, "total_ete_min": nav.total_ete_min,
            "total_fuel_usg": nav.total_fuel_usg, "total_time_h": nav.total_time_h,
            "feasible": nav.feasible}


def _rs_fuel(*args):
    f = py_fuel.compute_fuel(*args)
    out = asdict(f)
    out["flag"] = f.flag.value
    return out


def _rs_wb(aircraft: dict, loads, fuel):
    r = py_wb.compute_weight_balance(Aircraft.model_validate(aircraft), loads, fuel)
    out = asdict(r)
    out["flag"] = r.flag.value
    return out


def _rs_minima(metars, thresholds, **kw):
    res = py_minima.evaluate(metars, thresholds, **kw)
    rows = [{**asdict(r), "flag": r.flag.value} for r in res.rows]
    return {"rows": rows, "overall": res.overall.value, "available": res.available,
            "source": res.source}


def fake_extension(**overrides) -> types.ModuleType:
    """Same names and dict shapes as vfr_engine_py; ``overrides`` replace functions."""
    m = types.ModuleType("vfr_engine_py")
    funcs = {
        "compute_navlog": _rs_navlog,
        "compute_fuel": _rs_fuel,
        "hours_to_hhmm": py_fuel.hours_to_hhmm,
        "compute_weight_balance": _rs_wb,
        "isa_temp_c": py_perf.isa_temp_c,
        "pressure_altitude_ft": py_perf.pressure_altitude_ft,
        "density_altitude_ft": py_perf.density_altitude_ft,
        "table_lookup": py_perf.table_lookup,
        "minima_evaluate": _rs_minima,
    }
    funcs.update(overrides)
    for name, fn in funcs.items():
        setattr(m, name, fn)
    return m


def _boom(*_a, **_k):
    raise RuntimeError("rust exploded")


class Recorder:
    def __init__(self):
        self.calls: list[tuple[str, str, str]] = []

    def __call__(self, function: str, kind: str, detail: str) -> None:
        self.calls.append((function, kind, detail))


@pytest.fixture(autouse=True)
def _restore_backend():
    reporter = backend._reporter
    yield
    backend.configure(Backend.PYTHON, reporter=reporter)


def _all_calls() -> dict:
    """Every adapter function on fixed inputs (results are plain Python objects)."""
    return {
        "navlog": backend.compute_navlog(LEGS, *NAV_ARGS),
        "fuel": backend.compute_fuel(*FUEL_ARGS),
        "hhmm": backend.hours_to_hhmm(1.25),
        "wb": backend.compute_weight_balance(_aircraft(), LOADS, 30.0),
        "isa": backend.isa_temp_c(2000.0),
        "pa": backend.pressure_altitude_ft(1500.0, 1020.0),
        "da": backend.density_altitude_ft(2000.0, 25.0),
        "table": backend.table_lookup(*TABLE),
        "minima": backend.evaluate([_metar()], THRESHOLDS, roles={"LSGG": "dest"}, now=NOW,
                                   source="test"),
    }


def _python_calls() -> dict:
    return {
        "navlog": py_navlog.compute_navlog(LEGS, *NAV_ARGS),
        "fuel": py_fuel.compute_fuel(*FUEL_ARGS),
        "hhmm": py_fuel.hours_to_hhmm(1.25),
        "wb": py_wb.compute_weight_balance(_aircraft(), LOADS, 30.0),
        "isa": py_perf.isa_temp_c(2000.0),
        "pa": py_perf.pressure_altitude_ft(1500.0, 1020.0),
        "da": py_perf.density_altitude_ft(2000.0, 25.0),
        "table": py_perf.table_lookup(*TABLE),
        "minima": py_minima.evaluate([_metar()], THRESHOLDS, roles={"LSGG": "dest"}, now=NOW,
                                     source="test"),
    }


# --- settings ------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    (None, "python"), ("", "python"), ("python", "python"), (" Rust ", "rust"),
    ("SHADOW", "shadow"),
])
def test_engine_backend_setting(raw, expected):
    env = {} if raw is None else {"ENGINE_BACKEND": raw}
    assert settings.engine_backend(env) == expected


def test_engine_backend_setting_rejects_unknown():
    with pytest.raises(settings.ConfigError, match="ENGINE_BACKEND"):
        settings.engine_backend({"ENGINE_BACKEND": "shdow"})


def test_configure_reads_the_setting(monkeypatch):
    monkeypatch.setenv("ENGINE_BACKEND", "shadow")
    assert backend.configure(extension=fake_extension()) is Backend.SHADOW


def test_lazy_configuration_with_a_bad_value_runs_python(monkeypatch, caplog):
    monkeypatch.setenv("ENGINE_BACKEND", "bogus")
    monkeypatch.setattr(backend._state, "configured", None)
    with caplog.at_level(logging.WARNING, logger="myeasyvfr.engine"):
        assert backend.status()["active"] == "python"
    assert "ENGINE_BACKEND='bogus'" in caplog.text


# --- python mode ---------------------------------------------------------------------

def test_python_mode_never_touches_the_extension():
    backend.configure(Backend.PYTHON, extension=fake_extension(
        **{name: _boom for name in ("compute_navlog", "compute_fuel", "minima_evaluate")}))
    assert first_difference(_python_calls(), _all_calls()) is None
    assert backend.status() == {
        "configured": "python", "active": "python", "extension_loaded": False,
        "fell_back": False, "fallback_functions": [], "shadow_mismatches": 0,
    }


# --- rust mode -----------------------------------------------------------------------

def test_rust_mode_converts_back_to_identical_python_objects():
    backend.configure(Backend.RUST, extension=fake_extension())
    assert first_difference(_python_calls(), _all_calls()) is None
    status = backend.status()
    assert status["active"] == "rust"
    assert status["fell_back"] is False


def test_rust_mode_uses_the_rust_result():
    ext = fake_extension(hours_to_hhmm=lambda _h: "9.99", isa_temp_c=lambda _pa: 1.5)
    backend.configure(Backend.RUST, extension=ext)
    assert backend.hours_to_hhmm(1.0) == "9.99"
    assert backend.isa_temp_c(0.0) == 1.5


def test_rust_mode_returns_python_result_types():
    backend.configure(Backend.RUST, extension=fake_extension())
    calls = _all_calls()
    assert isinstance(calls["navlog"], py_navlog.NavLogResult)
    assert isinstance(calls["fuel"].flag, Flag)
    assert isinstance(calls["wb"].rows[0], py_wb.WBRow)
    assert isinstance(calls["minima"].rows[0].flag, Flag)


def test_rust_mode_missing_extension_falls_back_at_configure(monkeypatch, caplog):
    def no_module(name):
        raise ModuleNotFoundError(f"No module named {name!r}")

    monkeypatch.setattr(backend.importlib, "import_module", no_module)
    with caplog.at_level(logging.WARNING, logger="myeasyvfr.engine"):
        backend.configure(Backend.RUST)
    assert "cannot be imported" in caplog.text
    assert first_difference(_python_calls(), _all_calls()) is None
    status = backend.status()
    assert status["active"] == "python"
    assert status["fell_back"] is True
    assert status["extension_loaded"] is False


def test_import_error_of_any_kind_falls_back(monkeypatch):
    def broken(_name):
        raise OSError("undefined symbol: PyFoo")

    monkeypatch.setattr(backend.importlib, "import_module", broken)
    backend.configure(Backend.SHADOW)
    assert backend._state.import_error == "OSError: undefined symbol: PyFoo"
    assert backend.status()["active"] == "python"


def test_real_import_path_is_used_when_no_stand_in_is_given(monkeypatch):
    ext = fake_extension()
    monkeypatch.setattr(backend.importlib, "import_module", lambda name: ext)
    backend.configure(Backend.RUST)
    assert backend._state.extension is ext


def test_rust_call_raising_falls_back_to_python_and_warns_once(caplog):
    backend.configure(Backend.RUST, extension=fake_extension(compute_fuel=_boom))
    with caplog.at_level(logging.WARNING, logger="myeasyvfr.engine"):
        first = backend.compute_fuel(*FUEL_ARGS)
        second = backend.compute_fuel(*FUEL_ARGS)
    assert first == py_fuel.compute_fuel(*FUEL_ARGS)
    assert second == first
    assert caplog.text.count("compute_fuel failed") == 1
    status = backend.status()
    assert status["fell_back"] is True
    assert status["fallback_functions"] == ["compute_fuel"]


@pytest.mark.parametrize("name, bad", [
    ("compute_navlog", lambda *a: {"legs": "nonsense"}),  # conversion fails
    ("compute_weight_balance", lambda *a: {"rows": [], "flag": "MAYBE"}),
    ("minima_evaluate", lambda *a, **k: None),
    ("hours_to_hhmm", lambda _h: 1.25),  # wrong type
    ("density_altitude_ft", lambda *a: "1000"),  # wrong type
])
def test_malformed_rust_result_falls_back_to_python(name, bad):
    backend.configure(Backend.RUST, extension=fake_extension(**{name: bad}))
    assert first_difference(_python_calls(), _all_calls()) is None
    assert backend.status()["fallback_functions"] == [name]


def test_rust_failure_never_gives_a_more_favourable_verdict():
    """An overloaded aircraft stays NOGO when the Rust call fails."""
    backend.configure(Backend.RUST, extension=fake_extension(compute_weight_balance=_boom))
    result = backend.compute_weight_balance(_aircraft(), {"front_seats": 900.0}, 48.0)
    assert result.flag is Flag.NOGO


# --- shadow mode ---------------------------------------------------------------------

def test_shadow_identical_results_report_nothing():
    rec = Recorder()
    backend.configure(Backend.SHADOW, extension=fake_extension(), reporter=rec)
    assert first_difference(_python_calls(), _all_calls()) is None
    assert rec.calls == []
    assert backend.status()["shadow_mismatches"] == 0


def test_shadow_forced_mismatch_is_reported_and_python_is_served():
    def wrong_fuel(*args):
        out = _rs_fuel(*args)
        out["block_usg"] += 0.1
        return out

    rec = Recorder()
    backend.configure(Backend.SHADOW, extension=fake_extension(compute_fuel=wrong_fuel),
                      reporter=rec)
    served = backend.compute_fuel(*FUEL_ARGS)
    assert served == py_fuel.compute_fuel(*FUEL_ARGS)
    assert len(rec.calls) == 1
    function, kind, detail = rec.calls[0]
    assert function == "compute_fuel"
    assert kind == "mismatch"
    assert detail.startswith("result.block_usg: python ")
    assert backend.status()["shadow_mismatches"] == 1


def test_shadow_flag_mismatch_names_the_row():
    def softer(metars, thresholds, **kw):
        out = _rs_minima(metars, thresholds, **kw)
        out["rows"][0]["flag"] = "OK"
        out["overall"] = "OK"
        return out

    rec = Recorder()
    backend.configure(Backend.SHADOW, extension=fake_extension(minima_evaluate=softer),
                      reporter=rec)
    low_vis = _metar(visibility_km=2.0)
    served = backend.evaluate([low_vis], THRESHOLDS, now=NOW)
    assert served.overall is Flag.NOGO
    assert rec.calls[0][2].startswith("result.rows[0].flag: python <Flag.NOGO")


def test_shadow_rust_error_is_reported_and_python_is_served():
    rec = Recorder()
    backend.configure(Backend.SHADOW, extension=fake_extension(compute_navlog=_boom),
                      reporter=rec)
    served = backend.compute_navlog(LEGS, *NAV_ARGS)
    assert served == py_navlog.compute_navlog(LEGS, *NAV_ARGS)
    assert rec.calls == [("compute_navlog", "error", "RuntimeError: rust exploded")]
    assert backend.status()["fallback_functions"] == ["compute_navlog"]


def test_shadow_default_reporter_logs_a_structured_warning(caplog):
    backend.configure(Backend.SHADOW, extension=fake_extension(isa_temp_c=lambda _pa: 0.0),
                      reporter=backend.log_divergence)
    with caplog.at_level(logging.WARNING, logger="myeasyvfr.engine"):
        backend.isa_temp_c(2000.0)
    record = next(r for r in caplog.records if getattr(r, "engine_function", None))
    assert record.engine_function == "isa_temp_c"
    assert record.engine_divergence == "mismatch"
    assert record.engine_detail.startswith("result: python 11.0")


# --- observability -------------------------------------------------------------------

def test_report_engine_divergence_without_sentry_only_logs(monkeypatch, caplog):
    sent = []
    monkeypatch.setattr(observability.sentry_sdk, "is_initialized", lambda: False)
    monkeypatch.setattr(observability.sentry_sdk, "capture_message",
                        lambda *a, **k: sent.append(a))
    with caplog.at_level(logging.WARNING, logger="myeasyvfr.engine"):
        observability.report_engine_divergence("compute_fuel", "mismatch", "x")
    assert "engine mismatch in compute_fuel: x" in caplog.text
    assert sent == []


def test_report_engine_divergence_with_sentry_sends_a_warning(monkeypatch):
    sent = []
    monkeypatch.setattr(observability.sentry_sdk, "is_initialized", lambda: True)
    monkeypatch.setattr(observability.sentry_sdk, "capture_message",
                        lambda msg, level: sent.append((msg, level)))
    observability.report_engine_divergence("compute_fuel", "error", "boom")
    assert sent == [("Rust engine error: compute_fuel", "warning")]


# --- comparison ----------------------------------------------------------------------

@pytest.mark.parametrize("a, b", [
    (0, 0.0), (float("nan"), float("nan")), ([1.0, None], (1.0, None)), ({"k": "v"}, {"k": "v"}),
    (Flag.OK, Flag.OK),
])
def test_first_difference_equal(a, b):
    assert first_difference(a, b) is None


@pytest.mark.parametrize("a, b, where", [
    (1.0, 1.0000000001, "result: python 1.0"),
    (True, 1, "result: python True"),
    (Flag.OK, "OK", "result: python <Flag.OK"),
    ([1.0], [1.0, 2.0], "result: python [1.0]"),
    ({"a": 1}, {"b": 1}, "result: python key ['a'] != rust key ['b']"),
    ([{"x": [0, 1]}], [{"x": [0, 2]}], "result[0]['x'][1]: python 1 != rust 2"),
    ([1.0], 1.0, "result: python [1.0]"),
    (None, 0.0, "result: python None"),
])
def test_first_difference_reports_the_path(a, b, where):
    diff = first_difference(a, b)
    assert diff is not None
    assert diff.startswith(where)


# --- surfaced in /healthz ------------------------------------------------------------

async def test_healthz_reports_the_rust_backend(client):
    backend.configure(Backend.RUST, extension=fake_extension())
    body = (await client.get("/healthz")).json()
    assert body["engine"]["configured"] == "rust"
    assert body["engine"]["active"] == "rust"
    assert body["engine"]["fell_back"] is False


async def test_healthz_reports_a_fallback(client, monkeypatch):
    def no_module(name):
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(backend.importlib, "import_module", no_module)
    backend.configure(Backend.RUST)
    engine = (await client.get("/healthz")).json()["engine"]
    assert engine["active"] == "python"
    assert engine["fell_back"] is True
