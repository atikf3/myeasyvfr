"""FastAPI dependencies for authentication."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from .. import settings
from ..db.models import UserRow
from ..db.session import get_session
from .core import TokenError, decode_token

_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> UserRow:
    if not creds:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        user_id = decode_token(creds.credentials)
    except TokenError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    user = await session.get(UserRow, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


async def get_optional_user(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> UserRow | None:
    if not creds:
        return None
    try:
        user_id = decode_token(creds.credentials)
    except TokenError:
        return None
    return await session.get(UserRow, user_id)


def is_effective_admin(user: UserRow) -> bool:
    """The is_admin column OR an email in ADMIN_EMAILS (checked per request)."""
    return bool(user.is_admin) or user.email.lower() in settings.admin_emails()


async def require_admin(user: Annotated[UserRow, Depends(get_current_user)]) -> UserRow:
    """401 when not logged in (via get_current_user), 403 when not an admin."""
    if not is_effective_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admins only")
    return user
