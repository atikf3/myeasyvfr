"""NOTAM keyword classification (explainable rules) and its wiring."""

from datetime import UTC, datetime, timedelta

import pytest

from app.assemble.sections.notam import _notam_section, classify_notam
from app.demo import demo_flight
from app.ingest.skybriefing import NotamResult
from app.models.briefing import Flag

ETD = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


@pytest.fixture
def flight():
    f = demo_flight()  # LSGL -> LSGS, alternate LSGG
    return f.model_copy(update={"etd_local": ETD, "use_utc": True})


def _cls(flight, text, **extra):
    return classify_notam({"id": "A1", "summary": text, **extra}, flight, 60)


def test_ad_closed_during_window_at_destination_is_nogo(flight):
    flag, why = _cls(flight, "LSGS AD CLOSED 0600-2100")
    assert flag == Flag.NOGO
    assert "AD CLSD" in why


def test_rwy_closed_during_window_at_departure_is_nogo(flight):
    flag, why = _cls(flight, "LSGL RWY 16/34 CLSD 0900-1100")
    assert flag == Flag.NOGO
    assert "RWY CLSD" in why


def test_closure_outside_window_is_caution(flight):
    flag, why = _cls(flight, "LSGS AD CLSD 0100-0300")
    assert flag == Flag.CAUTION
    assert "outside the flight window" in why


def test_closure_without_parsable_time_is_caution(flight):
    flag, why = _cls(flight, "LSGS AD CLSD UNTIL FURTHER NOTICE")
    assert flag == Flag.CAUTION
    assert "validity time" in why


def test_closure_at_other_aerodrome_is_caution(flight):
    flag, why = _cls(flight, "LSZB AD CLSD 0600-2100")
    assert flag == Flag.CAUTION
    assert "location" in why


def test_explicit_validity_fields_are_used(flight):
    flag, _ = _cls(flight, "LSGS AD CLSD",
                   valid_from=ETD - timedelta(hours=1), valid_to=ETD + timedelta(hours=5))
    assert flag == Flag.NOGO


def test_overnight_window_wrapping_midnight_overlaps(flight):
    flag, _ = _cls(flight, "LSGS AD CLSD 2200-1100")
    assert flag == Flag.NOGO


@pytest.mark.parametrize("text,rule", [
    ("LS-R4 ACT 0800-1200", "R/D/P area active"),
    ("TEMPO RESTRICTED AREA ESTABLISHED", "TEMPO RESTRICTED"),
    ("CRANE 150FT AGL 2NM W LSGL", "OBST"),
    ("OBST LIGHT U/S", "OBST"),
    ("TWY B WIP", "other NOTAM"),
])
def test_other_rules_are_caution_with_rule_named(flight, text, rule):
    flag, why = _cls(flight, text)
    assert flag == Flag.CAUTION
    assert rule in why


def test_section_with_notams_is_at_least_caution_and_lists_rule(flight):
    res = NotamResult(notams=[{"id": "A1", "summary": "TWY B WIP"}],
                      available=True, source="t")
    sec = _notam_section(flight, res, 60)
    assert sec.flag == Flag.CAUTION
    assert sec.items[0]["flag"] == "CAUTION"
    assert "rule:" in sec.items[0]["note"]
    assert "1 NOTAMs" in (sec.note or "")


def test_section_worst_flag_wins(flight):
    res = NotamResult(notams=[{"id": "A1", "summary": "TWY B WIP"},
                              {"id": "A2", "summary": "LSGS AD CLOSED 0600-2100"}],
                      available=True, source="t")
    assert _notam_section(flight, res, 60).flag == Flag.NOGO


def test_empty_available_list_stays_info(flight):
    sec = _notam_section(flight, NotamResult(available=True, source="t"), 60)
    assert sec.flag == Flag.INFO
