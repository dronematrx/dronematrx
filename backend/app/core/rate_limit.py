"""Small in-process sliding-window rate limiter for authentication endpoints.

One API process serves this deployment, so in-memory state is sufficient; a
multi-instance deployment would move the counters to Redis/NATS KV. Only
failures are counted per account (so a user is not locked out by their own
successful logins), while every attempt is counted per client address.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_s: float):
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, q: deque[float], now: float) -> None:
        while q and now - q[0] > self.window_s:
            q.popleft()

    def blocked(self, key: str) -> float:
        """Seconds until the key may try again (0 = allowed)."""
        now = time.monotonic()
        with self._lock:
            q = self._hits.get(key)
            if not q:
                return 0.0
            self._trim(q, now)
            if len(q) < self.limit:
                return 0.0
            return max(0.0, self.window_s - (now - q[0]))

    def hit(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            self._trim(q, now)
            q.append(now)

    def take(self, key: str, limit: int | None = None) -> tuple[bool, int, float]:
        """Count one request if it is allowed, atomically.

        Returns (allowed, requests left in the window, seconds until a slot frees up).
        A refused request is not counted, so a client that keeps retrying recovers
        as soon as the window has moved on."""
        limit = limit or self.limit
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 10_000:  # forget idle keys
                for k in [k for k, q in self._hits.items() if not q or now - q[-1] > self.window_s]:
                    del self._hits[k]
            q = self._hits[key]
            self._trim(q, now)
            if len(q) >= limit:
                return False, 0, max(0.0, self.window_s - (now - q[0]))
            q.append(now)
            return True, limit - len(q), max(0.0, self.window_s - (now - q[0]))

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)


# 30 login attempts per minute per client address; 10 failed attempts per
# 15 minutes per account.
login_by_ip = SlidingWindowLimiter(30, 60)
login_failures_by_account = SlidingWindowLimiter(10, 15 * 60)
invite_by_ip = SlidingWindowLimiter(20, 60)
# Public API (Sprint 11); the limits themselves come from settings at each call.
api_by_credential = SlidingWindowLimiter(120, 60)
api_by_org = SlidingWindowLimiter(600, 60)
api_sensitive = SlidingWindowLimiter(20, 60)
api_auth_failures_by_ip = SlidingWindowLimiter(30, 60)


def reset_all() -> None:
    for lim in (login_by_ip, login_failures_by_account, invite_by_ip, api_by_credential, api_by_org, api_sensitive, api_auth_failures_by_ip):
        lim.reset()
