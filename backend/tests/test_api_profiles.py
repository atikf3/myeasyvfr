"""Aircraft / minima profile endpoints: listing, CRUD, fork, ownership."""

import pytest

from app.config_loader import get_aircraft_profile

COMMUNITY_ID = "hboji-community"


@pytest.fixture
async def alice(register):
    return await register("alice@example.com")


@pytest.fixture
async def bob(register):
    return await register("bob@example.com")


def _aircraft(reg="HB-TST") -> dict:
    ac = get_aircraft_profile(COMMUNITY_ID).aircraft.model_dump(mode="json")
    ac["registration"] = reg
    return ac


async def _create(client, headers, reg="HB-TST", **extra) -> str:
    r = await client.post(
        "/profiles/aircraft", json={"aircraft": _aircraft(reg), **extra}, headers=headers
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── listing ──────────────────────────────────────────────────────────────────

async def test_anonymous_list_has_only_community(client, alice):
    await _create(client, alice)
    r = await client.get("/profiles/aircraft")
    assert r.status_code == 200
    rows = r.json()
    assert rows
    assert all(p["visibility"] == "community" for p in rows)
    assert COMMUNITY_ID in {p["id"] for p in rows}
    # YAML aliases are de-duplicated
    assert len({p["id"] for p in rows}) == len(rows)


async def test_list_merges_own_private_only(client, alice, bob):
    a_id = await _create(client, alice, "HB-AAA")
    b_id = await _create(client, bob, "HB-BBB")
    mine = {p["id"]: p for p in (await client.get("/profiles/aircraft", headers=alice)).json()}
    assert a_id in mine
    assert b_id not in mine
    assert mine[a_id]["visibility"] == "private"
    assert mine[a_id]["registration"] == "HB-AAA"
    assert mine[a_id]["verified"] is False
    assert COMMUNITY_ID in mine


# ── detail ───────────────────────────────────────────────────────────────────

async def test_community_detail_public(client):
    r = await client.get(f"/profiles/aircraft/{COMMUNITY_ID}")
    assert r.status_code == 200
    body = r.json()
    assert body["visibility"] == "community"
    assert body["verified"] is False
    assert body["aircraft"]["registration"] == "HB-OJI"


async def test_detail_unknown_is_404(client):
    assert (await client.get("/profiles/aircraft/nope")).status_code == 404


async def test_private_detail_owner_vs_others(client, alice, bob):
    pid = await _create(client, alice, source="my AFM")
    r = await client.get(f"/profiles/aircraft/{pid}", headers=alice)
    assert r.status_code == 200
    assert r.json()["aircraft"]["registration"] == "HB-TST"
    assert r.json()["source"] == "my AFM"
    assert (await client.get(f"/profiles/aircraft/{pid}", headers=bob)).status_code == 403
    assert (await client.get(f"/profiles/aircraft/{pid}")).status_code == 403


# ── create ───────────────────────────────────────────────────────────────────

async def test_create_requires_auth(client):
    r = await client.post("/profiles/aircraft", json={"aircraft": _aircraft()})
    assert r.status_code == 401


async def test_create_is_private_and_unverified(client, alice):
    pid = await _create(client, alice)
    body = (await client.get(f"/profiles/aircraft/{pid}", headers=alice)).json()
    assert body["visibility"] == "private"
    assert body["verified"] is False


async def test_create_accepts_bare_aircraft_body(client, alice):
    r = await client.post("/profiles/aircraft", json=_aircraft("HB-BAR"), headers=alice)
    assert r.status_code == 201
    assert r.json()["registration"] == "HB-BAR"


async def test_create_ignores_client_supplied_verified_flag(client, alice):
    pid = await _create(client, alice, verified=True, visibility="community")
    body = (await client.get(f"/profiles/aircraft/{pid}", headers=alice)).json()
    assert body["verified"] is False
    assert body["visibility"] == "private"


async def test_create_invalid_aircraft_is_422(client, alice):
    r = await client.post("/profiles/aircraft", json={"aircraft": {"registration": "X"}},
                          headers=alice)
    assert r.status_code == 422


# ── update ───────────────────────────────────────────────────────────────────

async def test_update_own_profile(client, alice):
    pid = await _create(client, alice)
    r = await client.put(
        f"/profiles/aircraft/{pid}",
        json={"aircraft": _aircraft("HB-NEW"), "source": "edited"},
        headers=alice,
    )
    assert r.status_code == 200
    assert r.json() == {"id": pid, "updated": True}
    body = (await client.get(f"/profiles/aircraft/{pid}", headers=alice)).json()
    assert body["aircraft"]["registration"] == "HB-NEW"
    assert body["source"] == "edited"


async def test_update_source_only_keeps_aircraft(client, alice):
    pid = await _create(client, alice)
    await client.put(f"/profiles/aircraft/{pid}", json={"source": "x"}, headers=alice)
    body = (await client.get(f"/profiles/aircraft/{pid}", headers=alice)).json()
    assert body["aircraft"]["registration"] == "HB-TST"
    assert body["source"] == "x"


async def test_update_other_users_profile_404_and_unchanged(client, alice, bob):
    pid = await _create(client, alice)
    r = await client.put(f"/profiles/aircraft/{pid}", json={"source": "hacked"}, headers=bob)
    assert r.status_code == 404
    assert (await client.get(f"/profiles/aircraft/{pid}", headers=alice)).json()["source"] is None


async def test_update_requires_auth_and_community_not_updatable(client, alice):
    pid = await _create(client, alice)
    assert (await client.put(f"/profiles/aircraft/{pid}", json={})).status_code == 401
    r = await client.put(f"/profiles/aircraft/{COMMUNITY_ID}", json={"source": "x"}, headers=alice)
    assert r.status_code == 404


# ── fork ─────────────────────────────────────────────────────────────────────

async def test_fork_community_creates_private_copy_without_mutating(client, alice):
    before = (await client.get(f"/profiles/aircraft/{COMMUNITY_ID}")).json()
    r = await client.post(f"/profiles/aircraft/{COMMUNITY_ID}/fork", headers=alice)
    assert r.status_code == 201
    fid = r.json()["id"]
    assert r.json()["forked_from"] == COMMUNITY_ID
    assert fid != COMMUNITY_ID

    fork = (await client.get(f"/profiles/aircraft/{fid}", headers=alice)).json()
    assert fork["visibility"] == "private"
    assert fork["verified"] is False
    assert fork["forked_from"] == COMMUNITY_ID
    assert fork["aircraft"] == before["aircraft"]

    # editing the fork leaves the community profile untouched
    ac = _aircraft("HB-FORK")
    await client.put(f"/profiles/aircraft/{fid}", json={"aircraft": ac}, headers=alice)
    after = (await client.get(f"/profiles/aircraft/{COMMUNITY_ID}")).json()
    assert after == before
    assert get_aircraft_profile(COMMUNITY_ID).aircraft.registration == "HB-OJI"


async def test_fork_requires_auth_and_unknown_is_404(client, alice):
    assert (await client.post(f"/profiles/aircraft/{COMMUNITY_ID}/fork")).status_code == 401
    r = await client.post("/profiles/aircraft/nope/fork", headers=alice)
    assert r.status_code == 404


async def test_fork_own_private_profile(client, alice):
    pid = await _create(client, alice)
    r = await client.post(f"/profiles/aircraft/{pid}/fork", headers=alice)
    assert r.status_code == 201
    assert r.json()["forked_from"] == pid


async def test_fork_other_users_private_profile_is_refused(client, alice, bob):
    pid = await _create(client, alice)
    r = await client.post(f"/profiles/aircraft/{pid}/fork", headers=bob)
    assert r.status_code == 404
    # Nothing was copied into bob's account.
    rows = (await client.get("/profiles/aircraft", headers=bob)).json()
    assert all(p.get("forked_from") != pid for p in rows)


async def test_update_invalid_aircraft_is_422_and_keeps_old_data(client, alice):
    pid = await _create(client, alice)
    before = (await client.get(f"/profiles/aircraft/{pid}", headers=alice)).json()
    r = await client.put(f"/profiles/aircraft/{pid}", json={"aircraft": {"registration": "X"}},
                         headers=alice)
    assert r.status_code == 422
    after = (await client.get(f"/profiles/aircraft/{pid}", headers=alice)).json()
    assert after["aircraft"] == before["aircraft"]


# ── delete ───────────────────────────────────────────────────────────────────

async def test_delete_own_profile(client, alice):
    pid = await _create(client, alice)
    assert (await client.delete(f"/profiles/aircraft/{pid}", headers=alice)).status_code == 204
    assert (await client.get(f"/profiles/aircraft/{pid}", headers=alice)).status_code == 404
    assert (await client.delete(f"/profiles/aircraft/{pid}", headers=alice)).status_code == 404


async def test_delete_other_users_or_community_profile(client, alice, bob):
    pid = await _create(client, alice)
    assert (await client.delete(f"/profiles/aircraft/{pid}", headers=bob)).status_code == 404
    assert (await client.get(f"/profiles/aircraft/{pid}", headers=alice)).status_code == 200
    assert (await client.delete(f"/profiles/aircraft/{COMMUNITY_ID}", headers=alice)).status_code == 404
    assert (await client.get(f"/profiles/aircraft/{COMMUNITY_ID}")).status_code == 200
    assert (await client.delete(f"/profiles/aircraft/{pid}")).status_code == 401


# ── minima ───────────────────────────────────────────────────────────────────

async def test_minima_list_and_detail_community(client):
    rows = (await client.get("/profiles/minima")).json()
    assert {"student", "ppl_standard", "ch_vfr_legal"} <= {p["id"] for p in rows}
    d = (await client.get("/profiles/minima/student")).json()
    assert d["thresholds"]["visibility_min_km"] == 10


async def test_minima_detail_unknown_404(client):
    assert (await client.get("/profiles/minima/nope")).status_code == 404


async def test_minima_create_list_detail_ownership(client, alice, bob):
    assert (await client.post("/profiles/minima", json={"name": "x"})).status_code == 401
    r = await client.post(
        "/profiles/minima",
        json={"name": "strict", "thresholds": {"visibility_min_km": 15}},
        headers=alice,
    )
    assert r.status_code == 201
    assert r.json()["name"] == "strict"
    mid = r.json()["id"]

    mine = {p["id"]: p for p in (await client.get("/profiles/minima", headers=alice)).json()}
    assert mine[mid]["visibility"] == "private"
    assert mid not in {p["id"] for p in (await client.get("/profiles/minima", headers=bob)).json()}
    assert mid not in {p["id"] for p in (await client.get("/profiles/minima")).json()}

    d = await client.get(f"/profiles/minima/{mid}", headers=alice)
    assert d.status_code == 200
    assert d.json()["thresholds"] == {"visibility_min_km": 15}
    assert (await client.get(f"/profiles/minima/{mid}", headers=bob)).status_code == 403
    assert (await client.get(f"/profiles/minima/{mid}")).status_code == 403


async def test_minima_create_defaults_empty_thresholds(client, alice):
    mid = (await client.post("/profiles/minima", json={"name": "n"}, headers=alice)).json()["id"]
    d = (await client.get(f"/profiles/minima/{mid}", headers=alice)).json()
    assert d["thresholds"] == {}


async def test_minima_create_missing_name_is_4xx(client, alice):
    r = await client.post("/profiles/minima", json={}, headers=alice)
    assert r.status_code == 422
