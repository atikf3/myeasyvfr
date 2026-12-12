"""Regression tests for the v0.18.0 robustness fixes (DABS trust, auth, upload, cache).

Spec section 9: an unavailable/unparseable source must read "verify manually",
never OK.
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import respx
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.assemble.sections import dabs as dabs_section
from app.ingest import dabs as dabs_mod
from app.ingest.cache import CachedWeatherProvider, TTLCache, normalise_icaos
from app.ingest.dabs import (
    DABS_TODAY_URL,
    DabsArea,
    DabsResult,
    ParsedDabs,
    SkyBriefingDabsProvider,
    parse_bulletin_date,
    parse_dabs_document,
    validate_parsed,
)
from app.ingest.route_import import MAX_ROUTE_POINTS, parse_route_file
from app.models.briefing import Flag
from app.models.flight import Leg, Route

PDF = (Path(__file__).parent / "fixtures" / "dabs_sample.pdf").read_bytes()
FIXTURE_DAY = date(2026, 6, 19)


def _route(dep="LSGL", dst="LSGG", legs=()):
    # Route requires >= 1 leg; these section-level tests exercise the DABS
    # section directly, so build a valid route and swap the legs in unvalidated.
    r = Route(departure=dep, destination=dst, alternate=None,
              legs=[Leg(from_wp=dep, to_wp=dst, true_course_deg=0, distance_nm=1)],
              cruise_tas_kt=100, cruise_altitude_ft=4500, wind_dir_deg=0, wind_speed_kt=0)
    return r.model_copy(update={"legs": list(legs)})


def _parsed(**kw):
    base = dict(areas=[DabsArea("A1", "0400 - 1800", "GND", "UNL")], bulletin_date=FIXTURE_DAY,  # noqa: C408
                blocks=1, unparsed=0, text_lines=5, raw_chars=100)
    base.update(kw)
    return ParsedDabs(**base)


# ── 1. DABS: unparseable / mis-dated bulletins are never "all clear" ─────────

def test_fixture_bulletin_date_is_parsed():
    parsed = parse_dabs_document(PDF)
    assert parsed.bulletin_date == FIXTURE_DAY
    assert parsed.unparsed == 0
    assert parsed.blocks == 17
    assert validate_parsed(parsed, FIXTURE_DAY) is None


def test_parse_bulletin_date_variants():
    assert parse_bulletin_date("DABS Date: 2026 JUN 19") == date(2026, 6, 19)
    assert parse_bulletin_date("DABS Date:  2026 dec 1") == date(2026, 12, 1)
    assert parse_bulletin_date("nothing here") is None


def test_zero_rows_with_text_is_not_usable():
    assert validate_parsed(_parsed(areas=[], blocks=0), FIXTURE_DAY)
    assert validate_parsed(_parsed(raw_chars=0), FIXTURE_DAY)


def test_high_unparsed_ratio_is_not_usable_but_low_is():
    assert validate_parsed(_parsed(blocks=10, unparsed=3), FIXTURE_DAY)
    assert validate_parsed(_parsed(blocks=40, unparsed=2), FIXTURE_DAY) is None


def test_bulletin_date_mismatch_or_missing_is_not_usable():
    assert "dated 2026-06-19" in validate_parsed(_parsed(), date(2026, 6, 20))
    assert validate_parsed(_parsed(bulletin_date=None), FIXTURE_DAY)
    assert validate_parsed(_parsed(bulletin_date=None), None) is None


@respx.mock
async def test_provider_marks_wrong_day_bulletin_unavailable():
    respx.get(DABS_TODAY_URL).respond(200, content=PDF, headers={"content-type": "application/pdf"})
    res = await SkyBriefingDabsProvider(expected_date=date(2026, 6, 20)).fetch()
    assert res.available is False
    assert res.areas == []
    assert "verify manually" in res.source
    assert "2026-06-19" in res.source
    ok = await SkyBriefingDabsProvider(expected_date=FIXTURE_DAY).fetch()
    assert ok.available is True


@respx.mock
async def test_provider_unparseable_pdf_text_is_unavailable(monkeypatch):
    monkeypatch.setattr(dabs_mod, "parse_dabs_document",
                        lambda _d: _parsed(areas=[], blocks=0))
    respx.get(DABS_TODAY_URL).respond(200, content=PDF, headers={"content-type": "application/pdf"})
    res = await SkyBriefingDabsProvider().fetch()
    assert res.available is False


def test_unparsed_records_keep_section_incomplete():
    res = DabsResult(areas=[DabsArea("A1", "0400 - 1800", "GND", "UNL", "r", (47.4, 8.5), 1.0)],
                     available=True, unparsed_count=1, source="s")
    sec = dabs_section.build_dabs_section(_route(), res)
    assert sec.flag == Flag.INCOMPLETE


# ── 2. far-future ETD: covered in test_api_main.py ───────────────────────────

# ── 3. proximity uses the radius; no-centre areas need a manual check ────────

def test_large_area_whose_edge_reaches_the_route_is_flagged():
    # Centre ~20 NM from LSGL, radius 18 NM -> edge ~2 NM (<= 5): must flag.
    big = DabsArea("LS-R1", "0000 - 2359", "GND", "FL100", "", (46.5453 + 20 / 60, 6.6166), 18.0)
    small = DabsArea("LS-R2", "0000 - 2359", "GND", "FL100", "", (46.5453 + 20 / 60, 6.6166), 1.0)
    sec = dabs_section.build_dabs_section(
        _route("LSGL", "LSGL"), DabsResult(areas=[big, small], available=True, source="s"))
    flags = {i["label"].lstrip("⚠ "): i["flag"] for i in sec.items if "LS-R" in i["label"]}
    assert flags["LS-R1"] == "CAUTION"
    assert flags["LS-R2"] is None
    assert sec.flag == Flag.CAUTION


def test_area_without_centre_is_flagged_for_manual_check():
    nc = DabsArea("LS-R7", "0000 - 2359", "GND", "FL100", "REF AIP")
    sec = dabs_section.build_dabs_section(
        _route(), DabsResult(areas=[nc], available=True, source="s"))
    row = next(i for i in sec.items if "LS-R7" in i["label"])
    assert row["flag"] == "INCOMPLETE"
    assert "NOT checked" in row["note"]
    assert sec.flag == Flag.INCOMPLETE


def test_manual_route_limitation_is_explicit():
    far = DabsArea("A2", "0000 - 2359", "GND", "UNL", "", (47.46, 8.55), 0.5)
    sec = dabs_section.build_dabs_section(
        _route(), DabsResult(areas=[far], available=True, source="s"))
    row = sec.items[0]
    assert row["label"] == "Proximity check limited"
    assert "not along" in row["note"]
    # With full leg coordinates there is nothing to caveat.
    leg = Leg(from_wp="A", to_wp="B", true_course_deg=1, distance_nm=5,
              from_lat=46.5, from_lon=6.6, to_lat=46.6, to_lon=6.7)
    sec = dabs_section.build_dabs_section(
        _route(legs=[leg]), DabsResult(areas=[far], available=True, source="s"))
    assert all(i["label"] != "Proximity check limited" for i in sec.items)


# ── 4/5. auth ────────────────────────────────────────────────────────────────

async def test_password_over_72_bytes_is_422_not_500(client):
    for path in ("/auth/register", "/auth/login"):
        r = await client.post(path, json={"email": "a@example.com", "password": "x" * 73})
        assert r.status_code == 422, path
    # 72 bytes of multi-byte characters is the limit in bytes, not characters.
    r = await client.post("/auth/register",
                          json={"email": "b@example.com", "password": "é" * 37})  # 74 bytes
    assert r.status_code == 422
    r = await client.post("/auth/register",
                          json={"email": "c@example.com", "password": "x" * 72})
    assert r.status_code == 201


async def test_email_is_case_insensitive(client):
    r = await client.post("/auth/register",
                          json={"email": "Pilot@Example.COM", "password": "correct-horse-battery"})
    assert r.status_code == 201
    assert r.json()["email"] == "pilot@example.com"
    dup = await client.post("/auth/register",
                            json={"email": "pilot@example.com", "password": "correct-horse-battery"})
    assert dup.status_code == 409
    login = await client.post("/auth/login",
                              json={"email": "PILOT@example.com", "password": "correct-horse-battery"})
    assert login.status_code == 200


async def test_login_finds_legacy_mixed_case_row(api):
    from app.auth.core import hash_password
    from app.db.models import UserRow

    client, factory = api
    async with factory() as s:
        s.add(UserRow(email="Legacy@Example.com", hashed_password=hash_password("correct-horse-battery")))
        await s.commit()
    r = await client.post("/auth/login",
                          json={"email": "legacy@example.com", "password": "correct-horse-battery"})
    assert r.status_code == 200


def test_migration_0003_rejects_case_duplicates_and_enforces_unique(tmp_path):
    from alembic import command

    from app.db.migrate import alembic_config

    url = f"sqlite:///{tmp_path / 'dupes.db'}"
    cfg = alembic_config(url, configure_logging=False)
    command.upgrade(cfg, "0002")
    engine = create_engine(url)
    with engine.begin() as conn:
        for uid, mail in (("u1", "Dup@example.com"), ("u2", "dup@example.com")):
            conn.execute(text("INSERT INTO users (id, email, hashed_password, created_at, is_admin) "
                              f"VALUES ('{uid}', '{mail}', 'x', '2026-06-18 10:00:00', 0)"))
    with pytest.raises(Exception, match="differing only by case"):
        command.upgrade(cfg, "0003")
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM users WHERE id = 'u2'"))
    command.upgrade(cfg, "0003")
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id, email, hashed_password, created_at, is_admin) "
                          "VALUES ('u3', 'DUP@example.com', 'x', '2026-06-18 10:00:00', 0)"))
    engine.dispose()


# ── 6. route import ──────────────────────────────────────────────────────────

def test_route_import_caps_number_of_points():
    pts = "".join(f'<rtept lat="46.{i % 90:02d}" lon="6.{i % 90:02d}"><name>P{i}</name></rtept>'
                  for i in range(MAX_ROUTE_POINTS + 20))
    gpx = f'<gpx version="1.1"><rte><name>big</name>{pts}</rte></gpx>'.encode()
    with pytest.raises(ValueError, match="maximum"):
        parse_route_file(gpx, "big.gpx")


# ── 7. cache ─────────────────────────────────────────────────────────────────

def test_normalise_icaos_drops_malformed():
    assert normalise_icaos(["lsgl", "LSGG", "lsgl", "../x", "LS", "LSGLX", "12AB", " lszh "]) == [
        "LSGG", "LSGL", "LSZH"]


async def test_cached_weather_never_forwards_malformed_icaos():
    seen: list[list[str]] = []

    class Inner:
        async def metars(self, icaos):
            seen.append(icaos)
            return []

        async def tafs(self, icaos):
            return []

    w = CachedWeatherProvider(Inner(), cache=TTLCache())
    await w.metars(["lsgl", "evil&x=1"])
    assert seen == [["LSGL"]]
    assert await w.metars(["bad!"]) == []
    assert len(seen) == 1  # nothing valid -> no upstream call


async def test_ttl_cache_is_bounded():
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    cache = TTLCache(lambda: clock[0], max_entries=3)

    async def fetch():
        return 1

    for i in range(10):
        clock[0] += timedelta(seconds=1)
        await cache.get_or_fetch(f"k{i}", 1000, fetch)
    assert len(cache._entries) == 3
    assert set(cache._entries) == {"k7", "k8", "k9"}


# ── 8. admin verify requires expected_revision: see test_admin.py ────────────
