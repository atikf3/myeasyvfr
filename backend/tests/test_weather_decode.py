"""Weather decoder tests (spec section 7.1): map aviationweather JSON -> models."""

import pytest

from app.ingest.weather_avwx import (
    AviationWeatherProvider,
    _parse_phenomena,
    _parse_visibility_km,
    decode_metar,
)


def test_visibility_statute_miles_to_km():
    assert _parse_visibility_km(6) == pytest.approx(9.7, abs=0.1)
    assert _parse_visibility_km("10+") == pytest.approx(16.1, abs=0.1)
    assert _parse_visibility_km("P6SM") == pytest.approx(9.7, abs=0.1)
    assert _parse_visibility_km(None) is None


def test_visibility_prefers_metric_from_raw():
    # CAVOK / 9999 are ≥10 km, not the API's under-reported "6+" SM (=9.7 km).
    assert _parse_visibility_km("6+", "METAR LSGG 140850Z VRB02KT CAVOK 23/12 Q1019") == 10.0
    assert _parse_visibility_km("6+", "METAR LSZB 140850Z 24010KT 9999 BKN020 Q1018") == 10.0
    assert _parse_visibility_km("4", "METAR LSGS 140850Z 24010KT 8000 BKN020 Q1018") == 8.0
    assert _parse_visibility_km("1", "METAR LSGS 140850Z 24010KT 0500 FG Q1018") == 0.5


def test_phenomena_strips_intensity_and_proximity():
    assert _parse_phenomena("-RA BR") == ["RA", "BR"]
    assert _parse_phenomena("+TSRA") == ["TSRA"]
    assert _parse_phenomena("VCSH") == ["SH"]
    assert _parse_phenomena(None) == []


def test_decode_metar_maps_fields_and_ceiling():
    d = {
        "icaoId": "LSGG",
        "rawOb": "LSGG 121220Z 24010KT 9999 BKN012 18/12 Q1018",
        "wdir": 240, "wspd": 10, "wgst": None,
        "visib": "6+",
        "clouds": [{"cover": "FEW", "base": 3000}, {"cover": "BKN", "base": 1200}],
        "wxString": "-RA",
        "altim": 1018, "temp": 18, "dewp": 12,
    }
    m = decode_metar(d)
    assert m.icao == "LSGG"
    assert m.wind_dir_deg == 240
    assert m.wind_speed_kt == 10
    assert m.qnh_hpa == 1018
    assert m.ceiling_ft_agl() == 1200  # lowest BKN/OVC, FEW ignored
    assert "RA" in m.phenomena


def test_decode_metar_handles_vrb_wind():
    m = decode_metar({"icaoId": "LSZB", "rawOb": "x", "wdir": "VRB", "wspd": 3})
    assert m.wind_dir_deg is None
    assert m.wind_speed_kt == 3


async def test_provider_returns_empty_on_network_error():
    # Unreachable base URL -> [] (caller marks weather unavailable), no exception.
    provider = AviationWeatherProvider(base_url="http://127.0.0.1:9/none", timeout=0.5)
    assert await provider.metars(["LSGG"]) == []


# --- audit regressions (v0.17.2) --------------------------------------------

def test_cavok_in_trend_does_not_override_observed_visibility():
    # Bug 1: "BECMG CAVOK" is a forecast; the observation is 3000 m in mist.
    raw = "LSGG 271150Z 24005KT 3000 BR BKN005 08/07 Q1022 BECMG CAVOK"
    assert _parse_visibility_km("2", raw) == 3.0
    m = decode_metar({"icaoId": "LSGG", "rawOb": raw, "visib": "2",
                      "clouds": [{"cover": "BKN", "base": 500}]})
    assert m.visibility_km == 3.0
    assert m.ceiling_ft_agl() == 500


def test_trend_and_remark_groups_ignored_for_visibility():
    assert _parse_visibility_km("1", "LSZB 271150Z 24005KT 0800 FG VV002 Q1022 TEMPO 9999") == 0.8
    assert _parse_visibility_km(None, "LSZB 271150Z 24005KT 4000 BR Q1022 RMK 9999") == 4.0
    assert _parse_visibility_km("6+", "LSZB 271150Z 24005KT 9999NDV SCT040 Q1022") == 10.0


def test_vertical_visibility_decoded_as_ceiling():
    # Bug 2: aviationweather gives cover OVX; the raw VV group gives the height.
    m = decode_metar({"icaoId": "LSZB", "rawOb": "LSZB 271150Z 00000KT 0100 FG VV001 Q1022",
                      "clouds": [{"cover": "OVX", "base": None}]})
    assert m.ceiling_ft_agl() == 100
    m = decode_metar({"icaoId": "LSZB", "rawOb": "LSZB 271150Z 00000KT 0100 FG VV002 Q1022"})
    assert m.ceiling_ft_agl() == 200
    m = decode_metar({"icaoId": "LSZB", "rawOb": "LSZB 271150Z 00000KT 0100 FG VV/// Q1022"})
    assert m.ceiling_ft_agl() is None
    assert m.ceiling_base_unknown()


def test_clouds_reported_flag():
    assert decode_metar({"icaoId": "X", "rawOb": "X 271150Z 24005KT CAVOK Q1022"}).clouds_reported
    assert decode_metar({"icaoId": "X", "rawOb": "X 271150Z 24005KT 9999 NSC Q1022"}).clouds_reported
    assert not decode_metar({"icaoId": "X", "rawOb": "X 271150Z 24005KT 9999 Q1022"}).clouds_reported


def test_vrb_wind_is_flagged_variable():
    m = decode_metar({"icaoId": "LSZB", "rawOb": "LSZB 271150Z VRB03KT CAVOK", "wdir": "VRB",
                      "wspd": 3})
    assert m.wind_variable
    assert m.wind_dir_deg is None


def test_malformed_cloud_base_degrades_to_unknown():
    m = decode_metar({"icaoId": "X", "rawOb": "x", "clouds": [{"cover": "BKN", "base": "abc"}]})
    assert m.ceiling_base_unknown()


async def test_malformed_upstream_items_are_dropped_not_raised(monkeypatch):
    # Bug 8: one malformed record must not crash the whole fetch.
    provider = AviationWeatherProvider()

    async def fake_fetch(kind, icaos):
        return [
            "not a dict",
            {"icaoId": ["LSGG"], "rawOb": "x"},  # icao of wrong type -> ValidationError
            {"icaoId": "LSZB", "rawOb": "LSZB 271150Z 24005KT 9999 FEW040 Q1022",
             "obsTime": 10**20},  # absurd epoch -> no observed time
            {"icaoId": "LSGS", "rawOb": "LSGS 271150Z 24005KT 9999 FEW040 Q1022"},
        ]

    monkeypatch.setattr(provider, "_fetch", fake_fetch)
    metars = await provider.metars(["LSGG", "LSZB", "LSGS"])
    assert [m.icao for m in metars] == ["LSZB", "LSGS"]
    assert metars[0].observed is None
    tafs = await provider.tafs(["LSGG"])
    assert all(t.icao for t in tafs)


def test_decoder_treats_nan_and_inf_strings_as_missing():
    from app.ingest.weather_avwx import _num

    assert _num("nan") is None
    assert _num("inf") is None
    assert _num(float("nan")) is None
    assert _num("12.5") == 12.5
