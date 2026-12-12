"""Alembic migrations (app/db/migrate.py, migrations/).

The key guard is drift detection: after `upgrade head`, the live schema must
match the SQLModel models exactly, so a model change without a migration fails
here. Runs on SQLite always; also on Postgres when MYEASYVFR_TEST_POSTGRES_URL
points at an empty, disposable database.
"""

import os

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlmodel import SQLModel

from app.db import models  # noqa: F401  (registers tables)
from app.db.migrate import (
    BASELINE_REVISION,
    alembic_config,
    head_revision,
    upgrade_to_head,
)
from app.db.urls import to_async_url, to_sync_url

TABLES = {"users", "aircraft_profiles", "minima_profiles", "saved_routes",
          "community_documents", "audit_log"}


def _schema_diff(sync_url: str) -> list:
    engine = create_engine(sync_url)
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn, opts={"compare_type": True})
            return compare_metadata(ctx, SQLModel.metadata)
    finally:
        engine.dispose()


def _current_revision(sync_url: str) -> str | None:
    engine = create_engine(sync_url)
    try:
        with engine.connect() as conn:
            return MigrationContext.configure(conn).get_current_revision()
    finally:
        engine.dispose()


def _tables(sync_url: str) -> set[str]:
    engine = create_engine(sync_url)
    try:
        with engine.connect() as conn:
            return set(inspect(conn).get_table_names())
    finally:
        engine.dispose()


def _check_upgrade_and_downgrade(url: str) -> None:
    sync_url = to_sync_url(url)
    upgrade_to_head(url, configure_logging=False)
    assert TABLES <= _tables(sync_url)
    assert _current_revision(sync_url) == head_revision()
    assert _schema_diff(sync_url) == [], "models changed without a migration"

    command.downgrade(alembic_config(sync_url, configure_logging=False), "base")
    assert _tables(sync_url) & TABLES == set()


def test_single_linear_head():
    script = ScriptDirectory.from_config(alembic_config("sqlite://", configure_logging=False))
    assert len(script.get_heads()) == 1
    assert script.get_revision(BASELINE_REVISION) is not None


def test_sqlite_upgrade_matches_models_and_downgrades(tmp_path):
    _check_upgrade_and_downgrade(f"sqlite+aiosqlite:///{tmp_path / 'fresh.db'}")


def test_upgrade_is_idempotent(tmp_path):
    url = f"sqlite:///{tmp_path / 'twice.db'}"
    upgrade_to_head(url, configure_logging=False)
    upgrade_to_head(url, configure_logging=False)
    assert _current_revision(url) == head_revision()


def test_pre_migration_database_is_adopted_with_data_intact(tmp_path):
    """A DB built by SQLModel.create_all (<= v0.9.8) has no alembic_version.

    That schema is exactly the baseline (0001), so it is rebuilt here by running
    0001 and dropping the version table (create_all would now add 0002's tables).
    """
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    command.upgrade(alembic_config(url, configure_logging=False), BASELINE_REVISION)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE alembic_version"))
        conn.execute(text(
            "INSERT INTO users (id, email, hashed_password, created_at) "
            "VALUES ('u1', 'legacy@example.com', 'x', '2026-06-18 10:00:00')"))
    engine.dispose()
    assert "alembic_version" not in _tables(url)

    upgrade_to_head(url, configure_logging=False)

    assert _current_revision(url) == head_revision()
    assert _schema_diff(url) == []
    engine = create_engine(url)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT email FROM users")).scalar_one() == "legacy@example.com"
    engine.dispose()


def test_0002_adds_admin_column_defaulting_to_false_for_existing_users(tmp_path):
    """0002 on a database that already has users: nobody becomes admin."""
    url = f"sqlite:///{tmp_path / 'v1.db'}"
    command.upgrade(alembic_config(url, configure_logging=False), "0001")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO users (id, email, hashed_password, created_at) "
            "VALUES ('u1', 'old@example.com', 'x', '2026-06-18 10:00:00')"))
    engine.dispose()

    upgrade_to_head(url, configure_logging=False)

    engine = create_engine(url)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT is_admin FROM users")).scalar_one() in (0, False)
        assert {"community_documents", "audit_log"} <= set(inspect(conn).get_table_names())
    engine.dispose()
    assert _schema_diff(url) == []


@pytest.mark.skipif(not os.getenv("MYEASYVFR_TEST_POSTGRES_URL"),
                    reason="set MYEASYVFR_TEST_POSTGRES_URL to an empty, disposable Postgres DB")
def test_postgres_upgrade_matches_models_and_downgrades():
    _check_upgrade_and_downgrade(os.environ["MYEASYVFR_TEST_POSTGRES_URL"])


@pytest.mark.parametrize("given, async_url, sync_url", [
    ("postgres://u:p@h:5432/d", "postgresql+asyncpg://u:p@h:5432/d", "postgresql+psycopg2://u:p@h:5432/d"),
    ("postgresql://u@h/d", "postgresql+asyncpg://u@h/d", "postgresql+psycopg2://u@h/d"),
    ("postgresql+asyncpg://u@h/d", "postgresql+asyncpg://u@h/d", "postgresql+psycopg2://u@h/d"),
    ("sqlite+aiosqlite:///./x.db", "sqlite+aiosqlite:///./x.db", "sqlite:///./x.db"),
    ("sqlite:////data/x.db", "sqlite+aiosqlite:////data/x.db", "sqlite:////data/x.db"),
])
def test_url_driver_mapping(given, async_url, sync_url):
    assert to_async_url(given) == async_url
    assert to_sync_url(given) == sync_url
