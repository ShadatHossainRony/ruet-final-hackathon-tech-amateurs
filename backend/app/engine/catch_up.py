"""Finds events that never reached us. The city keeps all of them."""

import logging
import uuid
from datetime import datetime

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.city.client import CityClient
from app.city.errors import CityError
from app.db.models import Action, Case, CaseStep, Freeze, InboxEvent, Run
from app.db.session import new_session
from app.engine.closing import outcome_of_theft
from app.events.inbox import save_event, source_id
from app.records.steps import add_step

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
    replaced = await db.scalars(
        select(Run).where(
            Run.status != "ENDED",
            exists().where(
                newer.source_id == Run.source_id,
                newer.city_run_id == Run.city_run_id,
                newer.incarnation > Run.incarnation,
            ),
        )
    )
    for run in replaced:
        await end_run(db, run.id, run.ends_at)


async def end_run(db: AsyncSession, run_id: uuid.UUID, at: datetime | None) -> None:
    """Nobody can close a case at the city after this, so our records must say how it ended."""
    await db.execute(update(Run).where(Run.id == run_id).values(status="ENDED"))
    of_this_run = select(Case.id).where(Case.run_id == run_id)
    await db.execute(
        update(CaseStep)
        .where(CaseStep.case_id.in_(of_this_run), CaseStep.status == "WAITING")
        .values(status="FAILED", finished_at=func.now())
    )
    left_open = await db.scalars(
        select(Case).where(Case.run_id == run_id, Case.status != "CLOSED").with_for_update()
    )
    for case in left_open:
        case.outcome = await _outcome_in_our_records(db, case)
        case.status = "CLOSED"
        case.closed_at = at or case.opened_at
        await add_step(
            db,
            case.id,
            "CLOSE",
            "The run ended before we could close this case at the city",
            city_at=case.closed_at,
            status="FAILED",
            reason="The city has no outcome from us, and the caller got no final message. "
            "The outcome here only says what became of the freezes that we know.",
        )


async def _outcome_in_our_records(db: AsyncSession, case: Case) -> str:
    if case.kind != "THEFT":
        released = await db.scalar(
            select(Action.id)
            .where(
                Action.case_id == case.id, Action.type == "RELEASE_FREEZE", Action.status == "DONE"
            )
            .limit(1)
        )
        return "RELEASED" if released else "RELEASE_REFUSED"
    frozen = await db.scalar(
        select(func.coalesce(func.sum(Freeze.amount), 0)).where(
            Freeze.case_id == case.id, Freeze.kind == "PERMANENT", Freeze.status == "ACTIVE"
        )
    )
    return outcome_of_theft(case.stolen_amount, int(frozen))


async def catch_up(run: Run, city: CityClient) -> None:
    """Saves what is missing. save_event ignores what we have, and notices a new container."""
    try:
        events = await city.inbox()
    except CityError as error:
        if error.code == "RUN_NOT_FOUND":
            log.info("%s belongs to a city that is gone", run.city_run_id)
            async with new_session.begin() as db:
                await end_run(db, run.id, run.ends_at)
        else:
            log.warning("%s: can't read the inbox: %s", run.city_run_id, error.code)
        return
    async with new_session.begin() as db:
        missed = sum([await save_event(db, event) for event in events])
    if missed:
        log.info("%s: found %s missed events", run.city_run_id, missed)
