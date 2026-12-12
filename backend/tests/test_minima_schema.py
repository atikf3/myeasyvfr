"""Strict validation of minima thresholds at every boundary (spec 5b, 6.4, 9).

Boundaries: shared validator, YAML loading, private-profile API, per-request
``minima_override``, and the engine guard for rows stored before validation.
"""

import json

import pytest
from pydantic import ValidationError

from app import config_loader
from app.demo import demo_flight
from app.engine.minima import evaluate, sanitize_thresholds
from app.models.account import MinimaProfile
from app.models.briefing import Flag
from app.models.flight import FlightRequest
from app.models.minima_schema import threshold_problems, validate_thresholds
from app.models.weather import MetarDecoded

BAD_NUMBERS = [True, False, "10", "", None, [1], {"a": 1}, -1, float("nan"),
               float("inf"), 10**400, 2e9]
BAD_NUMERIC_THRESHOLDS = [{"visibility_min_km": v} for v in BAD_NUMBERS] + [
    {"metar_max_age_min": None},
    {"reserve_time_h": "0.5"},
    {"wind_max_kt": 10**400},
]
BAD_THRESHOLDS = BAD_NUMERIC_THRESHOLDS + [
    {"bands": []},
    {"bands": "x"},
    {"bands": None},
    {"bands": {"wind_caution_kt": True}},
    {"bands": {"wind_caution_kt": "15"}},
    {"bands": {"wind_caution_kt": -1}},
    {"phenomena_nogo": "TS"},
    {"phenomena_nogo": [1]},
    {"phenomena_caution": None},
    {"phenomena_caution": ["BR", None]},
]


def _metar() -> MetarDecoded:
    return MetarDecoded(icao="LSGL", raw="TEST", visibility_km=20, clouds=[],
                        wind_dir_deg=270, wind_speed_kt=5, phenomena=[])


# --- shared validator ----------------------------------------------------------

@pytest.mark.parametrize("thresholds", BAD_THRESHOLDS)
def test_validator_rejects_bad_values(thresholds):
    with pytest.raises(ValueError, match="must be"):
        validate_thresholds(thresholds)


@pytest.mark.parametrize("thresholds", [[], "x", None, 5])
def test_validator_rejects_non_mapping(thresholds):
    assert threshold_problems(thresholds) == {"thresholds": "must be a mapping of key to value"}


def test_validator_accepts_valid_and_keeps_unknown_keys():
    good = {"visibility_min_km": 8, "wind_max_kt": 12.5, "metar_max_age_min": 0,
            "ceiling_min_ft_agl": 1e9, "qnh": "info", "future_key": {"x": [1, None]},
            "phenomena_nogo": ["TS"], "phenomena_caution": [],
            "bands": {"wind_caution_kt": 10, "future_band": 3}}
    assert validate_thresholds(good) is good


def test_validator_names_every_bad_key():
    problems = threshold_problems({"wind_max_kt": True, "bands": {"wind_caution_kt": "x"}})
    assert set(problems) == {"wind_max_kt", "bands.wind_caution_kt"}


# --- shipped profiles ------------------------------------------------------------

def test_shipped_profiles_still_load():
    assert set(config_loader.load_minima_profiles()) == {
        "ch_vfr_legal", "ppl_standard", "student"}


@pytest.mark.parametrize("profile_id", ["ch_vfr_legal", "ppl_standard", "student"])
def test_shipped_profile_has_no_problems(profile_id):
    profile = config_loader.get_minima_profile(profile_id)
    assert threshold_problems(profile.thresholds) == {}


# --- YAML loading ----------------------------------------------------------------

def test_invalid_yaml_profile_fails_loudly_at_load(tmp_path, monkeypatch):
    (tmp_path / "minima").mkdir()
    (tmp_path / "minima" / "bad.yaml").write_text(
        "id: bad\nname: Bad\nthresholds:\n  visibility_min_km: true\n", encoding="utf-8")
    monkeypatch.setattr(config_loader, "CONFIG_DIR", tmp_path)
    config_loader.clear_caches()
    with pytest.raises(ValidationError, match="visibility_min_km"):
        config_loader.load_minima_profiles()


def test_model_rejects_string_threshold():
    with pytest.raises(ValidationError, match="wind_max_kt"):
        MinimaProfile(id="x", name="x", thresholds={"wind_max_kt": "20"})


# --- API: private profile create -------------------------------------------------

@pytest.fixture
async def alice(register):
    return await register("alice@example.com")


