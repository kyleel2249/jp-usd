"""Failed-authentication throttle for the local control API.

Tracks invalid-token attempts per client key and imposes a temporary lockout once
too many occur inside a sliding window. Purely in-memory and thread-safe.
"""
from __future__ import annotations
import threading
import time
from collections import deque


class AuthThrottle:
    def __init__(self, max_failures=5, window_seconds=60.0, lockout_seconds=60.0,
                 clock=time.monotonic, max_tracked=1024):
        if max_failures < 1:
            raise ValueError("max_failures must be >= 1")
        self.max_failures = int(max_failures)
        self.window_seconds = float(window_seconds)
        self.lockout_seconds = float(lockout_seconds)
        self.max_tracked = int(max_tracked)
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = {}
        self._locked_until = {}

    def blocked_for(self, key) -> float:
        """Seconds left on the lockout for this key (0.0 when not locked out)."""
        now = self._clock()
        with self._lock:
            until = self._locked_until.get(key)
            if until is None:
                return 0.0
            if until <= now:
                del self._locked_until[key]
                self._failures.pop(key, None)
                return 0.0
            return until - now

    def record_failure(self, key) -> None:
        now = self._clock()
        with self._lock:
            self._prune(now)
            attempts = self._failures.setdefault(key, deque())
            attempts.append(now)
            while attempts and now - attempts[0] > self.window_seconds:
                attempts.popleft()
            if len(attempts) >= self.max_failures:
                self._locked_until[key] = now + self.lockout_seconds
                attempts.clear()

    def record_success(self, key) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)

    def _prune(self, now) -> None:
        if len(self._failures) + len(self._locked_until) <= self.max_tracked:
            return
        for key in [k for k, until in self._locked_until.items() if until <= now]:
            del self._locked_until[key]
        for key in [k for k, a in self._failures.items()
                    if not a or now - a[-1] > self.window_seconds]:
            del self._failures[key]
