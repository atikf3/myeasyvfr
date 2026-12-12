"""Password hashing and JWT encode/decode.

Library details (PyJWT, bcrypt) stay inside this module: callers only see
`TokenError`, so the auth backend stays swappable (spec section 3).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import bcrypt as _bcrypt
import jwt

from .. import settings

# Raises settings.ConfigError at import (so the app won't start) when no real
# secret is configured outside development. See app/settings.py.
SECRET_KEY = settings.jwt_secret()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "10080"))  # 7 days


class TokenError(Exception):
    """Token is malformed, has a bad signature, is expired, or lacks a subject."""


def hash_password(plain: str) -> str:
    return _bcrypt.hashpw(plain.encode(), _bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return _bcrypt.checkpw(plain.encode(), hashed.encode())


def create_access_token(user_id: str) -> str:
    exp = datetime.now(UTC) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    return jwt.encode({"sub": user_id, "exp": exp}, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> str:
    """Return user_id or raise TokenError."""
    try:
        payload = jwt.decode(
            token, SECRET_KEY, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]}
        )
    except jwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc
    sub = payload.get("sub")
    if not sub:
        raise TokenError("missing sub")
    return sub
