"""Schema migrations — one entry point for the container and local development.

    python -m app.db.migrate        upgrade the database to the latest revision

The container entrypoint runs this before starting the API. In development the
API also runs it on startup (single process), so a fresh checkout needs no
extra step. In production the API never changes the schema itself: with
several workers that would race, so the entrypoint does it once.

Adoption: databases created before migrations existed (SQLModel.create_all,
up to v0.9.8) have the tables but no alembic_version. They match the baseline
revision exactly, so they are stamped at the baseline and then upgraded.
"""

from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

from .urls import database_url, to_sync_url

BACKEND_DIR = Path(__file__).resolve().parents[2]
BASELINE_REVISION = "0001"

_log = logging.getLogger("myeasyvfr.migrate")


def alembic_config(sync_url: str, *, configure_logging: bool = True) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    # configparser interpolation: a literal % (e.g. in a password) must be doubled.
    cfg.set_main_option("sqlalchemy.url", sync_url.replace("%", "%%"))
    cfg.attributes["configure_logging"] = configure_logging
    return cfg


def head_revision() -> str:
    return ScriptDirectory.from_config(alembic_config("sqlite://")).get_current_head()


def upgrade_to_head(url: str | None = None, *, configure_logging: bool = True) -> None:
    sync_url = to_sync_url(url or database_url())
    cfg = alembic_config(sync_url, configure_logging=configure_logging)

    engine = create_engine(sync_url)
    try:
        with engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
    finally:
        engine.dispose()

    if "alembic_version" not in tables and "users" in tables:
        _log.warning("Pre-migration database found (no alembic_version): "
                     "stamping baseline %s before upgrading.", BASELINE_REVISION)
        command.stamp(cfg, BASELINE_REVISION)
    command.upgrade(cfg, "head")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
    upgrade_to_head()
