"""Test-session setup.

Runs before any test module imports the app, so the suite is hermetic: dev
conveniences on (APP_ENV=test), regardless of the caller's shell or .env.
"""

import os

os.environ["APP_ENV"] = "test"

import httpx
import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlmodel import SQLModel


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Rate-limit counters are process-wide; start every test from zero."""
    from app.auth import ratelimit

    ratelimit.reset_all()
    yield
    ratelimit.reset_all()


@pytest.fixture(autouse=True)
def _no_leaked_community_overrides():
    """Admin tests fill the process-wide override store; never let it leak."""
    from app import config_loader, overrides

    yield
    overrides.clear()
    config_loader.clear_caches()


# --- shared API fixtures (httpx ASGI client on a throwaway SQLite DB) ---------

@pytest.fixture
async def api(tmp_path):
    """Client wired to a fresh SQLite DB; yields (client, session_factory)."""
    from app.db import models  # noqa: F401  (registers tables)
    from app.db.session import get_session
    from app.main import app

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'api.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c, factory
    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.fixture
async def client(api):
    return api[0]


@pytest.fixture
async def register(client):
    """Factory: register a user, return Authorization headers."""

    async def _register(email: str) -> dict:
        r = await client.post(
            "/auth/register", json={"email": email, "password": "correct-horse-battery"}
        )
        assert r.status_code == 201, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    return _register