# httpx refuses to serialise NaN/inf; those literals are covered separately.
JSON_SAFE_BAD = [t for t in BAD_THRESHOLDS if "nan" not in repr(t) and "inf" not in repr(t)]


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
async def test_api_create_rejects_non_finite_json_literals(client, alice, literal):
    r = await client.post(
        "/profiles/minima", headers={**alice, "content-type": "application/json"},
        content=f'{{"name": "bad", "thresholds": {{"wind_max_kt": {literal}}}}}')
    assert r.status_code == 422


@pytest.mark.parametrize("thresholds", JSON_SAFE_BAD)
async def test_api_create_rejects_bad_thresholds(client, alice, thresholds):
    r = await client.post("/profiles/minima", json={"name": "bad", "thresholds": thresholds},
                          headers=alice)
    assert r.status_code == 422


@pytest.mark.parametrize("thresholds", [[], "x", None, 5])
async def test_api_create_rejects_non_mapping(client, alice, thresholds):
    r = await client.post("/profiles/minima", json={"name": "bad", "thresholds": thresholds},
                          headers=alice)
    assert r.status_code == 422


async def test_api_create_error_names_the_key(client, alice):
    r = await client.post("/profiles/minima", headers=alice, json={
        "name": "bad", "thresholds": {"bands": {"wind_caution_kt": True}}})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "thresholds", "bands", "wind_caution_kt"]


async def test_api_create_accepts_valid_with_unknown_key(client, alice):
    thresholds = {"visibility_min_km": 15, "qnh": "info", "future_key": [1],
                  "bands": {"wind_caution_kt": 10}}
    r = await client.post("/profiles/minima", json={"name": "ok", "thresholds": thresholds},
                          headers=alice)
    assert r.status_code == 201


# --- minima_override on requests -------------------------------------------------

def _flight_with_override(override) -> dict:
    d = json.loads(demo_flight().model_dump_json())
    d["minima_override"] = override
    return d


@pytest.mark.parametrize("override", [
    {"visibility_min_km": True}, {"visibility_min_km": "10"},
    {"visibility_min_km": None}, {"visibility_min_km": 10**400},
    {"wind_max_kt": 2e9}, {"phenomena_nogo": ["TS"]}, {"bands": {}},
])
def test_override_rejects_bad_values(override):
    payload = _flight_with_override(override)
    with pytest.raises(ValidationError):
        FlightRequest.model_validate(payload)


def test_override_accepts_valid_numbers():
    flight = FlightRequest.model_validate(
        _flight_with_override({"visibility_min_km": 8, "wind_caution_kt": 12.5}))
    assert flight.minima_override == {"visibility_min_km": 8.0, "wind_caution_kt": 12.5}


async def test_briefing_endpoint_answers_422_for_bad_override(client):
    r = await client.post("/briefing", json=_flight_with_override({"wind_max_kt": True}))
    assert r.status_code == 422


# --- engine guard / stored bad rows ------------------------------------------------

@pytest.mark.parametrize("thresholds", BAD_THRESHOLDS)
def test_engine_degrades_to_incomplete_row_not_crash(thresholds):
    res = evaluate([_metar()], {"visibility_min_km": 10, **thresholds},
                   roles={"LSGL": "dep"})
    row = next(r for r in res.rows if r.label == "Minima profile")
    assert row.flag == Flag.INCOMPLETE


def test_sanitize_drops_only_the_bad_keys():
    clean, rejected = sanitize_thresholds(
        {"wind_max_kt": True, "visibility_min_km": 10,
         "bands": {"wind_caution_kt": "x", "ceiling_caution_ft_agl": 2500}})
    assert clean == {"visibility_min_km": 10, "bands": {"ceiling_caution_ft_agl": 2500}}
    assert sorted(rejected) == ["wind_caution_kt", "wind_max_kt"]


def test_sanitize_tolerates_non_dict():
    assert sanitize_thresholds([1, 2]) == ({}, ["thresholds"])


async def test_stored_bad_row_loads_and_degrades(api, register):
    client, factory = api
    headers = await register("carol@example.com")
    from app.db.models import MinimaProfileRow

    stored = {"visibility_min_km": "ten", "bands": [], "metar_max_age_min": None,
              "wind_max_kt": 20}
    async with factory() as session:
        row = MinimaProfileRow(owner_id=(await client.get("/auth/me", headers=headers)).json()["id"],
                               visibility="private", name="old",
                               thresholds_json=json.dumps(stored))
        session.add(row)
        await session.commit()
        row_id = row.id

    r = await client.get(f"/profiles/minima/{row_id}", headers=headers)
    assert r.status_code == 200
    res = evaluate([_metar()], r.json()["thresholds"])
    assert res.overall == Flag.INCOMPLETE
