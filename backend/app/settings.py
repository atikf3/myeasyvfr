"""Runtime configuration from environment variables (and an optional backend/.env).

Fail-closed: unless APP_ENV is explicitly a development value, the API refuses
to start without a real JWT secret. A deployment that forgets to configure
itself fails loudly instead of signing tokens with a publicly known secret,
which would let anyone forge a login for any user.

Variables:
  APP_ENV          development | dev | local | test  -> dev conveniences on.
                   Anything else, or unset, is treated as production.
  JWT_SECRET       >= 32 bytes. Required outside development.
  JWT_EXPIRE_MINUTES  token lifetime (default 7 days), read in auth/core.py.
  CORS_ORIGINS     comma-separated browser origins allowed to call the API.
                   Dev default "*" (so an iPad on the LAN works); production
                   default none (fine when the frontend is served same-origin).
  DATABASE_URL     read in db/urls.py (SQLite file by default; postgres:// accepted).
  RATE_LIMIT_ENABLED   login/registration rate limits (default on; 0 = off).
  RATE_LIMIT_LOGIN_IP / RATE_LIMIT_LOGIN_EMAIL / RATE_LIMIT_REGISTER_IP
                   "<count>/<seconds>" (defaults 30/300, 5/900 failures, 5/3600).
  RATE_LIMIT_IP_HEADER  real-client-IP header set by a trusted proxy
                   (CF-Connecting-IP, X-Forwarded-For). Unset = TCP peer.
  ADMIN_EMAILS     DEVELOPMENT ONLY: comma-separated emails (case-insensitive) treated
                   as admins, on top of the users.is_admin column. Refused in
                   production, because sign-up doesn't verify email ownership: anyone
                   could register a listed address first. In production, register the
                   account, then grant it: `python -m app.admin grant <email>`.
  ENGINE_BACKEND   deterministic engine: python (default) | rust | shadow. `rust`
                   uses the PyO3 extension vfr_engine_py (engine-rs/) and falls
                   back to Python per call; `shadow` computes with both, serves
                   Python and reports mismatches. See app/engine/backend.py.

Local development: cp backend/.env.example backend/.env
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_DIR = Path(__file__).resolve().parent.parent
# Never overrides variables already set in the real environment.
load_dotenv(_BACKEND_DIR / ".env", override=False)

DEV_ENVS = frozenset({"development", "dev", "local", "test"})
MIN_SECRET_BYTES = 32  # HS256 key-length minimum (RFC 7518 §3.2)
DEV_JWT_SECRET = "dev-only-insecure-secret-change-in-production"


class ConfigError(RuntimeError):
    """The runtime configuration is unsafe or incomplete; the app must not start."""


def app_env(env: Mapping[str, str] = os.environ) -> str:
    return (env.get("APP_ENV") or "production").strip().lower()


def is_dev(env: Mapping[str, str] = os.environ) -> bool:
    return app_env(env) in DEV_ENVS


def jwt_secret(env: Mapping[str, str] = os.environ) -> str:
    secret = env.get("JWT_SECRET")
    if secret:
        if len(secret.encode()) < MIN_SECRET_BYTES:
            raise ConfigError(
                f"JWT_SECRET is {len(secret.encode())} bytes; it must be at least "
                f"{MIN_SECRET_BYTES}. Generate one with: "
                "python -c 'import secrets; print(secrets.token_urlsafe(48))'"
            )
        return secret
    if is_dev(env):
        return DEV_JWT_SECRET
    raise ConfigError(
        f"JWT_SECRET is not set and APP_ENV={app_env(env)!r} is not a development "
        "environment. For local development: cp backend/.env.example backend/.env "
        "(sets APP_ENV=development). In production, set JWT_SECRET (>= 32 bytes): "
        "python -c 'import secrets; print(secrets.token_urlsafe(48))'"
    )


def cors_origins(env: Mapping[str, str] = os.environ) -> list[str]:
    raw = env.get("CORS_ORIGINS")
    if raw is not None:
        origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
        if "*" in origins and not is_dev(env):
            raise ConfigError(
                "CORS_ORIGINS='*' is only allowed in development. List the frontend "
                "origin(s) explicitly, e.g. CORS_ORIGINS=https://brief.example.ch"
            )
        return origins
    return ["*"] if is_dev(env) else []


# ── Rate limiting (auth/ratelimit.py) ────────────────────────────────────────

def rate_limit_enabled(env: Mapping[str, str] = os.environ) -> bool:
    """RATE_LIMIT_ENABLED=0 turns login/registration limits off (default on)."""
    return (env.get("RATE_LIMIT_ENABLED") or "1").strip().lower() not in {"0", "false", "no", "off"}


def rate_limit(
    name: str, default: tuple[int, int], env: Mapping[str, str] = os.environ
) -> tuple[int, int]:
    """A limit as (count, window_seconds), from e.g. RATE_LIMIT_LOGIN_IP="30/300"."""
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        count, window = (int(part) for part in raw.split("/"))
    except ValueError:
        raise ConfigError(f"{name}={raw!r}: expected '<count>/<seconds>', e.g. '30/300'") from None
    if count < 1 or window < 1:
        raise ConfigError(f"{name}={raw!r}: count and seconds must both be at least 1")
    return count, window


def rate_limit_ip_header(env: Mapping[str, str] = os.environ) -> str | None:
    """Header carrying the real client IP behind a trusted proxy (e.g. CF-Connecting-IP)."""
    return (env.get("RATE_LIMIT_IP_HEADER") or "").strip() or None


def admin_emails(env: Mapping[str, str] = os.environ) -> frozenset[str]:
    """Lower-cased emails that are admins by configuration (ADMIN_EMAILS).

    Development only. Accounts aren't email-verified, so in production whoever
    registers a listed address first would become admin; the setting is
    therefore refused there (fail closed, like JWT_SECRET). Grant admins with
    the CLI instead: ``python -m app.admin grant <email>``.
    """
    raw = env.get("ADMIN_EMAILS") or ""
    emails = frozenset(e.strip().lower() for e in raw.split(",") if e.strip())
    if emails and not is_dev(env):
        raise ConfigError(
            "ADMIN_EMAILS is for development only: accounts aren't email-verified, so "
            "anyone could register a listed address and become admin. Unset it, then "
            "grant admins after they register: python -m app.admin grant <email>"
        )
    return emails


# ── Deterministic engine backend (engine/backend.py) ─────────────────────────

ENGINE_BACKENDS = ("python", "rust", "shadow")


def engine_backend(env: Mapping[str, str] = os.environ) -> str:
    """ENGINE_BACKEND: python (default) | rust | shadow (case-insensitive).

    An unknown value is a configuration error (fail loudly at startup), not a
    silent default: a typo in "shadow" should not quietly disable the check.
    """
    raw = (env.get("ENGINE_BACKEND") or "python").strip().lower()
    if raw not in ENGINE_BACKENDS:
        raise ConfigError(
            f"ENGINE_BACKEND={raw!r}: expected one of {', '.join(ENGINE_BACKENDS)}"
        )
    return raw
