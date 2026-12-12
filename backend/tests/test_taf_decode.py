"""TAF decoder tests (spec section 7.1; audit bug 1: the TAF used to be kept
as raw text only, with its trend hard-coded to None)."""

from datetime import UTC, datetime

import pytest

from app.ingest.weather_avwx import decode_taf, parse_taf_groups

TAF_RAW = ("TAF LSGG 281100Z 2812/2918 24008KT 9999 SCT040 BECMG 2814/2816 30015G28KT "
           "TEMPO 2815/2820 3000 +TSRA BKN015CB FM290300 VRB03KT 0800 FG VV002 "
           "PROB30 TEMPO 2903/2906 0200 FZFG PROB40 2910/2912 CAVOK TX10/2813Z")


def _z(day, hour, minute=0):
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


def _groups(raw=TAF_RAW, ref=None):
    return parse_taf_groups(raw, ref or _z(28, 11))[0]


def test_decode_taf_group_kinds():
    t = decode_taf({"icaoId": "LSGG", "rawTAF": TAF_RAW, "issueTime": "2026-11-28T11:00:00Z"})
    assert [g.kind for g in t.groups] == ["BASE", "BECMG", "TEMPO", "FM", "TEMPO", "PROB"]


def test_decode_taf_group_labels():
    assert [g.label for g in _groups()] == [
        "BASE 2812/2918", "BECMG 2814/2816", "TEMPO 2815/2820", "FM290300",
        "PROB30 TEMPO 2903/2906", "PROB40 2910/2912"]


def test_decode_taf_validity():
    t = decode_taf({"icaoId": "LSGG", "rawTAF": TAF_RAW, "issueTime": "2026-11-28T11:00:00Z"})
    assert t.valid_from == _z(28, 12)
    assert t.valid_to == _z(29, 18)


def test_decode_taf_segments_run_to_the_next_fm():
    groups = _groups()
    assert groups[0].valid_to == _z(29, 3)  # BASE ends at FM290300
    assert groups[3].valid_from == _z(29, 3)
    assert groups[3].valid_to == _z(29, 18)  # the last FM runs to the TAF end


def test_decode_taf_change_group_periods():
    groups = _groups()
    assert groups[1].valid_from == _z(28, 14)
    assert groups[1].valid_to == _z(28, 16)


def test_decode_taf_base_elements():
    base = _groups()[0]
    assert base.visibility_km == 10.0
    assert base.wind_dir_deg == 240
    assert base.clouds_reported


def test_decode_taf_change_group_states_only_what_changes():
    becmg = _groups()[1]
    assert becmg.wind_gust_kt == 28
    assert becmg.visibility_km is None
    assert becmg.clouds_reported is False
    assert becmg.phenomena_reported is False


def test_decode_taf_tempo_weather_and_ceiling():
    tempo = _groups()[2]
    assert tempo.phenomena == ["TSRA"]
    assert tempo.ceiling_ft_agl() == 1500
    assert tempo.visibility_km == 3.0


def test_decode_taf_vertical_visibility_and_vrb():
    fm = _groups()[3]
    assert fm.wind_variable
    assert fm.ceiling_ft_agl() == 200  # VV002


def test_decode_taf_probabilities():
    groups = _groups()
    assert groups[4].probability == 30
    assert groups[5].probability == 40


def test_decode_taf_cavok_states_sky_and_weather():
    prob = _groups()[5]
    assert prob.visibility_km == 10.0
    assert prob.phenomena_reported
    assert prob.clouds_reported


def test_decode_taf_nsw_ends_the_weather():
    groups = _groups("TAF LSZH 281100Z 2812/2912 24005KT 6000 -RA BKN020 BECMG 2814/2816 NSW")
    assert groups[1].phenomena_reported
    assert groups[1].phenomena == []


def test_decode_taf_mps_wind_in_knots():
    groups = _groups("TAF UUEE 281100Z 2812/2912 24005MPS 9999 SCT020")
    assert groups[0].wind_speed_kt == 10


def test_decode_taf_month_rollover():
    _, validity = parse_taf_groups("TAF LSGG 302300Z 0100/0206 VRB02KT CAVOK",
                                   datetime(2026, 11, 30, 23, tzinfo=UTC))
    assert validity == (datetime(2026, 12, 1, 0, tzinfo=UTC),
                        datetime(2026, 12, 2, 6, tzinfo=UTC))


def test_decode_taf_hour_24_is_midnight():
    _, validity = parse_taf_groups("TAF LSGG 281100Z 2812/2824 CAVOK", _z(28, 11))
    assert validity[1] == _z(29, 0)


@pytest.mark.parametrize("raw", ["", "TAF", "TAF LSGG NIL", "TAF LSGG 281100Z 2812/2912 CNL"])
def test_decode_taf_empty_nil_or_cancelled_has_no_groups(raw):
    t = decode_taf({"icaoId": "LSGG", "rawTAF": raw, "issueTime": "2026-11-28T11:00:00Z"})
    assert t.groups == []


@pytest.mark.parametrize("raw", ["TAF LSGG 281100Z garbled 24008KT",
                                 "TAF LSGG 281100Z 2812/2912 24008KT TEMPO 3000",
                                 "TAF LSGG 281100Z 2812/2912 CAVOK FM283099 9999"])
def test_decode_malformed_taf_keeps_no_groups(raw):
    t = decode_taf({"icaoId": "LSGG", "rawTAF": raw, "issueTime": "2026-11-28T11:00:00Z"})
    assert t.groups == []


def test_decode_malformed_taf_keeps_the_raw_text():
    raw = "TAF LSGG 281100Z garbled 24008KT"
    t = decode_taf({"icaoId": "LSGG", "rawTAF": raw, "issueTime": "2026-11-28T11:00:00Z"})
    assert t.raw == raw


def test_decode_taf_without_reference_time_has_no_groups():
    assert decode_taf({"icaoId": "LSGG", "rawTAF": TAF_RAW}).groups == []


def test_decode_taf_with_provider_epoch_validity():
    t = decode_taf({"icaoId": "LSGG", "rawTAF": "TAF LSGG 270800Z 2709/2809 24008KT CAVOK",
                    "issueTime": "2026-11-27T08:00:00Z", "validTimeFrom": 1795849200,
                    "validTimeTo": 1795935600})
    assert t.valid_from == datetime(2026, 11, 27, 9, tzinfo=UTC)
    assert t.groups[0].valid_to == datetime(2026, 11, 28, 9, tzinfo=UTC)
