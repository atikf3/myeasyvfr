"""Saved routes CRUD (spec section 5b)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ..auth.deps import get_current_user
from ..db.models import SavedRouteRow, UserRow
from ..db.session import get_session
from ..models.flight import FlightRequest
from ._responses import NOT_FOUND
from ._validation import require_str, validate_or_422

router = APIRouter(prefix="/routes", tags=["routes"])

_ROUTE_NOT_FOUND = "Route not found"


@router.get("")
async def list_saved_routes(
    user: Annotated[UserRow, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[dict]:
    rows = (
        await session.execute(select(SavedRouteRow).where(SavedRouteRow.owner_id == user.id))
    ).scalars().all()
    return [{"id": r.id, "name": r.name, "created_at": r.created_at.isoformat(),
             "updated_at": r.updated_at.isoformat()} for r in rows]


@router.get("/{route_id}", responses=NOT_FOUND)
async def get_saved_route(
    route_id: str,
    user: Annotated[UserRow, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    row = await session.get(SavedRouteRow, route_id)
    if not row or row.owner_id != user.id:
        raise HTTPException(status_code=404, detail=_ROUTE_NOT_FOUND)
    return {"id": row.id, "name": row.name, "flight": json.loads(row.flight_json)}


@router.post("", status_code=201)
async def save_route(
    body: dict,
    user: Annotated[UserRow, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    name = require_str(body, "name")
    flight = validate_or_422(FlightRequest, body.get("flight"))
    row = SavedRouteRow(
        owner_id=user.id,
        name=name,
        flight_json=flight.model_dump_json(),
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return {"id": row.id, "name": row.name}


@router.put("/{route_id}", responses=NOT_FOUND)
async def update_saved_route(
    route_id: str,
    body: dict,
    user: Annotated[UserRow, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    row = await session.get(SavedRouteRow, route_id)
    if not row or row.owner_id != user.id:
        raise HTTPException(status_code=404, detail=_ROUTE_NOT_FOUND)
    if "name" in body:
        row.name = require_str(body, "name")
    if "flight" in body:
        row.flight_json = validate_or_422(FlightRequest, body["flight"]).model_dump_json()
    row.updated_at = datetime.now(UTC)
    session.add(row)
    await session.commit()
    return {"id": row.id, "name": row.name}


@router.delete("/{route_id}", status_code=204, responses=NOT_FOUND)
async def delete_saved_route(
    route_id: str,
    user: Annotated[UserRow, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    row = await session.get(SavedRouteRow, route_id)
    if not row or row.owner_id != user.id:
        raise HTTPException(status_code=404, detail=_ROUTE_NOT_FOUND)
    await session.delete(row)
    await session.commit()
