"""Runtime configuration guardrails (app/settings.py): fail closed outside dev."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import settings
from app.settings import ConfigError

GOOD_SECRET = "x" * 40


def test_unset_app_env_is_production():
    assert settings.app_env({}) == "production"
    assert not settings.is_dev({})
    assert settings.is_dev({"APP_ENV": " Development "})


def test_production_requires_jwt_secret():
    with pytest.raises(ConfigError, match="JWT_SECRET is not set"):
        settings.jwt_secret({})
    with pytest.raises(ConfigError):
        settings.jwt_secret({"APP_ENV": "production", "JWT_SECRET": ""})
    assert settings.jwt_secret({"JWT_SECRET": GOOD_SECRET}) == GOOD_SECRET


def test_short_secret_rejected_everywhere():
    for env in ({"JWT_SECRET": "short"}, {"APP_ENV": "development", "JWT_SECRET": "short"}):
        with pytest.raises(ConfigError, match="at least 32"):
            settings.jwt_secret(env)


def test_dev_falls_back_to_dev_secret():
    assert settings.jwt_secret({"APP_ENV": "development"}) == settings.DEV_JWT_SECRET
    assert len(settings.DEV_JWT_SECRET.encode()) >= settings.MIN_SECRET_BYTES


def test_cors_defaults_and_parsing():
    assert settings.cors_origins({"APP_ENV": "development"}) == ["*"]
    assert settings.cors_origins({}) == []
    assert settings.cors_origins(
        {"CORS_ORIGINS": " https://a.example/ , https://b.example ,"}
    ) == ["https://a.example", "https://b.example"]
    with pytest.raises(ConfigError, match="only allowed in development"):
        settings.cors_origins({"CORS_ORIGINS": "*"})
    assert settings.cors_origins({"APP_ENV": "dev", "CORS_ORIGINS": "*"}) == ["*"]


def _import_app(env_overrides: dict) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("APP_ENV", "JWT_SECRET", "CORS_ORIGINS")}
    env.update(env_overrides)
    return subprocess.run(
        [sys.executable, "-c", "import app.main"],
        cwd=Path(__file__).resolve().parent.parent,
        env=env, capture_output=True, text=True, timeout=60, check=False,
    )


def test_app_refuses_to_start_in_production_without_secret():
    # Explicit (even empty) values are never overridden by a developer's .env.
    r = _import_app({"APP_ENV": "production", "JWT_SECRET": "", "CORS_ORIGINS": ""})
    assert r.returncode != 0
    assert "ConfigError" in r.stderr
    assert "JWT_SECRET is not set" in r.stderr


def test_app_starts_in_production_with_secret():
    r = _import_app({"APP_ENV": "production", "JWT_SECRET": GOOD_SECRET, "CORS_ORIGINS": ""})
    assert r.returncode == 0, r.stderr


def test_admin_emails_parsed_in_development():
    from app.settings import admin_emails

    env = {"APP_ENV": "development", "ADMIN_EMAILS": " A@x.org , b@y.org ,"}
    assert admin_emails(env) == {"a@x.org", "b@y.org"}
    assert admin_emails({"APP_ENV": "test"}) == frozenset()


def test_admin_emails_refused_in_production():
    """Sign-up doesn't verify emails: an env admin list would be claimable."""
    import pytest

    from app.settings import ConfigError, admin_emails

    with pytest.raises(ConfigError, match="development only"):
        admin_emails({"ADMIN_EMAILS": "friend@example.com"})  # APP_ENV unset = production
    with pytest.raises(ConfigError):
        admin_emails({"APP_ENV": "production", "ADMIN_EMAILS": "friend@example.com"})
    assert admin_emails({"APP_ENV": "production", "ADMIN_EMAILS": " "}) == frozenset()
