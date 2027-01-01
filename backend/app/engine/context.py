"""What the engine needs to work on one run."""

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.city.client import CityClient
from app.db.models import InboxEvent, Run
from app.engine.clock import Clock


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

    def is_due(self, id_: uuid.UUID) -> bool:
        return self._due.get(id_, 0) <= time.monotonic()

    def look_again(self, id_: uuid.UUID, seconds: float) -> None:
        self._due[id_] = time.monotonic() + seconds

    def wake(self, id_: uuid.UUID) -> None:
        """Something happened that matters to this case."""
        self._due.pop(id_, None)

    def wake_all(self) -> None:
        self._due.clear()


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
