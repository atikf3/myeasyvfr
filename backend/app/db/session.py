"""Async SQLAlchemy engine + session factory.

DATABASE_URL defaults to a SQLite file for zero-config local dev; set it to a
Postgres URL in production (plain ``postgres://`` URLs are accepted and mapped
to asyncpg). The schema is managed by Alembic migrations (app/db/migrate.py),
never created implicitly here.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .urls import database_url, to_async_url

_url = to_async_url(database_url())

# SQLite needs check_same_thread=False; Postgres doesn't care.
_connect_args = {"check_same_thread": False} if _url.startswith("sqlite") else {}

engine = create_async_engine(_url, connect_args=_connect_args, echo=False)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def get_session():
    async with SessionLocal() as session:
        yield session
