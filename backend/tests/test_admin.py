"""Admin role, community document overrides, verification and audit (Wave 3).

Safety-relevant: edits must clear verification, verification must name a source
and an admin, and everything leaves an audit row. Test values are obviously fake
and only ever go through the API onto the database overrides; the real YAML
files are never touched.
"""

import io
import json
import zipfile

import pytest
import respx
import yaml
from sqlalchemy import create_engine, text
from sqlmodel import select

from app import admin as admin_cli
from app import community_docs, config_loader, overrides
from app.assemble.briefing import assemble_briefing
from app.db.migrate import upgrade_to_head
from app.db.models import AuditLogRow, CommunityDocumentRow, UserRow
from app.demo import demo_flight
from app.ingest.cache import shared_cache

AC = "hboji-community"
ADMIN = "admin@example.com"
FAKE_SOURCE = "TEST FAKE SOURCE (not a real AFM)"


@pytest.fixture(autouse=True)
def _clean_cache():
    shared_cache.clear()
    yield
    shared_cache.clear()


@pytest.fixture
def admin(register, monkeypatch):
    """Headers of a registered env-admin (ADMIN_EMAILS)."""
    monkeypatch.setenv("ADMIN_EMAILS", ADMIN)

    async def _make():
        return await register(ADMIN)

    return _make


