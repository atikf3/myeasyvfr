"""Auth flow tests (register / login / me, token validation).

Endpoint-level and JWT-library-agnostic, so they pin behaviour across a swap
of the underlying JWT/password libraries. Each test gets a throwaway SQLite DB.
"""

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.auth import core
from app.db import models  # noqa: F401  (registers tables on SQLModel.metadata)
from app.db.session import get_session
from app.main import app

EMAIL = "pilot@example.com"
PASSWORD = "correct-horse-battery"


@pytest.fixture
async def client(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'auth.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _session_override():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _session_override
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()
    await engine.dispose()


async def _register(client) -> dict:
    r = await client.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 201, r.text
    return r.json()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def test_register_then_me(client):
    body = await _register(client)
    assert body["email"] == EMAIL
    assert body["token_type"] == "bearer"
    r = await client.get("/auth/me", headers=_auth(body["access_token"]))
    assert r.status_code == 200
    assert r.json() == {"id": body["user_id"], "email": EMAIL, "is_admin": False}


async def test_login_right_and_wrong_password(client):
    await _register(client)
    ok = await client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert ok.status_code == 200
    me = await client.get("/auth/me", headers=_auth(ok.json()["access_token"]))
    assert me.status_code == 200
    bad = await client.post("/auth/login", json={"email": EMAIL, "password": "wrong-password"})
    assert bad.status_code == 401


async def test_duplicate_register_and_short_password(client):
    await _register(client)
    dup = await client.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})
    assert dup.status_code == 409
    short = await client.post("/auth/register", json={"email": "b@example.com", "password": "short"})
    assert short.status_code == 422


async def test_me_rejects_missing_and_garbage_tokens(client):
    assert (await client.get("/auth/me")).status_code == 401
    assert (await client.get("/auth/me", headers=_auth("not-a-jwt"))).status_code == 401


async def test_me_rejects_token_signed_with_other_secret(client, monkeypatch):
    body = await _register(client)
    monkeypatch.setattr(core, "SECRET_KEY", "a-completely-different-secret-of-sufficient-length")
    forged = core.create_access_token(body["user_id"])
    monkeypatch.undo()
    assert (await client.get("/auth/me", headers=_auth(forged))).status_code == 401


async def test_me_rejects_expired_token(client, monkeypatch):
    body = await _register(client)
    monkeypatch.setattr(core, "ACCESS_TOKEN_EXPIRE_MINUTES", -1)
    expired = core.create_access_token(body["user_id"])
    monkeypatch.undo()
    assert (await client.get("/auth/me", headers=_auth(expired))).status_code == 401


async def test_me_rejects_token_for_unknown_user(client):
    token = core.create_access_token("no-such-user")
    assert (await client.get("/auth/me", headers=_auth(token))).status_code == 401


def test_token_round_trip_and_password_hashing():
    assert core.decode_token(core.create_access_token("user-123")) == "user-123"
    hashed = core.hash_password(PASSWORD)
    assert hashed != PASSWORD
    assert core.verify_password(PASSWORD, hashed)
    assert not core.verify_password("wrong", hashed)
