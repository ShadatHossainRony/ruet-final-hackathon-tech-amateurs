"""Finds events that never reached us. The city keeps all of them."""

import logging

from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.city.client import CityClient
from app.city.errors import CityError
from app.db.models import InboxEvent, Run
from app.db.session import new_session
from app.events.inbox import save_event, source_id

log = logging.getLogger(__name__)


async def put_back_unfinished(db: AsyncSession) -> None:
    """Events that the last worker held when it stopped. There is only one worker."""
    await db.execute(
        update(InboxEvent)
        .where(InboxEvent.status == "WORKING")
        .values(status="NEW", locked_until=None)
    )


async def open_runs(db: AsyncSession) -> list[Run]:
    """Runs of this city that may still go on: only the newest of each name."""
    newest = (
        select(Run.id)
        .distinct(Run.city_run_id)
        .where(Run.source_id == source_id())
        .order_by(Run.city_run_id, Run.incarnation.desc())
    )
    found = await db.scalars(select(Run).where(Run.id.in_(newest), Run.status != "ENDED"))
    return list(found)


async def end_replaced_runs(db: AsyncSession) -> None:
    """A new container uses R-1 again. The older R-1 gets no more events."""
    newer = aliased(Run)
    await db.execute(
        update(Run)
        .where(
            Run.status != "ENDED",
            exists().where(
                newer.source_id == Run.source_id,
                newer.city_run_id == Run.city_run_id,
                newer.incarnation > Run.incarnation,
            ),
        )
        .values(status="ENDED")
    )


async def catch_up(run: Run, city: CityClient) -> None:
    """Saves what is missing. save_event ignores what we have, and notices a new container."""
    try:
        events = await city.inbox()
    except CityError as error:
        if error.code == "RUN_NOT_FOUND":
            log.info("%s belongs to a city that is gone", run.city_run_id)
            async with new_session.begin() as db:
                await db.execute(update(Run).where(Run.id == run.id).values(status="ENDED"))
        else:
            log.warning("%s: can't read the inbox: %s", run.city_run_id, error.code)
        return
    async with new_session.begin() as db:
        missed = sum([await save_event(db, event) for event in events])
    if missed:
        log.info("%s: found %s missed events", run.city_run_id, missed)
