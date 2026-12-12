"""Aircraft and minima profile CRUD (spec section 5b).

Community profiles (from YAML) are always visible.  A logged-in user's private
profiles are merged in.  Fork creates a private copy of a community profile
or of one of the user's own.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ..auth.deps import get_current_user, get_optional_user
from ..config_loader import (
    get_aircraft_profile,
    get_minima_profile,
    load_aircraft_profiles,
    load_minima_profiles,
)
from ..db.models import AircraftProfileRow, MinimaProfileRow, UserRow
from ..db.session import get_session
from ..models.account import AircraftProfile, Visibility
from ..models.aircraft import Aircraft
from ._responses import NOT_FOUND, NOT_FOUND_FORBIDDEN
from ._validation import require_str, require_thresholds, validate_or_422

router = APIRouter(tags=["profiles"])


def _row_to_profile(row: AircraftProfileRow) -> AircraftProfile:
    return AircraftProfile(
        id=row.id,
        aircraft=Aircraft.model_validate(json.loads(row.aircraft_json)),
        visibility=Visibility(row.visibility),
        owner_id=row.owner_id,
        source=row.source,
        forked_from=row.forked_from,
        verified=row.verified,
    )


def _profile_summary(p: AircraftProfile) -> dict:
    return {
        "id": p.id,
        "registration": p.aircraft.registration,
        "type": p.aircraft.type,
        "visibility": p.visibility.value,
        "verified": p.verified,
        "source": p.source,
        "forked_from": p.forked_from,
    }


def _profile_detail(p: AircraftProfile) -> dict:
    return {"id": p.id, "visibility": p.visibility.value, "verified": p.verified,
            "verified_by": p.verified_by,
            "verified_at": p.verified_at.isoformat() if p.verified_at else None,
            "verified_source": p.verified_source,
            "verification": p.verification_line,
            "source": p.source, "forked_from": p.forked_from,
            "aircraft": p.aircraft.model_dump()}


# ── Aircraft profiles ────────────────────────────────────────────────────────


@router.get("/profiles/aircraft")
async def list_aircraft_profiles(
    user: Annotated[UserRow | None, Depends(get_optional_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[dict]:
    # Community profiles from YAML (de-duplicated)
    seen: set[str] = set()
    out: list[dict] = []
    for p in load_aircraft_profiles().values():
        if p.id not in seen:
            seen.add(p.id)
            out.append(_profile_summary(p))

    # User's private DB profiles
    if user:
        rows = (
            await session.execute(
                select(AircraftProfileRow).where(AircraftProfileRow.owner_id == user.id)
            )
        ).scalars().all()
        for row in rows:
            profile = _row_to_profile(row)
            out.append(_profile_summary(profile))

    return out


@router.get("/profiles/aircraft/{profile_id}", responses=NOT_FOUND_FORBIDDEN)
async def get_aircraft_profile_detail(
    profile_id: str,
    user: Annotated[UserRow | None, Depends(get_optional_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    # Try YAML community profiles first
    try:
        p = get_aircraft_profile(profile_id)
        return _profile_detail(p)
    except KeyError:
        pass

    # Try DB
    row = await session.get(AircraftProfileRow, profile_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"Profile '{profile_id}' not found")
    if row.visibility == "private" and (not user or row.owner_id != user.id):
        raise HTTPException(status_code=403, detail="Not your profile")
    return _profile_detail(_row_to_profile(row))


@router.post("/profiles/aircraft", status_code=201)
async def create_aircraft_profile(
    body: dict,
    user: Annotated[UserRow, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    aircraft = validate_or_422(Aircraft, body.get("aircraft", body))
    row = AircraftProfileRow(
        owner_id=user.id,
        visibility="private",
        verified=False,
        source=body.get("source"),
        aircraft_json=aircraft.model_dump_json(),
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return {"id": row.id, "registration": aircraft.registration, "type": aircraft.type}


@router.put("/profiles/aircraft/{profile_id}", responses=NOT_FOUND)
async def update_aircraft_profile(
    profile_id: str,
    body: dict,
    user: Annotated[UserRow, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    row = await session.get(AircraftProfileRow, profile_id)
    if not row or row.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Profile not found or not yours")
    if "aircraft" in body:
        row.aircraft_json = validate_or_422(Aircraft, body["aircraft"]).model_dump_json()
    if "source" in body:
        row.source = body["source"]
    row.updated_at = datetime.now(UTC)
    session.add(row)
    await session.commit()
    return {"id": row.id, "updated": True}


@router.post(
    "/profiles/aircraft/{profile_id}/fork", status_code=201, responses=NOT_FOUND
)
async def fork_aircraft_profile(
    profile_id: str,
    user: Annotated[UserRow, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    # Resolve source (YAML or DB)
    aircraft_json: str
    source_label: str
    try:
        p = get_aircraft_profile(profile_id)
        aircraft_json = p.aircraft.model_dump_json()
        source_label = f"Forked from community profile {profile_id}"
    except KeyError:
        row = await session.get(AircraftProfileRow, profile_id)
        # Someone else's private profile is "not found": forking would copy it.
        if not row or (row.visibility == "private" and row.owner_id != user.id):
            raise HTTPException(status_code=404, detail="Source profile not found")
        aircraft_json = row.aircraft_json
        source_label = f"Forked from {profile_id}"

    fork = AircraftProfileRow(
        owner_id=user.id,
        visibility="private",
        verified=False,
        forked_from=profile_id,
        source=source_label,
        aircraft_json=aircraft_json,
    )
    session.add(fork)
    await session.commit()
    await session.refresh(fork)
    return {"id": fork.id, "forked_from": profile_id}


@router.delete("/profiles/aircraft/{profile_id}", status_code=204, responses=NOT_FOUND)
async def delete_aircraft_profile(
    profile_id: str,
    user: Annotated[UserRow, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    row = await session.get(AircraftProfileRow, profile_id)
    if not row or row.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Profile not found or not yours")
    await session.delete(row)
    await session.commit()


# ── Minima profiles ──────────────────────────────────────────────────────────


@router.get("/profiles/minima")
async def list_minima_profiles(
    user: Annotated[UserRow | None, Depends(get_optional_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[dict]:
    out = [
        {"id": p.id, "name": p.name, "visibility": p.visibility.value}
        for p in load_minima_profiles().values()
    ]
    if user:
        rows = (
            await session.execute(
                select(MinimaProfileRow).where(MinimaProfileRow.owner_id == user.id)
            )
        ).scalars().all()
        for row in rows:
            out.append({"id": row.id, "name": row.name, "visibility": row.visibility})
    return out


@router.get("/profiles/minima/{profile_id}", responses=NOT_FOUND_FORBIDDEN)
async def get_minima_profile_detail(
    profile_id: str,
    user: Annotated[UserRow | None, Depends(get_optional_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    try:
        p = get_minima_profile(profile_id)
        return {"id": p.id, "name": p.name, "visibility": p.visibility.value,
                "thresholds": p.thresholds}
    except KeyError:
        pass
    row = await session.get(MinimaProfileRow, profile_id)
    if not row:
        raise HTTPException(status_code=404, detail="Minima profile not found")
    if row.visibility == "private" and (not user or row.owner_id != user.id):
        raise HTTPException(status_code=403, detail="Not your profile")
    return {"id": row.id, "name": row.name, "visibility": row.visibility,
            "thresholds": json.loads(row.thresholds_json)}


@router.post("/profiles/minima", status_code=201)
async def create_minima_profile(
    body: dict,
    user: Annotated[UserRow, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict:
    row = MinimaProfileRow(
        owner_id=user.id,
        visibility="private",
        name=require_str(body, "name"),
        thresholds_json=json.dumps(require_thresholds(body)),
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return {"id": row.id, "name": row.name}
