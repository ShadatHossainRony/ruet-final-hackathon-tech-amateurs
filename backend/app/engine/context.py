"""What the engine needs to work on one run."""

import uuid
from dataclasses import dataclass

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
