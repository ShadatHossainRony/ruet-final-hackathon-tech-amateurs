import time
from collections import Counter

from app.errors import ApiError


class RateLimit:
    """Counts per minute in memory. That is enough, because there is one API process."""

    def __init__(self, per_minute: int) -> None:
        self._per_minute = per_minute
        self._minute = 0
        self._counts: Counter[str] = Counter()

    def check(self, key: str) -> None:
        self._forget_old_minutes()
        if self._counts[key] >= self._per_minute:
            raise ApiError(429, "SLOW_DOWN", "Too many attempts. Try again in a minute.")

    def count(self, key: str) -> None:
        self._forget_old_minutes()
        self._counts[key] += 1

    def reset(self) -> None:
        self._counts.clear()

    def _forget_old_minutes(self) -> None:
        minute = int(time.monotonic() // 60)
        if minute != self._minute:
            self._minute = minute
            self._counts.clear()