async def _doc(client, h, kind, key):
    r = await client.get(f"/admin/documents/{kind}/{key}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def _edit(client, h, kind, key, mutate, note="test edit", **extra):
    """Fetch the effective YAML, apply mutate(dict), PUT it back."""
    doc = await _doc(client, h, kind, key)
    data = yaml.safe_load(doc["yaml"])
    mutate(data)
    return await client.put(
        f"/admin/documents/{kind}/{key}",
        json={"yaml": yaml.safe_dump(data, sort_keys=False, allow_unicode=True), "note": note,
              "expected_revision": doc["revision"], **extra},
        headers=h)


def _set_source(text_value):
    def _m(d):
        d["source"] = text_value
    return _m


async def _verify(client, h, source=FAKE_SOURCE, **extra):
    if "expected_revision" not in extra:  # required by the API: pass the one we reviewed
        doc = (await client.get(f"/admin/documents/aircraft/{AC}", headers=h)).json()
        extra["expected_revision"] = doc["revision"]
    return await client.post(f"/admin/documents/aircraft/{AC}/verify",
                             json={"source": source, **extra}, headers=h)


async def _audit(factory, **where):
    async with factory() as s:
        q = select(AuditLogRow).order_by(AuditLogRow.id)
        for k, v in where.items():
            q = q.where(getattr(AuditLogRow, k) == v)
        return (await s.execute(q)).scalars().all()


async def _briefing(client, h=None):
    flight = demo_flight().model_dump(mode="json")
    flight["aircraft_profile_id"] = AC
    with respx.mock(assert_all_called=False) as m:
        m.route().respond(500)  # no network: weather/DABS read "unavailable"
        r = await client.post("/briefing", json=flight, headers=h or {})
    assert r.status_code == 200, r.text
    return r.json()


# ── admin role ───────────────────────────────────────────────────────────────

async def test_requires_login_then_admin(client, register):
    assert (await client.get("/admin/documents")).status_code == 401
    bad = await client.get("/admin/documents", headers={"Authorization": "Bearer junk"})
    assert bad.status_code == 401
    user = await register("pilot@example.com")
    assert (await client.get("/admin/documents", headers=user)).status_code == 403
    me = await client.get("/auth/me", headers=user)
    assert me.json()["is_admin"] is False


async def test_every_admin_route_is_guarded(client, register):
    user = await register("pilot@example.com")
    routes = [
        ("GET", "/admin/documents"), ("GET", f"/admin/documents/aircraft/{AC}"),
        ("PUT", f"/admin/documents/aircraft/{AC}"), ("POST", f"/admin/documents/aircraft/{AC}/reset"),
        ("POST", f"/admin/documents/aircraft/{AC}/verify"),
        ("POST", f"/admin/documents/aircraft/{AC}/unverify"),
        ("GET", "/admin/audit"), ("GET", "/admin/export"),
    ]
    for method, url in routes:
        assert (await client.request(method, url, json={})).status_code == 401, url
        assert (await client.request(method, url, json={}, headers=user)).status_code == 403, url


async def test_admin_by_env_is_case_insensitive_and_not_persisted(api, register, monkeypatch):
    client, factory = api
    monkeypatch.setenv("ADMIN_EMAILS", " Other@x.org , ADMIN@Example.COM ")
    h = await register(ADMIN)
    assert (await client.get("/auth/me", headers=h)).json()["is_admin"] is True
    assert (await client.get("/admin/documents", headers=h)).status_code == 200
    async with factory() as s:  # computed per request, never written to the column
        assert (await s.execute(select(UserRow))).scalars().one().is_admin is False
    monkeypatch.delenv("ADMIN_EMAILS")
    assert (await client.get("/admin/documents", headers=h)).status_code == 403


async def test_admin_by_column(api, register):
    client, factory = api
    h = await register("friend@example.com")
    assert (await client.get("/admin/documents", headers=h)).status_code == 403
    async with factory() as s:
        user = (await s.execute(select(UserRow))).scalars().one()
        user.is_admin = True
        s.add(user)
        await s.commit()
    assert (await client.get("/auth/me", headers=h)).json()["is_admin"] is True
    assert (await client.get("/admin/documents", headers=h)).status_code == 200


# ── CLI ──────────────────────────────────────────────────────────────────────

def _cli_db(tmp_path, monkeypatch, emails=("a@example.com", "b@example.com")):
    url = f"sqlite:///{tmp_path / 'cli.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    upgrade_to_head(url, configure_logging=False)
    eng = create_engine(url)
    with eng.begin() as conn:
        for i, e in enumerate(emails):
            conn.execute(text("INSERT INTO users (id, email, hashed_password, created_at) "
                              f"VALUES ('u{i}', '{e}', 'x', '2026-11-27 10:00:00')"))
    return eng


def _run(*argv):
    lines: list[str] = []
    code = admin_cli.run(list(argv), out=lines.append)
    return code, "\n".join(lines)


def test_cli_grant_revoke_list(tmp_path, monkeypatch):
    eng = _cli_db(tmp_path, monkeypatch)
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    assert _run("list") == (0, "No admins.")

    code, out = _run("grant", "A@Example.com")  # case-insensitive
    assert code == 0
    assert "Granted" in out
    with eng.connect() as c:
        assert c.execute(text("SELECT is_admin FROM users WHERE id='u0'")).scalar() in (1, True)
        assert c.execute(text("SELECT is_admin FROM users WHERE id='u1'")).scalar() in (0, False)
    code, out = _run("list")
    assert code == 0
    assert "a@example.com" in out
    assert "b@example.com" not in out
    assert "already an admin" in _run("grant", "a@example.com")[1]

    code, out = _run("revoke", "a@example.com")
    assert code == 0
    assert "Revoked" in out
    assert _run("list") == (0, "No admins.")
    assert "not an admin" in _run("revoke", "a@example.com")[1]

    with eng.connect() as c:
        rows = c.execute(text("SELECT actor_email, actor_id, action, kind, key FROM audit_log "
                              "ORDER BY id")).all()
    assert rows == [("cli", None, "grant", "user", "a@example.com"),
                    ("cli", None, "revoke", "user", "a@example.com")]  # no-ops write nothing


def test_cli_errors_and_env_admins(tmp_path, monkeypatch):
    _cli_db(tmp_path, monkeypatch)
    assert _run("grant", "nobody@example.com")[0] == 1
    assert _run()[0] == 2
    assert _run("grant")[0] == 2
    assert _run("list", "x")[0] == 2
    assert _run("promote", "a@example.com")[0] == 2
    monkeypatch.setenv("ADMIN_EMAILS", "a@example.com,ghost@example.com")
    out = _run("list")[1]
    assert "a@example.com\t(ADMIN_EMAILS)" in out
    assert "ghost@example.com" in out
    _run("grant", "a@example.com")
    assert "still an admin through ADMIN_EMAILS" in _run("revoke", "a@example.com")[1]


def test_cli_without_migrated_schema(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'empty.db'}")
    code, out = _run("list")
    assert code == 1
    assert "python -m app.db.migrate" in out


# ── the real files are valid editor input ────────────────────────────────────

def test_shipped_documents_validate():
    for kind in community_docs.KINDS:
        assert config_loader.file_keys(kind), kind
        for key in config_loader.file_keys(kind):
            config_loader.validate_document(kind, key, config_loader.file_document(kind, key))


def test_store_is_empty_and_yaml_only_without_a_db():
    assert overrides.all_overrides() == []
    p = config_loader.get_aircraft_profile(AC)
    assert p.verified is False
    assert p.verified_by is None


async def test_demo_and_direct_assembly_work_without_a_store():
    from app.config_loader import get_aircraft_profile, get_minima_profile

    with respx.mock(assert_all_called=False) as m:
        m.route().respond(500)
        b = await assemble_briefing(demo_flight(), get_aircraft_profile(AC),
                                    get_minima_profile("student"))
    assert b.demo_data is True


async def test_startup_load_survives_a_broken_db(monkeypatch):
    class Boom:
        def __call__(self):
            raise RuntimeError("no database")

    monkeypatch.setattr("app.db.session.SessionLocal", Boom())
    overrides.replace_all([overrides.Override("links", "default", {})])
    await community_docs.load_store_from_db()
    assert overrides.all_overrides() == []  # fell back to YAML only


# ── listing / reading ────────────────────────────────────────────────────────

async def test_list_and_get_documents(client, admin):
    h = await admin()
    rows = (await client.get("/admin/documents", headers=h)).json()
    got = {(r["kind"], r["key"]): r for r in rows}
    assert {("aircraft", AC), ("club", "LSGL"), ("links", "default"),
            ("frequencies", "default")} <= set(got)
    ac = got[("aircraft", AC)]
    assert ac["source"] == "file"
    assert ac["verified"] is False
    assert ac["revision"] == 0
    assert ac["updated_by"] is None
    assert "HB-OJI" in ac["label"]
    assert got[("club", "LSGL")]["verified"] is None  # only aircraft have verification

    doc = await _doc(client, h, "aircraft", AC)
    assert doc["yaml"] == doc["file_yaml"]
    assert "NOT YET VERIFIED" in doc["file_yaml"]
    assert doc["has_file"] is True
    assert (await client.get("/admin/documents/aircraft/nope", headers=h)).status_code == 404
    assert (await client.get("/admin/documents/pilots/x", headers=h)).status_code == 404
    assert (await client.get("/admin/documents/links/other", headers=h)).status_code == 404


# ── edit ─────────────────────────────────────────────────────────────────────

async def test_edit_changes_effective_config_briefing_and_detail(client, admin):
    h = await admin()
    before = await _briefing(client)
    r = await _edit(client, h, "aircraft", AC, _set_source(FAKE_SOURCE), note="typo fix")
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["source"] == "override"
    assert meta["revision"] == 1
    assert meta["updated_by"] == ADMIN
    assert meta["verified"] is False
    assert FAKE_SOURCE in meta["yaml"]
    assert "verified" not in yaml.safe_load(meta["yaml"])

    assert config_loader.get_aircraft_profile(AC).source == FAKE_SOURCE
    after = await _briefing(client)
    wb = next(s for s in after["sections"] if s["title"] == "Weight & Balance")
    assert FAKE_SOURCE in wb["source"]
    assert after["demo_data"] is True
    assert before["demo_data"] is True
    detail = (await client.get(f"/profiles/aircraft/{AC}")).json()
    assert detail["source"] == FAKE_SOURCE
    assert detail["verified"] is False
    assert detail["visibility"] == "community"
    listed = (await client.get("/profiles/aircraft")).json()
    assert any(p["id"] == AC and p["source"] == FAKE_SOURCE for p in listed)

    # the file is untouched
    assert "ForeFlight" in config_loader.file_document("aircraft", AC)["source"]


async def test_edit_survives_a_restart(api, admin):
    client, factory = api
    h = await admin()
    await _edit(client, h, "aircraft", AC, _set_source(FAKE_SOURCE))
    overrides.clear()
    config_loader.clear_caches()
    assert config_loader.get_aircraft_profile(AC).source != FAKE_SOURCE
    import app.db.session as dbs
    orig, dbs.SessionLocal = dbs.SessionLocal, factory
    try:
        await community_docs.load_store_from_db()
    finally:
        dbs.SessionLocal = orig
    assert config_loader.get_aircraft_profile(AC).source == FAKE_SOURCE


async def test_edit_resets_verification(client, admin):
    h = await admin()
    assert (await _verify(client, h)).status_code == 200
    assert config_loader.get_aircraft_profile(AC).verified is True

    r = await _edit(client, h, "aircraft", AC, _set_source(FAKE_SOURCE + " v2"))
    assert r.status_code == 200
    meta = r.json()
    assert meta["verified"] is False
    assert meta["verified_by"] is None
    assert meta["verified_at"] is None
    assert meta["verified_source"] is None
    p = config_loader.get_aircraft_profile(AC)
    assert p.verified is False
    assert p.verified_by is None
    assert p.verification_line is None
    assert (await _briefing(client))["demo_data"] is True


async def test_edit_requires_note_and_known_document(client, admin):
    h = await admin()
    for note in ("", "   "):
        r = await _edit(client, h, "aircraft", AC, _set_source("x"), note=note)
        assert r.status_code == 422
        assert "note" in r.json()["detail"]
    r = await client.put(f"/admin/documents/aircraft/{AC}", json={"yaml": "a: 1"}, headers=h)
    assert r.status_code == 422
    body = {"yaml": "a: 1", "note": "n"}
    assert (await client.put("/admin/documents/pilots/x", json=body, headers=h)).status_code == 404
    assert (await client.put("/admin/documents/aircraft/HB-NEW", json=body, headers=h)).status_code == 404
    assert (await client.put("/admin/documents/club/lsgs", json=body, headers=h)).status_code == 404
    assert (await client.put("/admin/documents/links/other", json=body, headers=h)).status_code == 404
    assert config_loader.get_aircraft_profile(AC).source != "x"
    assert (await client.get("/admin/audit", headers=h)).json() == []


async def test_invalid_yaml_and_content_return_readable_422(client, admin):
    h = await admin()
    url = f"/admin/documents/aircraft/{AC}"

    async def put(yaml_text):
        return await client.put(url, json={"yaml": yaml_text, "note": "n"}, headers=h)

    r = await put("foo: [unclosed")
    assert r.status_code == 422
    assert r.json()["detail"].startswith("Invalid YAML (line")
    r = await put("- a\n- b\n")
    assert r.status_code == 422
    assert "mapping" in r.json()["detail"]
    r = await put("")
    assert r.status_code == 422
    assert "mapping" in r.json()["detail"]

    r = await put("id: hboji-community\n")  # valid YAML, invalid profile
    assert r.status_code == 422
    assert any("aircraft" in e["loc"] for e in r.json()["detail"])

    good = yaml.safe_load((await _doc(client, h, "aircraft", AC))["yaml"])

    async def put_with(**changes):
        return await put(yaml.safe_dump({**good, **changes}, sort_keys=False))

    r = await put_with(aircraft={**good["aircraft"], "mtow_lb": "heavy"})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["aircraft", "mtow_lb"]
    r = await put_with(id="someone-else")
    assert r.status_code == 422
    assert "id must stay" in r.json()["detail"]
    r = await put_with(visibility="private")
    assert r.status_code == 422
    assert "community" in r.json()["detail"]
    r = await put_with(owner_id="u1")
    assert r.status_code == 422
    for field, value in (("verified", True), ("verified_by", "me@x.org"),
                         ("verified_source", "AFM")):
        r = await put_with(**{field: value})
        assert r.status_code == 422, field
        assert "Verify action" in r.json()["detail"], field

    # nothing was stored by any of the refused edits
    assert overrides.all_overrides() == []
    assert (await client.get("/admin/audit", headers=h)).json() == []
    # an explicit verified: false (as in the YAML file) is fine
    assert (await put_with(verified=False)).status_code == 200


async def test_validation_for_other_kinds(client, admin):
    h = await admin()

    async def put(kind, key, data):
        return await client.put(f"/admin/documents/{kind}/{key}", headers=h,
                                json={"yaml": yaml.safe_dump(data), "note": "n"})

    assert (await put("links", "default", {"weather": [{"label": "x"}]})).status_code == 422
    r = await put("links", "default", {"weatherr": []})
    assert r.status_code == 422
    assert "Unknown link section" in r.json()["detail"]
    assert (await put("links", "default", {"weather": "x"})).status_code == 422
    assert (await put("frequencies", "default",
                      {"emergency": [{"name": "x"}]})).status_code == 422
    assert (await put("frequencies", "default", {"typo": []})).status_code == 422
    r = await put("club", "LSGL", {"club": {"name": "X", "icao_home": "LSGS"}})
    assert r.status_code == 422
    assert "icao_home must be 'LSGL'" in r.json()["detail"]
    r = await put("club", "LSGL", {"club": {"name": "X", "icao_home": "LSGL"},
                                   "sector_procedures": [{"phase": "sideways", "label": "L"}]})
    assert r.status_code == 422
    r = await put("club", "LSGL", {"club": {"name": "X", "icao_home": "LSGL"}, "oops": 1})
    assert r.status_code == 422
    assert overrides.all_overrides() == []


async def test_links_override_keeps_confirm_placeholders_hidden(client, admin):
    from app.assemble.links import _links

    h = await admin()
    marker = "https://example.invalid/fake-test-link"

    def mutate(d):
        d["admin"] = [
            {"label": "FAKE shown", "url": marker, "kind": "tool"},
            {"label": "FAKE hidden", "url": "CONFIRM: fake placeholder", "kind": "tool"},
        ]

    assert (await _edit(client, h, "links", "default", mutate)).status_code == 200
    labels = [link.label for link in _links("admin")]
    assert labels == ["FAKE shown"]
    assert [link.url for link in _links("admin")] == [marker]
    assert "weather" in config_loader.load_resource_links()  # rest still loaded


async def test_frequencies_override_and_reset(client, admin):
    h = await admin()

    def mutate(d):
        d["emergency"][0]["note"] = "FAKE TEST NOTE"

    assert (await _edit(client, h, "frequencies", "default", mutate)).status_code == 200
    assert config_loader.load_frequency_reference()["emergency"][0].note == "FAKE TEST NOTE"
    r = await client.post("/admin/documents/frequencies/default/reset", headers=h)
    assert r.status_code == 200
    assert config_loader.load_frequency_reference()["emergency"][0].note != "FAKE TEST NOTE"


async def test_club_override_and_new_club_icao(client, admin):
    h = await admin()

    def mutate(d):
        d["club"]["name"] = "FAKE TEST CLUB"

    assert (await _edit(client, h, "club", "LSGL", mutate)).status_code == 200
    assert config_loader.load_club_config("LSGL")["club"]["name"] == "FAKE TEST CLUB"
    assert config_loader.load_club_config("lsgl")["club"]["name"] == "FAKE TEST CLUB"

    new = {"club": {"name": "FAKE NEW CLUB", "icao_home": "LSXX"}}
    r = await client.put("/admin/documents/club/LSXX", headers=h,
                         json={"yaml": yaml.safe_dump(new), "note": "new club", "expected_revision": 0})
    assert r.status_code == 200
    assert r.json()["has_file"] is False
    assert config_loader.load_club_config("LSXX")["club"]["name"] == "FAKE NEW CLUB"
    keys = {(d["kind"], d["key"]) for d in (await client.get("/admin/documents", headers=h)).json()}
    assert ("club", "LSXX") in keys

    # resetting an override-only club removes it (and is audited)
    r = await client.post("/admin/documents/club/LSXX/reset", headers=h)
    assert r.status_code == 200
    assert r.json()["deleted"] is True
    assert config_loader.load_club_config("LSXX") == {}
    keys = {(d["kind"], d["key"]) for d in (await client.get("/admin/documents", headers=h)).json()}
    assert ("club", "LSXX") not in keys
    acts = [a["action"] for a in (await client.get("/admin/audit?key=LSXX", headers=h)).json()]
    assert acts == ["reset", "edit"]


async def test_invalid_stored_override_falls_back_to_file(caplog):
    overrides.replace_all([overrides.Override("aircraft", AC, {"id": AC}),
                           overrides.Override("links", "default", {"weather": "bad"}),
                           overrides.Override("frequencies", "default", {"emergency": [{}]}),
                           overrides.Override("club", "LSGL", {"nope": 1})])
    config_loader.clear_caches()
    assert config_loader.get_aircraft_profile(AC).aircraft.registration == "HB-OJI"
    assert "weather" in config_loader.load_resource_links()
    assert config_loader.load_frequency_reference()["emergency"]
    assert config_loader.load_club_config("LSGL")["club"]["icao_home"] == "LSGL"
    assert "Invalid override" in caplog.text


# ── revisions ────────────────────────────────────────────────────────────────

async def test_stale_revision_is_409(client, admin):
    h = await admin()
    url = f"/admin/documents/aircraft/{AC}"
    doc = await _doc(client, h, "aircraft", AC)
    body = {"yaml": doc["yaml"], "note": "n", "expected_revision": doc["revision"]}
    assert (await client.put(url, json=body, headers=h)).status_code == 200
    r = await client.put(url, json=body, headers=h)  # same, now stale
    assert r.status_code == 409
    assert "revision" in r.json()["detail"]
    assert (await _verify(client, h, expected_revision=0)).status_code == 409
    assert (await client.post(url + "/reset", json={"expected_revision": 0},
                              headers=h)).status_code == 409
    # null = no check
    assert (await client.put(url, json={**body, "expected_revision": None},
                             headers=h)).status_code == 200
    assert (await _doc(client, h, "aircraft", AC))["revision"] == 2


async def test_revision_never_repeats_across_a_reset(client, admin):
    h = await admin()
    await _edit(client, h, "aircraft", AC, _set_source("one"))
    stale = (await _doc(client, h, "aircraft", AC))["revision"]
    await client.post(f"/admin/documents/aircraft/{AC}/reset", headers=h)
    r = await _edit(client, h, "aircraft", AC, _set_source("two"), expected_revision=stale)
    assert r.status_code == 409  # fresh doc has revision 2 after edit + reset, not 1
    r = await _edit(client, h, "aircraft", AC, _set_source("two"))
    assert r.status_code == 200
    assert r.json()["revision"] == 3


# ── verification ─────────────────────────────────────────────────────────────

async def test_verify_records_who_when_what_and_shows_in_briefing(api, admin):
    client, factory = api
    h = await admin()
    r = await _verify(client, h, source="  AFM rev. FAKE-1 + weighing report FAKE  ")
    assert r.status_code == 200, r.text
    meta = r.json()
    assert meta["verified"] is True
    assert meta["verified_by"] == ADMIN
    assert meta["verified_source"] == "AFM rev. FAKE-1 + weighing report FAKE"
    assert meta["verified_at"].endswith("+00:00")
    assert meta["source"] == "override"

    p = config_loader.get_aircraft_profile(AC)
    assert p.verified is True
    assert p.usable_for_flight
    day = meta["verified_at"][:10]
    line = f"Verified by {ADMIN} on {day} against AFM rev. FAKE-1 + weighing report FAKE"
    assert p.verification_line == line

    b = await _briefing(client)
    assert b["demo_data"] is False
    wb = next(s for s in b["sections"] if s["title"] == "Weight & Balance")
    assert line in wb["source"]
    assert "ForeFlight" in wb["source"]
    assert "DEMO DATA" not in str(wb.get("note"))

    detail = (await client.get(f"/profiles/aircraft/{AC}")).json()
    assert detail["verified"] is True
    assert detail["verified_by"] == ADMIN
    assert detail["verified_source"] == "AFM rev. FAKE-1 + weighing report FAKE"
    assert detail["verification"] == line
    assert detail["verified_at"][:10] == day

    rows = await _audit(factory, action="verify")
    assert len(rows) == 1
    a = rows[0]
    assert (a.actor_email, a.kind, a.key) == (ADMIN, "aircraft", AC)
    assert a.note == "AFM rev. FAKE-1 + weighing report FAKE"
    assert json.loads(a.before_json)["verified"] is False
    assert json.loads(a.after_json)["verified_by"] == ADMIN

    listed = next(d for d in (await client.get("/admin/documents", headers=h)).json()
                  if d["key"] == AC)
    assert listed["verified"] is True
    assert listed["verified_by"] == ADMIN


async def test_verify_requires_a_source(client, admin):
    h = await admin()
    url = f"/admin/documents/aircraft/{AC}/verify"
    for body in ({}, {"source": ""}, {"source": "   "}):
        r = await client.post(url, json={"expected_revision": 0, **body}, headers=h)
        assert r.status_code == 422, body
        assert "source" in r.json()["detail"], body
    assert config_loader.get_aircraft_profile(AC).verified is False
    assert overrides.all_overrides() == []


async def test_verify_requires_expected_revision(client, admin):
    h = await admin()
    r = await client.post(f"/admin/documents/aircraft/{AC}/verify",
                          json={"source": FAKE_SOURCE}, headers=h)
    assert r.status_code == 422
    assert "expected_revision" in str(r.json())
    assert config_loader.get_aircraft_profile(AC).verified is False


async def test_verify_only_aircraft_and_only_admins(client, admin, register):
    h = await admin()
    for kind, key in (("club", "LSGL"), ("links", "default"), ("frequencies", "default")):
        r = await client.post(f"/admin/documents/{kind}/{key}/verify",
                              json={"source": "x", "expected_revision": 0}, headers=h)
        assert r.status_code == 422
        r = await client.post(f"/admin/documents/{kind}/{key}/unverify", headers=h)
        assert r.status_code == 422
    assert (await client.post("/admin/documents/aircraft/nope/verify", json={"source": "x", "expected_revision": 0},
                              headers=h)).status_code == 404
    user = await register("pilot@example.com")
    assert (await _verify(client, user, expected_revision=0)).status_code == 403
    assert config_loader.get_aircraft_profile(AC).verified is False


async def test_unverify(api, admin):
    client, factory = api
    h = await admin()
    url = f"/admin/documents/aircraft/{AC}/unverify"
    assert (await client.post(url, headers=h)).status_code == 409  # nothing to unverify
    await _verify(client, h)
    r = await client.post(url, json={"note": "found a doubtful arm"}, headers=h)
    assert r.status_code == 200
    assert r.json()["verified"] is False
    assert r.json()["verified_by"] is None
    assert config_loader.get_aircraft_profile(AC).verified is False
    assert (await _briefing(client))["demo_data"] is True
    rows = await _audit(factory, action="unverify")
    assert len(rows) == 1
    assert rows[0].note == "found a doubtful arm"


async def test_reset_restores_the_yaml_and_its_verified_flag(api, admin):
    client, factory = api
    h = await admin()
    await _verify(client, h)
    await _edit(client, h, "aircraft", AC, _set_source(FAKE_SOURCE))
    await _verify(client, h)
    assert config_loader.get_aircraft_profile(AC).verified is True

    r = await client.post(f"/admin/documents/aircraft/{AC}/reset", headers=h,
                          json={"note": "back to the file"})
    assert r.status_code == 200
    meta = r.json()
    assert meta["source"] == "file"
    assert meta["verified"] is False  # YAML value applies
    p = config_loader.get_aircraft_profile(AC)
    assert p.source == config_loader.file_document("aircraft", AC)["source"]
    assert p.verified is False
    assert overrides.all_overrides() == []
    assert (await _briefing(client))["demo_data"] is True
    async with factory() as s:
        assert (await s.execute(select(CommunityDocumentRow))).scalars().all() == []
    rows = await _audit(factory, action="reset")
    assert len(rows) == 1
    assert rows[0].note == "back to the file"
    assert json.loads(rows[0].after_json)["source"] == "file"
    # nothing left to reset
    assert (await client.post(f"/admin/documents/aircraft/{AC}/reset",
                              headers=h)).status_code == 409


async def test_users_still_cannot_verify_private_profiles(client, register):
    h = await register("alice@example.com")
    ac = config_loader.get_aircraft_profile(AC).aircraft.model_dump(mode="json")
    r = await client.post("/profiles/aircraft", headers=h,
                          json={"aircraft": ac, "verified": True})
    pid = r.json()["id"]
    detail = (await client.get(f"/profiles/aircraft/{pid}", headers=h)).json()
    assert detail["verified"] is False
    assert detail["verified_by"] is None
    r = await client.put(f"/profiles/aircraft/{pid}", headers=h,
                         json={"aircraft": ac, "verified": True})
    assert (await client.get(f"/profiles/aircraft/{pid}", headers=h)).json()["verified"] is False


# ── audit ────────────────────────────────────────────────────────────────────

async def test_every_action_is_audited_newest_first(api, admin):
    client, _factory = api
    h = await admin()
    await _edit(client, h, "aircraft", AC, _set_source(FAKE_SOURCE), note="why edit")
    await _verify(client, h)
    await client.post(f"/admin/documents/aircraft/{AC}/unverify", headers=h)
    await client.post(f"/admin/documents/aircraft/{AC}/reset", headers=h)
    await _edit(client, h, "links", "default", lambda d: None, note="touch links")

    log = (await client.get("/admin/audit", headers=h)).json()
    assert [a["action"] for a in log] == ["edit", "reset", "unverify", "verify", "edit"]
    assert [a["kind"] for a in log][:2] == ["links", "aircraft"]
    assert all(a["actor_email"] == ADMIN and a["at"] for a in log)
    assert log[-1]["note"] == "why edit"
    assert "before" not in log[0]

    only = (await client.get(f"/admin/audit?kind=aircraft&key={AC}&limit=2", headers=h)).json()
    assert [a["action"] for a in only] == ["reset", "unverify"]
    assert (await client.get("/admin/audit?kind=links", headers=h)).json()[0]["note"] == "touch links"
    assert (await client.get("/admin/audit?limit=0", headers=h)).status_code == 422

    full = (await client.get(f"/admin/audit?key={AC}&detail=true", headers=h)).json()
    edit = full[-1]
    assert edit["before"]["source"] == "file"
    assert edit["after"]["source"] == "override"
    assert edit["after"]["content"]["source"] == FAKE_SOURCE
    assert edit["after"]["verified"] is False
    # revision = number of audited mutations of the document (it never goes back to 0)
    assert (await _doc(client, h, "aircraft", AC))["revision"] == 4


async def test_no_endpoint_mutates_the_audit_log(api, admin):
    client, factory = api
    h = await admin()
    await _verify(client, h)
    first = (await client.get("/admin/audit", headers=h)).json()[0]
    for method in ("PUT", "PATCH", "DELETE", "POST"):
        for url in ("/admin/audit", f"/admin/audit/{first['id']}"):
            r = await client.request(method, url, json={}, headers=h)
            assert r.status_code in (404, 405), (method, url)
    assert (await client.get("/admin/audit", headers=h)).json()[0]["id"] == first["id"]
    assert len(await _audit(factory)) == 1


async def test_audit_rows_cannot_be_updated_or_deleted_through_the_orm(api, admin):
    client, factory = api
    h = await admin()
    await _verify(client, h)
    async with factory() as s:
        row = (await s.execute(select(AuditLogRow))).scalars().one()
        row.note = "tampered"
        s.add(row)
        with pytest.raises(RuntimeError, match="append-only"):
            await s.commit()
    async with factory() as s:
        row = (await s.execute(select(AuditLogRow))).scalars().one()
        await s.delete(row)
        with pytest.raises(RuntimeError, match="append-only"):
            await s.commit()
    assert len(await _audit(factory)) == 1


# ── export ───────────────────────────────────────────────────────────────────

async def test_export_zip(client, admin, register):
    h = await admin()
    r = await client.get("/admin/export", headers=h)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert zf.namelist() == ["MANIFEST.txt"]  # nothing overridden yet
        assert "No overrides" in zf.read("MANIFEST.txt").decode()

    await _edit(client, h, "aircraft", AC, _set_source(FAKE_SOURCE))
    await _verify(client, h, source="AFM FAKE")
    await _edit(client, h, "club", "LSGL", lambda d: d["club"].update(name="FAKE TEST CLUB"))
    r = await client.get("/admin/export", headers=h)
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        names = set(zf.namelist())
        assert names == {"backend/app/config/aircraft/HBOJI.yaml",
                         "backend/app/config/club/LSGL.yaml", "MANIFEST.txt"}
        text_ac = zf.read("backend/app/config/aircraft/HBOJI.yaml").decode()
        club = yaml.safe_load(zf.read("backend/app/config/club/LSGL.yaml"))
    assert f"# Verified by {ADMIN} on" in text_ac
    assert "against: AFM FAKE" in text_ac
    exported = yaml.safe_load(text_ac)
    assert exported["verified"] is True
    assert exported["verified_by"] == ADMIN
    assert exported["source"] == FAKE_SOURCE
    # the export is itself valid input for the loader
    config_loader._parse_aircraft(exported)
    assert club["club"]["name"] == "FAKE TEST CLUB"

    user = await register("pilot@example.com")
    assert (await client.get("/admin/export", headers=user)).status_code == 403
