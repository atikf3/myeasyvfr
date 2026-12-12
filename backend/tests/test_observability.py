"""Opt-in Sentry error tracking: init gating and the privacy scrub hook.

sentry_sdk.init is replaced with a recorder, so no client is created and nothing
can be sent. The DSN is a dummy .invalid host in any case.
"""

from __future__ import annotations

import sentry_sdk

from app import observability

DUMMY_DSN = "https://public@example.invalid/1"


def _recorder(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(observability.sentry_sdk, "init", lambda **kw: calls.append(kw))
    return calls


def test_unset_dsn_skips_init(monkeypatch):
    calls = _recorder(monkeypatch)
    assert observability.init_sentry("0.14.0", env={}) is False
    assert calls == []
    assert not sentry_sdk.get_client().is_active()


def test_blank_dsn_skips_init(monkeypatch):
    calls = _recorder(monkeypatch)
    assert observability.init_sentry("0.14.0", env={"SENTRY_DSN": "   "}) is False
    assert calls == []


def test_dsn_set_initialises_with_privacy_options(monkeypatch):
    calls = _recorder(monkeypatch)
    env = {"SENTRY_DSN": DUMMY_DSN, "APP_ENV": "development"}
    assert observability.init_sentry("0.14.0", env=env) is True
    assert len(calls) == 1
    kw = calls[0]
    assert kw["dsn"] == DUMMY_DSN
    assert kw["release"] == "0.14.0"
    assert kw["environment"] == "development"  # defaults to APP_ENV
    assert kw["traces_sample_rate"] == 0.0  # errors only by default
    assert kw["send_default_pii"] is False
    assert kw["include_local_variables"] is False
    assert kw["max_request_body_size"] == "never"
    assert kw["before_send"] is observability.scrub_event


def test_environment_and_sample_rate_overrides(monkeypatch):
    calls = _recorder(monkeypatch)
    env = {
        "SENTRY_DSN": DUMMY_DSN,
        "SENTRY_ENVIRONMENT": "staging",
        "SENTRY_TRACES_SAMPLE_RATE": "0.25",
    }
    observability.init_sentry("0.14.0", env=env)
    assert calls[0]["environment"] == "staging"
    assert calls[0]["traces_sample_rate"] == 0.25


def test_production_is_default_environment(monkeypatch):
    calls = _recorder(monkeypatch)
    observability.init_sentry("0.14.0", env={"SENTRY_DSN": DUMMY_DSN})
    assert calls[0]["environment"] == "production"


def test_invalid_sample_rate_falls_back_to_zero(monkeypatch):
    calls = _recorder(monkeypatch)
    for raw in ("abc", "1.5", "-0.1", "nan"):
        observability.init_sentry(
            "0.14.0", env={"SENTRY_DSN": DUMMY_DSN, "SENTRY_TRACES_SAMPLE_RATE": raw}
        )
        assert calls[-1]["traces_sample_rate"] == 0.0, raw


def test_scrub_removes_body_credentials_and_email():
    event = {
        "request": {
            "method": "POST",
            "url": "http://api.test/auth/login",
            "data": {"email": "pilot@example.ch", "password": "hunter22"},
            "cookies": {"session": "abc"},
            "headers": {
                "authorization": "Bearer eyJ.abc.def",
                "cookie": "session=abc",
                "user-agent": "Mozilla/5.0",
                "content-type": "application/json",
            },
        },
        "user": {"id": "42", "email": "pilot@example.ch", "ip_address": "1.2.3.4"},
    }
    out = observability.scrub_event(event, {})
    req = out["request"]
    assert "data" not in req
    assert "cookies" not in req
    assert "authorization" not in req["headers"]
    assert "cookie" not in req["headers"]
    assert req["headers"]["user-agent"] == "Mozilla/5.0"
    assert req["headers"]["content-type"] == "application/json"
    assert out["user"] == {"id": "42"}
    assert "hunter22" not in repr(out)
    assert "pilot@example.ch" not in repr(out)


def test_scrub_handles_list_headers_and_missing_request():
    event = {
        "request": {
            "headers": [["Authorization", "Bearer x"], ["Accept", "*/*"]],
        }
    }
    out = observability.scrub_event(event)
    assert out["request"]["headers"] == [["Accept", "*/*"]]

    assert observability.scrub_event({"message": "boom"}) == {"message": "boom"}
