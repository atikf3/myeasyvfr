"""Admin API: check and maintain the community data without redeploying.

Every route needs an admin (401 not logged in, 403 not admin). The editing,
verification and audit rules live in app/community_docs.py; this module is the
HTTP surface. There is deliberately no route that updates or deletes audit rows.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from .. import community_docs as docs
from ..auth.deps import require_admin
from ..db.models import UserRow
from ..db.session import get_session

router = APIRouter(prefix="/admin", tags=["admin"])

Admin = Annotated[UserRow, Depends(require_admin)]
Session = Annotated[AsyncSession, Depends(get_session)]


class EditBody(BaseModel):
    yaml: str
    note: str = ""  # required, checked in community_docs (clear 422 message)
    expected_revision: int | None = None


class VerifyBody(BaseModel):
    source: str = ""  # required, checked in community_docs
    # Required: verifying vouches for the values the admin *saw*, so it must be
    # refused if the document changed since (409).
    expected_revision: int


class ActionBody(BaseModel):
    note: str | None = None
    expected_revision: int | None = None


@router.get("/documents")
async def list_documents(_admin: Admin, session: Session) -> list[dict]:
    return await docs.list_documents(session)


@router.get("/documents/{kind}/{key}")
async def get_document(kind: str, key: str, _admin: Admin, session: Session) -> dict:
    return await docs.describe_document(session, kind, key)


@router.put("/documents/{kind}/{key}")
async def put_document(kind: str, key: str, body: EditBody, admin: Admin,
                       session: Session) -> dict:
    return await docs.edit_document(
        session, admin, kind, key, yaml_text=body.yaml, note=body.note,
        expected_revision=body.expected_revision)


@router.post("/documents/{kind}/{key}/reset")
async def reset_document(kind: str, key: str, admin: Admin, session: Session,
                         body: ActionBody | None = None) -> dict:
    body = body or ActionBody()
    result = await docs.reset_document(
        session, admin, kind, key, note=body.note, expected_revision=body.expected_revision)
    return result if result is not None else {"kind": kind, "key": key, "deleted": True}


@router.post("/documents/{kind}/{key}/verify")
async def verify_document(kind: str, key: str, body: VerifyBody, admin: Admin,
                          session: Session) -> dict:
    return await docs.verify_document(
        session, admin, kind, key, source=body.source,
        expected_revision=body.expected_revision)


@router.post("/documents/{kind}/{key}/unverify")
async def unverify_document(kind: str, key: str, admin: Admin, session: Session,
                            body: ActionBody | None = None) -> dict:
    body = body or ActionBody()
    return await docs.unverify_document(
        session, admin, kind, key, note=body.note, expected_revision=body.expected_revision)


@router.get("/audit")
async def audit(_admin: Admin, session: Session,
                kind: str | None = None, key: str | None = None,
                limit: Annotated[int, Query(ge=1, le=500)] = 100,
                detail: bool = False) -> list[dict]:
    """Newest first. ``detail=true`` adds the before/after snapshots."""
    return await docs.list_audit(session, kind, key, limit, detail)


@router.get("/export")
async def export(_admin: Admin, session: Session) -> Response:
    """Every override as YAML at its repo path (zip), to commit back to the repo."""
    return Response(
        content=await docs.export_overrides_zip(session),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="myeasyvfr-community-data.zip"'},
    )
