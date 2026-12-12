"""DATABASE_URL handling: one setting, the right driver for each consumer.

The app runs on async drivers (aiosqlite / asyncpg); Alembic migrations run on
sync drivers (sqlite3 / psycopg2). Hosting providers usually hand out plain
``postgres://`` or ``postgresql://`` URLs, so both directions are normalised.
"""

from __future__ import annotations

import os

DEFAULT_DATABASE_URL = "sqlite+aiosqlite:///./myeasyvfr.db"

_PG_ASYNC = "postgresql+asyncpg://"
_PG_SYNC = "postgresql+psycopg2://"

_ASYNC = {
    "postgres://": _PG_ASYNC,
    "postgresql://": _PG_ASYNC,
    _PG_SYNC: _PG_ASYNC,
    "sqlite://": "sqlite+aiosqlite://",
}
_SYNC = {
    "postgres://": _PG_SYNC,
    "postgresql://": _PG_SYNC,
    _PG_ASYNC: _PG_SYNC,
    "sqlite+aiosqlite://": "sqlite://",
}


def database_url() -> str:
    return os.getenv("DATABASE_URL") or DEFAULT_DATABASE_URL


def _swap(url: str, table: dict[str, str]) -> str:
    for prefix, replacement in table.items():
        if url.startswith(prefix):
            return replacement + url[len(prefix):]
    return url


def to_async_url(url: str) -> str:
    """URL for the app's async engine."""
    return _swap(url, _ASYNC)


def to_sync_url(url: str) -> str:
    """URL for Alembic (sync engine)."""
    return _swap(url, _SYNC)
