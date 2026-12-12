"""In-process rate limiting for login and registration.

Sliding-window counters kept in memory. That is enough for the deployment we
have: one uvicorn worker per API container (see backend/Dockerfile). With
several workers or replicas each keeps its own counters, so the effective limit
multiplies; move the counters to a shared store (Redis, Postgres) then.

Rules (defaults, overridable through settings.py):
  - login, per client IP:        30 attempts / 5 min   (slows password spraying)
  - login, per email, failures:  5 failures / 15 min   (slows guessing one account;
                                 a successful login clears that email's counter)
  - register, per client IP:     5 accounts / hour

The client IP is the TCP peer, unless RATE_LIMIT_IP_HEADER names a header set
by a trusted reverse proxy (see client_ip()).
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable

from fastapi import HTTPException, Request

from .. import settings


class SlidingWindowLimiter:
    """At most ``limit`` events per ``window_s`` seconds, per key."""

    # Bound memory under a flood of distinct keys (e.g. random emails).
    MAX_KEYS = 50_000

    def __init__(self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic):
        self.limit = limit
        self.window_s = window_s
        self._clock = clock
        self._events: dict[str, deque[float]] = {}

    def _window(self, key: str, now: float) -> deque[float]:
        q = self._events.get(key)
        if q is None:
            if len(self._events) >= self.MAX_KEYS:
                self._prune(now)
            q = self._events[key] = deque()
        while q and now - q[0] >= self.window_s:
            q.popleft()
        return q

    def _prune(self, now: float) -> None:
        for key in [k for k, q in self._events.items() if not q or now - q[-1] >= self.window_s]:
            del self._events[key]
        if len(self._events) >= self.MAX_KEYS:  # still full: drop the oldest half
            for key in sorted(self._events, key=lambda k: self._events[k][-1])[: self.MAX_KEYS // 2]:
                del self._events[key]

    def retry_after(self, key: str) -> int | None:
        """Seconds until ``key`` may act again, or None if it may act now."""
        now = self._clock()
        q = self._window(key, now)
        if len(q) < self.limit:
            return None
        return max(1, math.ceil(self.window_s - (now - q[0])))

    def hit(self, key: str) -> None:
        now = self._clock()
        self._window(key, now).append(now)

    def reset(self, key: str) -> None:
        self._events.pop(key, None)

    def clear(self) -> None:
        self._events.clear()


login_ip = SlidingWindowLimiter(*settings.rate_limit("RATE_LIMIT_LOGIN_IP", (30, 300)))
login_email = SlidingWindowLimiter(*settings.rate_limit("RATE_LIMIT_LOGIN_EMAIL", (5, 900)))
register_ip = SlidingWindowLimiter(*settings.rate_limit("RATE_LIMIT_REGISTER_IP", (5, 3600)))


def reset_all() -> None:
    """Forget every counter (tests, or after a config change)."""
    for limiter in (login_ip, login_email, register_ip):
        limiter.clear()


def client_ip(request: Request) -> str:
    """The client's IP address, for per-IP limits.

    Behind a reverse proxy every request comes from the proxy, so per-IP limits
    would throttle everyone together. Set RATE_LIMIT_IP_HEADER to the header your
    proxy sets: "CF-Connecting-IP" behind Cloudflare, or "X-Forwarded-For" (the
    right-most entry is used: the one your proxy appended, which the client
    cannot forge). Only set it when the API is reachable through that proxy
    alone; otherwise clients can pick their own IP.
    """
    header = settings.rate_limit_ip_header()
    if header:
        value = request.headers.get(header, "")
        candidate = value.split(",")[-1].strip()
        if candidate:
            return candidate
    return request.client.host if request.client else "unknown"


def enforce(limiter: SlidingWindowLimiter, key: str, what: str) -> None:
    """Raise 429 (with Retry-After) if ``key`` is over the limit."""
    if not settings.rate_limit_enabled():
        return
    wait = limiter.retry_after(key)
    if wait is not None:
        minutes = max(1, math.ceil(wait / 60))
        raise HTTPException(
            status_code=429,
            detail=f"Too many {what}. Try again in {minutes} min.",
            headers={"Retry-After": str(wait)},
        )
