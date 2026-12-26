"""Small in-memory limiters. They protect the AI bill and slow down password guessing.

They live in one process. That is right for one container; a second server would need a shared
store (Redis or DynamoDB) so the counts are common to all of them.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class SlidingWindow:
    """Allow at most `limit` events per `window` seconds for each key."""

    def __init__(self, limit: int, window: float):
        self.limit = limit
        self.window = window
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, key: str, now: float) -> deque[float]:
        events = self._events[key]
        while events and events[0] <= now - self.window:
            events.popleft()
        return events

    def blocked(self, key: str, now: float | None = None) -> float:
        """Seconds to wait before the next event is allowed, or 0 if it is allowed now."""
        now = time.monotonic() if now is None else now
        with self._lock:
            events = self._trim(key, now)
            return 0.0 if len(events) < self.limit else events[0] + self.window - now

    def record(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._trim(key, now).append(now)

    def take(self, key: str, now: float | None = None) -> float:
        """Count an event if allowed (returns 0) or return how long to wait."""
        now = time.monotonic() if now is None else now
        with self._lock:
            events = self._trim(key, now)
            if len(events) >= self.limit:
                return events[0] + self.window - now
            events.append(now)
            return 0.0

    def clear(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)
