"""Opt-in Sentry error tracking for the API.

Nothing is initialised unless SENTRY_DSN is set and non-empty. When it is unset
the SDK is never configured and no network calls are made.

Variables:
  SENTRY_DSN                  enables tracking when non-empty.
  SENTRY_ENVIRONMENT          default: APP_ENV (settings.app_env()).
  SENTRY_TRACES_SAMPLE_RATE   0.0-1.0, default 0.0 (errors only).

Privacy: no default PII, no local variables in stack frames (a `password`
argument would otherwise be captured), no request bodies, and `scrub_event`
removes credential headers, cookies and the user's email before anything leaves
the process.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Any

import sentry_sdk

from . import settings
from .engine.backend import log_divergence

_log = logging.getLogger("myeasyvfr")

# Header names (lower-case) that carry credentials. Dropped from every event.
_SECRET_HEADERS = frozenset({"authorization", "cookie", "set-cookie", "proxy-authorization"})


def scrub_event(event: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Sentry `before_send` hook: strip request bodies, credentials and personal data.

    Pure function on the event dict, so it can be tested without a live client.
    """
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("data", None)
        request.pop("cookies", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            for name in [n for n in headers if str(n).lower() in _SECRET_HEADERS]:
                del headers[name]
        elif isinstance(headers, list):
            request["headers"] = [
                pair for pair in headers
                if not (pair and str(pair[0]).lower() in _SECRET_HEADERS)
            ]

    user = event.get("user")
    if isinstance(user, dict):
        user.pop("email", None)
        user.pop("ip_address", None)

    return event


def _traces_sample_rate(raw: str | None) -> float:
    if raw is None or not raw.strip():
        return 0.0
    try:
        rate = float(raw)
    except ValueError:
        rate = float("nan")
    if not 0.0 <= rate <= 1.0:
        _log.warning("SENTRY_TRACES_SAMPLE_RATE=%r is not in [0, 1]; tracing disabled.", raw)
        return 0.0
    return rate


def init_sentry(version: str, env: Mapping[str, str] = os.environ) -> bool:
    """Initialise Sentry if SENTRY_DSN is set. Returns True when enabled.

    Must run before the FastAPI app is constructed so the integration can hook it.
    """
    dsn = (env.get("SENTRY_DSN") or "").strip()
    if not dsn:
        return False

    environment = (env.get("SENTRY_ENVIRONMENT") or "").strip() or settings.app_env(env)
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=version,
        traces_sample_rate=_traces_sample_rate(env.get("SENTRY_TRACES_SAMPLE_RATE")),
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        before_send=scrub_event,
    )
    _log.info("Sentry error tracking enabled (environment=%s).", environment)
    return True


def report_engine_divergence(function: str, kind: str, detail: str) -> None:
    """Report a Rust-vs-Python engine divergence (ENGINE_BACKEND=shadow).

    ``kind`` is "mismatch" (both engines answered, differently) or "error" (the
    Rust call raised and Python was used). Always a structured warning log; also
    a Sentry warning event when Sentry is initialised. ``detail`` names the
    first differing field and both values: engine numbers and flags only, no
    request data or user identity.
    """
    log_divergence(function, kind, detail)
    if not sentry_sdk.is_initialized():
        return
    with sentry_sdk.new_scope() as scope:
        scope.set_tag("engine.function", function)
        scope.set_tag("engine.divergence", kind)
        scope.set_context("engine", {"function": function, "kind": kind, "detail": detail})
        sentry_sdk.capture_message(f"Rust engine {kind}: {function}", level="warning")
