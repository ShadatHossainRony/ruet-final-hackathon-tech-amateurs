"""What the engine needs to work on one run."""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.city.client import CityClient
from app.city.errors import CityError
from app.db.models import InboxEvent, Run
from app.engine.clock import Clock

log = logging.getLogger(__name__)

SECONDS_TO_TELL_THE_TIME = 3
# Closing is final, and the city stops listening when the run ends.
# In judging, six minutes are 54 seconds, and all open cases need them together.
CLOSE_BEFORE_THE_END = timedelta(minutes=6)


@dataclass
class RunContext:
    run_id: uuid.UUID  # ours, not R-1
    name: str  # R-1, for logs
    city: CityClient
    clock: Clock | None = None
    # Two messages about one theft must not open two cases at the same moment.
    grouping: asyncio.Lock = field(default_factory=asyncio.Lock)
    # When to look at a case or message again. Without an entry: now. So after a restart,
    # everything that is open gets looked at once.
    _due: dict[uuid.UUID, float] = field(default_factory=dict)
    # What the model made of a message. Trying again must not pay for the same answer twice.
    understood: dict[uuid.UUID, Any] = field(default_factory=dict)
    _held_wakes: list[Callable[[], Any]] | None = None

    def is_due(self, id_: uuid.UUID) -> bool:
        return self._due.get(id_, 0) <= time.monotonic()

    def look_again(self, id_: uuid.UUID, seconds: float) -> None:
        self._due[id_] = time.monotonic() + seconds

    def wake(self, id_: uuid.UUID) -> None:
        """Something happened that matters to this case."""
        self._wake(lambda: self._due.pop(id_, None))

    def wake_all(self) -> None:
        self._wake(self._due.clear)

    def _wake(self, wake: Callable[[], Any]) -> None:
        if self._held_wakes is None:
            wake()
        else:
            self._held_wakes.append(wake)

    @contextmanager
    def hold_wakes(self) -> Iterator[None]:
        """Around a transaction. A case that wakes before the commit reads the old rows."""
        self._held_wakes = []
        try:
            yield
        finally:
            # Also after a failure: another task may have woken a case meanwhile.
            held, self._held_wakes = self._held_wakes, None
            for wake in held:
                wake()

    def seconds_until_closing(self) -> float:
        """Real seconds until all open cases have to be closed. Negative if it has begun."""
        return self.clock.seconds_until(self.clock.ends_at - CLOSE_BEFORE_THE_END)


async def load_clock(db: AsyncSession, run_id: uuid.UUID) -> Clock | None:
    """None until the run has started. It comes from the database, so it survives a restart."""
    row = (
        await db.execute(
            select(Run, InboxEvent.received_at)
            .join(InboxEvent, InboxEvent.run_id == Run.id)
            .where(Run.id == run_id, InboxEvent.kind == "RUN_STARTED")
        )
    ).one_or_none()
    if row is None or row.Run.starts_at is None:
        return None
    return Clock(
        starts_at=row.Run.starts_at,
        ends_at=row.Run.ends_at,
        started=row.received_at,
        seconds_per_minute=row.Run.seconds_per_minute,
    )


async def correct_clock(run: RunContext) -> None:
    """RUN_STARTED may have reached us late, and then our clock is behind. It can't be ahead."""
    if run.clock is None:
        return
    try:
        async with asyncio.timeout(SECONDS_TO_TELL_THE_TIME):
            city_time = (await run.city.run()).at
    except (CityError, TimeoutError) as error:
        log.warning("%s: the city didn't tell the time: %s", run.name, type(error).__name__)
        return
    seconds_behind = run.clock.seconds_until(city_time)
    if seconds_behind > 0:
        started = run.clock.started - timedelta(seconds=seconds_behind)
        run.clock = replace(run.clock, started=started)
