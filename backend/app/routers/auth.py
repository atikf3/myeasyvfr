"""Auth endpoints: register, login, me."""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr, field_validator
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ..auth import ratelimit
from ..auth.core import create_access_token, hash_password, verify_password
from ..auth.deps import get_current_user, is_effective_admin
from ..db.models import UserRow
from ..db.session import get_session
from ._responses import unprocessable

router = APIRouter(prefix="/auth", tags=["auth"])


# bcrypt only reads the first 72 bytes (and the library raises on more).
MAX_PASSWORD_BYTES = 72


def _check_password_bytes(value: str) -> str:
    if len(value.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_BYTES} bytes (UTF-8)")
    return value


class _Credentials(BaseModel):
    email: EmailStr
    password: str

    @field_validator("email", mode="after")
    @classmethod
    def _lower_email(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("password", mode="after")
    @classmethod
    def _password_bytes(cls, v: str) -> str:
        return _check_password_bytes(v)


class RegisterRequest(_Credentials):
    pass


class LoginRequest(_Credentials):
    pass


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: str
    email: str


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    responses={
        409: {"description": "Email already registered"},
        422: unprocessable("Validation Error (invalid body or password too short)"),
    },
)
async def register(
    body: RegisterRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TokenResponse:
    ip = ratelimit.client_ip(request)
    ratelimit.enforce(ratelimit.register_ip, ip, "sign-ups from this network")
    # Every attempt counts, successful or not: it also slows email enumeration
    # through the 409 below.
    ratelimit.register_ip.hit(ip)
    existing = (await session.execute(
        select(UserRow).where(func.lower(UserRow.email) == body.email))).scalars().first()
    if existing:
        raise HTTPException(status_code=409, detail="Email already registered")
    if len(body.password) < 8:
        raise HTTPException(status_code=422, detail="Password must be at least 8 characters")
    # bcrypt is CPU-bound (~100 ms): keep the event loop free.
    hashed = await asyncio.to_thread(hash_password, body.password)
    user = UserRow(email=body.email, hashed_password=hashed)
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:  # concurrent sign-up with the same email
        await session.rollback()
        raise HTTPException(status_code=409, detail="Email already registered") from exc
    await session.refresh(user)
    return TokenResponse(
        access_token=create_access_token(user.id),
        user_id=user.id,
        email=user.email,
    )


@router.post("/login", responses={401: {"description": "Invalid credentials"}})
async def login(
    body: LoginRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TokenResponse:
    ip = ratelimit.client_ip(request)
    email_key = body.email
    ratelimit.enforce(ratelimit.login_ip, ip, "login attempts from this network")
    ratelimit.enforce(ratelimit.login_email, email_key, "failed logins for this account")
    ratelimit.login_ip.hit(ip)
    user = (await session.execute(
        select(UserRow).where(func.lower(UserRow.email) == email_key))).scalars().first()
    if not user or not await asyncio.to_thread(
            verify_password, body.password, user.hashed_password):
        ratelimit.login_email.hit(email_key)
        raise HTTPException(status_code=401, detail="Invalid credentials")
    ratelimit.login_email.reset(email_key)
    return TokenResponse(
        access_token=create_access_token(user.id),
        user_id=user.id,
        email=user.email,
    )


@router.get("/me")
async def me(user: Annotated[UserRow, Depends(get_current_user)]) -> dict:
    return {"id": user.id, "email": user.email, "is_admin": is_effective_admin(user)}
