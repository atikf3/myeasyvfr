"""Saved routes CRUD + ownership."""

import pytest

from app.demo import demo_flight


@pytest.fixture
async def alice(register):
    return await register("alice@example.com")


@pytest.fixture
async def bob(register):
    return await register("bob@example.com")


def _flight(**route_changes) -> dict:
    f = demo_flight().model_dump(mode="json")
    f["route"].update(route_changes)
    return f


async def _save(client, headers, name="LSGL-LSGS", flight=None) -> str:
    r = await client.post(
        "/routes", json={"name": name, "flight": flight or _flight()}, headers=headers
    )
    assert r.status_code == 201, r.text
    assert r.json()["name"] == name
    return r.json()["id"]


async def test_all_endpoints_require_auth(client, alice):
    rid = await _save(client, alice)
    assert (await client.get("/routes")).status_code == 401
    assert (await client.get(f"/routes/{rid}")).status_code == 401
    assert (await client.post("/routes", json={"name": "x", "flight": _flight()})).status_code == 401
    assert (await client.put(f"/routes/{rid}", json={"name": "y"})).status_code == 401
    assert (await client.delete(f"/routes/{rid}")).status_code == 401


async def test_save_list_get_round_trip(client, alice):
    rid = await _save(client, alice)
    rows = (await client.get("/routes", headers=alice)).json()
    assert [r["id"] for r in rows] == [rid]
    assert rows[0]["name"] == "LSGL-LSGS"
    assert rows[0]["created_at"]
    assert rows[0]["updated_at"]
    got = (await client.get(f"/routes/{rid}", headers=alice)).json()
    assert got["name"] == "LSGL-LSGS"
    assert got["flight"]["route"]["departure"] == "LSGL"
    assert got["flight"]["aircraft_profile_id"] == "hboji-community"


async def test_list_only_returns_own_routes(client, alice, bob):
    a = await _save(client, alice, "a")
    b = await _save(client, bob, "b")
    assert [r["id"] for r in (await client.get("/routes", headers=alice)).json()] == [a]
    assert [r["id"] for r in (await client.get("/routes", headers=bob)).json()] == [b]


async def test_other_user_cannot_get_update_or_delete(client, alice, bob):
    rid = await _save(client, alice)
    assert (await client.get(f"/routes/{rid}", headers=bob)).status_code == 404
    assert (await client.put(f"/routes/{rid}", json={"name": "pwn"}, headers=bob)).status_code == 404
    assert (await client.delete(f"/routes/{rid}", headers=bob)).status_code == 404
    got = (await client.get(f"/routes/{rid}", headers=alice)).json()
    assert got["name"] == "LSGL-LSGS"


async def test_unknown_route_404(client, alice):
    assert (await client.get("/routes/nope", headers=alice)).status_code == 404
    assert (await client.put("/routes/nope", json={}, headers=alice)).status_code == 404
    assert (await client.delete("/routes/nope", headers=alice)).status_code == 404


async def test_update_name_and_flight(client, alice):
    rid = await _save(client, alice)
    r = await client.put(f"/routes/{rid}", json={"name": "renamed"}, headers=alice)
    assert r.status_code == 200
    assert r.json() == {"id": rid, "name": "renamed"}
    assert (await client.get(f"/routes/{rid}", headers=alice)).json()["flight"]["route"]["destination"] == "LSGS"

    r = await client.put(
        f"/routes/{rid}", json={"flight": _flight(destination="LSZB")}, headers=alice
    )
    assert r.status_code == 200
    got = (await client.get(f"/routes/{rid}", headers=alice)).json()
    assert got["name"] == "renamed"  # untouched by flight-only update
    assert got["flight"]["route"]["destination"] == "LSZB"


async def test_update_bumps_updated_at(client, alice):
    rid = await _save(client, alice)
    before = (await client.get("/routes", headers=alice)).json()[0]
    await client.put(f"/routes/{rid}", json={"name": "n2"}, headers=alice)
    after = (await client.get("/routes", headers=alice)).json()[0]
    assert after["updated_at"] >= before["updated_at"]
    assert after["created_at"] == before["created_at"]


async def test_delete_then_gone(client, alice):
    rid = await _save(client, alice)
    assert (await client.delete(f"/routes/{rid}", headers=alice)).status_code == 204
    assert (await client.get("/routes", headers=alice)).json() == []
    assert (await client.get(f"/routes/{rid}", headers=alice)).status_code == 404


async def test_save_invalid_flight_is_4xx(client, alice):
    r = await client.post("/routes", json={"name": "bad", "flight": {"route": {}}}, headers=alice)
    assert r.status_code == 422


async def test_save_missing_name_or_flight_is_422(client, alice):
    assert (await client.post("/routes", json={"flight": {}}, headers=alice)).status_code == 422
    assert (await client.post("/routes", json={"name": "x"}, headers=alice)).status_code == 422


async def test_update_invalid_flight_or_blank_name_is_422(client, alice):
    rid = await _save(client, alice)
    r = await client.put(f"/routes/{rid}", json={"flight": {"route": {}}}, headers=alice)
    assert r.status_code == 422
    r = await client.put(f"/routes/{rid}", json={"name": "  "}, headers=alice)
    assert r.status_code == 422
