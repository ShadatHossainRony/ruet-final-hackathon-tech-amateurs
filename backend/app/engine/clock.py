"""The city's time. Counted from RUN_STARTED, and moved forward if that reached us late."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class Clock:
    starts_at: datetime  # city time
    ends_at: datetime  # city time
    started: datetime  # real time
    seconds_per_minute: float

    def now(self) -> datetime:
        return self.at(datetime.now(UTC))

    def at(self, real: datetime) -> datetime:
        """City time at a real moment. It stops at the end of the run."""
        minutes = (real - self.started).total_seconds() / self.seconds_per_minute
        return min(self.starts_at + timedelta(minutes=max(minutes, 0)), self.ends_at)

    def seconds_until(self, city_time: datetime) -> float:
        """Real seconds from now. Negative if it has passed."""
        minutes = (city_time - self.now()).total_seconds() / 60
        return minutes * self.seconds_per_minute
