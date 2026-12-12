"""Login / registration rate limiting (auth/ratelimit.py)."""

from __future__ import annotations

import pytest

from app import settings
from app.auth import ratelimit
from app.auth.ratelimit import SlidingWindowLimiter
from app.settings import ConfigError

PASSWORD = "correct-horse-battery"


# ── the limiter itself ───────────────────────────────────────────────────────

class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_limiter_allows_up_to_limit_then_reports_wait():
    clock = FakeClock()
    lim = SlidingWindowLimiter(3, 60, clock=clock)
    for _ in range(3):
        assert lim.retry_after("k") is None
        lim.hit("k")
    assert lim.retry_after("k") == 60
    clock.t += 45
    assert lim.retry_after("k") == 15
    assert lim.retry_after("other") is None  # keys are independent


def test_limiter_window_slides():
    clock = FakeClock()
    lim = SlidingWindowLimiter(2, 10, clock=clock)
    lim.hit("k")
    clock.t += 6
    lim.hit("k")
    assert lim.retry_after("k") == 4  # oldest event expires at +10
    clock.t += 4
    assert lim.retry_after("k") is None  # first event fell out of the window
    lim.hit("k")
    assert lim.retry_after("k") == 6


def test_limiter_reset_and_clear():
    lim = SlidingWindowLimiter(1, 60)
    lim.hit("a")
    lim.hit("b")
    lim.reset("a")
    assert lim.retry_after("a") is None
    assert lim.retry_after("b") is not None
    lim.clear()
    assert lim.retry_after("b") is None


def test_limiter_memory_is_bounded(monkeypatch):
    clock = FakeClock()
    lim = SlidingWindowLimiter(1, 60, clock=clock)
    monkeypatch.setattr(SlidingWindowLimiter, "MAX_KEYS", 10)
    for i in range(10):
        lim.hit(f"old{i}")
    clock.t += 61  # all expired: pruned when a new key arrives
    lim.hit("new")
    assert set(lim._events) == {"new"}
    for i in range(20):  # none expired: the oldest half is dropped instead
        lim.hit(f"live{i}")
        clock.t += 1
    assert len(lim._events) <= 10
    assert "live19" in lim._events


# ── settings ─────────────────────────────────────────────────────────────────

def test_rate_limit_settings_parse_and_fail_closed():
    assert settings.rate_limit("X", (30, 300), env={}) == (30, 300)
    assert settings.rate_limit("X", (30, 300), env={"X": "10/60"}) == (10, 60)
    for bad in ("10", "a/b", "0/60", "10/0", "1/2/3"):
        with pytest.raises(ConfigError):
            settings.rate_limit("X", (30, 300), env={"X": bad})
    assert settings.rate_limit_enabled(env={}) is True
    assert settings.rate_limit_enabled(env={"RATE_LIMIT_ENABLED": "off"}) is False
    assert settings.rate_limit_ip_header(env={}) is None
    assert settings.rate_limit_ip_header(env={"RATE_LIMIT_IP_HEADER": " CF-Connecting-IP "}) == "CF-Connecting-IP"


# ── endpoints ────────────────────────────────────────────────────────────────

async def _login(client, email, password, headers=None):
    return await client.post("/auth/login", json={"email": email, "password": password},
                             headers=headers or {})


async def test_failed_logins_lock_the_account_with_retry_after(client, register):
    await register("pilot@example.com")
    for _ in range(5):
        assert (await _login(client, "pilot@example.com", "wrong-password")).status_code == 401
    r = await _login(client, "pilot@example.com", PASSWORD)  # even the right password
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0
    assert "Try again in" in r.json()["detail"]
    # Another account from the same network is unaffected.
    await register("other@example.com")
    assert (await _login(client, "other@example.com", PASSWORD)).status_code == 200


async def test_failed_login_counter_ignores_email_case(client, register):
    await register("pilot@example.com")
    for i in range(5):
        email = "PILOT@example.com" if i % 2 else "pilot@example.com"
        await _login(client, email, "wrong-password")
    assert (await _login(client, "pilot@example.com", PASSWORD)).status_code == 429


async def test_successful_login_clears_failures(client, register):
    await register("pilot@example.com")
    for _ in range(4):
        await _login(client, "pilot@example.com", "wrong-password")
    assert (await _login(client, "pilot@example.com", PASSWORD)).status_code == 200
    for _ in range(4):  # a fresh budget of failures
        assert (await _login(client, "pilot@example.com", "wrong-password")).status_code == 401
    assert (await _login(client, "pilot@example.com", PASSWORD)).status_code == 200


async def test_login_per_ip_limit(client, register, monkeypatch):
    monkeypatch.setattr(ratelimit, "login_ip", SlidingWindowLimiter(3, 300))
    await register("pilot@example.com")
    for _ in range(3):
        assert (await _login(client, "pilot@example.com", PASSWORD)).status_code == 200
    r = await _login(client, "pilot@example.com", PASSWORD)
    assert r.status_code == 429
    assert "network" in r.json()["detail"]


async def test_registration_per_ip_limit(client):
    for i in range(5):
        r = await client.post("/auth/register", json={"email": f"u{i}@example.com", "password": PASSWORD})
        assert r.status_code == 201
    r = await client.post("/auth/register", json={"email": "u9@example.com", "password": PASSWORD})
    assert r.status_code == 429
    assert "Retry-After" in r.headers


async def test_registration_conflicts_count_too(client, register):
    """Probing for registered emails (409) spends the same budget."""
    await register("taken@example.com")
    for _ in range(4):
        r = await client.post("/auth/register", json={"email": "taken@example.com", "password": PASSWORD})
        assert r.status_code == 409
    r = await client.post("/auth/register", json={"email": "taken@example.com", "password": PASSWORD})
    assert r.status_code == 429


async def test_ip_header_separates_clients_behind_a_proxy(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_IP_HEADER", "X-Forwarded-For")
    for i in range(5):
        r = await client.post("/auth/register", json={"email": f"a{i}@example.com", "password": PASSWORD},
                              headers={"X-Forwarded-For": "203.0.113.7"})
        assert r.status_code == 201
    blocked = await client.post("/auth/register", json={"email": "a9@example.com", "password": PASSWORD},
                                headers={"X-Forwarded-For": "203.0.113.7"})
    assert blocked.status_code == 429
    # The right-most entry is the one our proxy appended; a forged left part is ignored.
    spoof = await client.post("/auth/register", json={"email": "b@example.com", "password": PASSWORD},
                              headers={"X-Forwarded-For": "1.2.3.4, 203.0.113.7"})
    assert spoof.status_code == 429
    other = await client.post("/auth/register", json={"email": "c@example.com", "password": PASSWORD},
                              headers={"X-Forwarded-For": "198.51.100.2"})
    assert other.status_code == 201


async def test_header_ignored_when_not_configured(client):
    for i in range(5):
        await client.post("/auth/register", json={"email": f"d{i}@example.com", "password": PASSWORD},
                          headers={"X-Forwarded-For": f"10.0.0.{i}"})
    r = await client.post("/auth/register", json={"email": "d9@example.com", "password": PASSWORD},
                          headers={"X-Forwarded-For": "10.0.0.99"})
    assert r.status_code == 429  # all from the same TCP peer


async def test_limits_can_be_disabled(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "0")
    for i in range(7):
        r = await client.post("/auth/register", json={"email": f"e{i}@example.com", "password": PASSWORD})
        assert r.status_code == 201
