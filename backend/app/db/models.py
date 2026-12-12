"""SQLModel table definitions for P2 accounts & profiles.

Aircraft and minima profile payloads are stored as JSON blobs so the engine's
Pydantic models stay unchanged — no ORM relationship traversal needed.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy import event
from sqlmodel import Column, Field, SQLModel, String, Text

_USERS_ID = "users.id"


def _now() -> datetime:
    return datetime.now(UTC)


def _uuid() -> str:
    return str(uuid.uuid4())


class UserRow(SQLModel, table=True):
    __tablename__ = "users"
    # Case-insensitive uniqueness (migration 0003). Emails are stored lower-cased
    # by the auth router; this index guards legacy/concurrent rows.
    __table_args__ = (
        sa.Index("ix_users_email_lower", sa.text("lower(email)"), unique=True),
    )

    id: str = Field(default_factory=_uuid, primary_key=True)
    email: str = Field(sa_column=Column(String(254), unique=True, index=True))
    hashed_password: str
    created_at: datetime = Field(default_factory=_now)
    # Admin flag set by `python -m app.admin grant`. The effective admin test is
    # auth.deps.is_effective_admin (this column OR an email in ADMIN_EMAILS).
    is_admin: bool = Field(
        default=False,
        sa_column=Column(sa.Boolean(), nullable=False, server_default=sa.false()),
    )


class AircraftProfileRow(SQLModel, table=True):
    __tablename__ = "aircraft_profiles"

    id: str = Field(default_factory=_uuid, primary_key=True)
    owner_id: str | None = Field(default=None, foreign_key=_USERS_ID, index=True)
    visibility: str = Field(default="private")  # "community" | "private"
    verified: bool = Field(default=False)
    source: str | None = None
    forked_from: str | None = None
    aircraft_json: str = Field(sa_column=Column(Text))
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    @property
    def aircraft_dict(self) -> dict:
        return json.loads(self.aircraft_json)


class MinimaProfileRow(SQLModel, table=True):
    __tablename__ = "minima_profiles"

    id: str = Field(default_factory=_uuid, primary_key=True)
    owner_id: str | None = Field(default=None, foreign_key=_USERS_ID, index=True)
    visibility: str = Field(default="private")
    name: str
    thresholds_json: str = Field(sa_column=Column(Text))
    created_at: datetime = Field(default_factory=_now)

    @property
    def thresholds_dict(self) -> dict:
        return json.loads(self.thresholds_json)


class SavedRouteRow(SQLModel, table=True):
    __tablename__ = "saved_routes"

    id: str = Field(default_factory=_uuid, primary_key=True)
    owner_id: str = Field(foreign_key=_USERS_ID, index=True)
    name: str
    flight_json: str = Field(sa_column=Column(Text))
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    @property
    def flight_dict(self) -> dict:
        return json.loads(self.flight_json)


class CommunityDocumentRow(SQLModel, table=True):
    """Admin override of one YAML-seeded community document (see community_docs.py).

    kind: aircraft | club | links | frequencies. key: profile id, ICAO or "default".
    A row replaces the YAML for that (kind, key); deleting it ("reset to file")
    restores the YAML. `verified*` only apply to aircraft.
    """

    __tablename__ = "community_documents"
    __table_args__ = (sa.UniqueConstraint("kind", "key", name="uq_community_documents_kind_key"),)

    id: str = Field(default_factory=_uuid, primary_key=True)
    kind: str = Field(sa_column=Column(String(32), nullable=False))
    key: str = Field(sa_column=Column(String(128), nullable=False))
    content_json: str = Field(sa_column=Column(Text))
    verified: bool = Field(default=False)
    verified_by: str | None = None
    verified_at: datetime | None = None
    verified_source: str | None = Field(default=None, sa_column=Column(Text))
    updated_by: str
    updated_at: datetime = Field(default_factory=_now)
    revision: int = Field(default=1)

    @property
    def content(self) -> dict:
        return json.loads(self.content_json)


class AuditLogRow(SQLModel, table=True):
    """Append-only record of admin actions. Nothing updates or deletes these rows."""

    __tablename__ = "audit_log"

    id: int | None = Field(default=None, primary_key=True)
    at: datetime = Field(default_factory=_now, sa_column=Column(sa.DateTime(timezone=True), nullable=False, index=True))
    actor_id: str | None = None
    actor_email: str
    action: str  # edit | verify | unverify | reset | grant | revoke
    kind: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    key: str = Field(sa_column=Column(String(254), nullable=False, index=True))
    before_json: str | None = Field(default=None, sa_column=Column(Text))
    after_json: str | None = Field(default=None, sa_column=Column(Text))
    note: str | None = Field(default=None, sa_column=Column(Text))


@event.listens_for(AuditLogRow, "before_update")
@event.listens_for(AuditLogRow, "before_delete")
def _audit_log_is_append_only(*_args) -> None:
    raise RuntimeError("audit_log is append-only: rows can't be updated or deleted")
