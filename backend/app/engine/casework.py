"""Moves a case forward. It reads the saved rows and does what is missing.

So it can run at any time and any number of times, also after a restart.
"""

import asyncio
import logging
import uuid
from datetime import timedelta

from sqlalchemy import select, update

from app.city.errors import CityError, MaybeHappened
from app.db.models import Case, CaseStep, Message
from app.db.session import new_session
from app.engine.actions import (
    OPEN,
    actions_of,
    check_starting_freezes,
    continue_open_actions,
)
from app.engine.closing import close_complaint, close_theft
from app.engine.complaints import work_on_complaint
from app.engine.context import RunContext
from app.engine.theft import confirm_again, has_open_freeze_work, keep_freezes, work_on_theft

log = logging.getLogger(__name__)

CONFIRMING_TAKES = timedelta(minutes=4)  # three, and time to send it
NOTHING_LEFT = "nothing is left to freeze"  # in the title of a decision in theft.py
LAST_MOMENT = timedelta(minutes=2)  # then we close, whatever is still on its way
LOOK_EVERY_MINUTES = 2
# For a case where we would do nothing anyway. Every look costs requests, the city allows only
# ten a second, and an event wakes the case at once.
LOOK_EVERY_MINUTES_IF_CALM = 8


async def advance(run: RunContext, case_id: uuid.UUID) -> None:
    # Set first, so that an event during the work can still wake the case.
    is_calm = await _is_calm(case_id)
    run.look_again(
        case_id, _next_look(run, LOOK_EVERY_MINUTES_IF_CALM if is_calm else LOOK_EVERY_MINUTES)
    )
    case = await _load(case_id)
    if case.status == "CLOSED":
        await continue_open_actions(run, case)
        await confirm_again(run, case)
        return
    if case.city_case_id is None:
        await _open_at_the_city(run, case)
    else:
        await _add_later_messages(run, case)
    if run.seconds_until_closing() > 0 and await _work_until_closing(run, case):
        return
    await _finish(run, case_id)


def _next_look(run: RunContext, minutes: float) -> float:
    """In real seconds. Every case has to be looked at when the closing time begins."""
    seconds = minutes * run.clock.seconds_per_minute
    until_closing = run.seconds_until_closing()
    return min(seconds, until_closing) if until_closing > 0 else seconds


async def _is_calm(case_id: uuid.UUID) -> bool:
    """We decided not to freeze, or nothing is left to freeze, and no answer is missing."""
    decision = await _newest_decision(case_id)
    if decision is None or await actions_of(case_id, statuses=OPEN):
        return False
    return decision.detail.get("decision") == "NO_FREEZE" or NOTHING_LEFT in decision.title


async def _load(case_id: uuid.UUID) -> Case:
    async with new_session() as db:
        return await db.get_one(Case, case_id)


async def _work_until_closing(run: RunContext, case: Case) -> bool:
    """False if the closing time came first. A slow model must not cost us the end of a case."""
    try:
        async with asyncio.timeout(run.seconds_until_closing()) as limit:
            await continue_open_actions(run, case)
            await check_starting_freezes(run, case.id)
            if case.kind == "THEFT":
                is_settled = await work_on_theft(run, case)
            else:
                await work_on_complaint(run, case)
                is_settled = False  # it closes itself
    except TimeoutError:
        if not limit.expired():
            raise
        log.info("%s: it is time to close, so the work on a case stops", run.name)
        return False
    if is_settled:
        await close_theft(run, case.id)
    return True


async def _finish(run: RunContext, case_id: uuid.UUID) -> None:
    """The last minutes: freezes that can still be made to last, and then the closing."""
    case = await _load(case_id)
    if case.status == "CLOSED":
        return  # the work was stopped just after it closed the case
    await continue_open_actions(run, case)
    await check_starting_freezes(run, case_id)
    decision = await _newest_decision(case_id)
    is_theft = decision is None or decision.detail.get("decision") != "NO_FREEZE"
    if is_theft and _time_left(run) > CONFIRMING_TAKES:
        await keep_freezes(run, case)
    if _time_left(run) > LAST_MOMENT and await has_open_freeze_work(case_id):
        # A result is on its way.
        until_last_moment = run.clock.seconds_until(run.clock.ends_at - LAST_MOMENT)
        run.look_again(case_id, min(run.clock.seconds_per_minute, until_last_moment))
        return
    close = close_theft if case.kind == "THEFT" else close_complaint
    await close(run, case_id)


def _time_left(run: RunContext) -> timedelta:
    return run.clock.ends_at - run.clock.now()


async def _newest_decision(case_id: uuid.UUID) -> CaseStep | None:
    async with new_session() as db:
        return await db.scalar(
            select(CaseStep)
            .where(CaseStep.case_id == case_id, CaseStep.kind == "DECISION")
            .order_by(CaseStep.id.desc())
            .limit(1)
        )


async def _messages_of(case_id: uuid.UUID) -> list[str]:
    async with new_session() as db:
        found = await db.scalars(
            select(Message.message_id).where(Message.case_id == case_id).order_by(Message.city_at)
        )
        return list(found)


async def _add_later_messages(run: RunContext, case: Case) -> None:
    """Messages that joined our case after we opened it at the city."""
    ours = await _messages_of(case.id)
    if len(ours) < 2:
        return
    there = {found.case_id: found for found in (await run.city.run()).cases}
    for message_id in ours:
        if message_id not in there[case.city_case_id].message_ids:
            await run.city.add_message(case.city_case_id, message_id)


async def _open_at_the_city(run: RunContext, case: Case) -> None:
    message_ids = await _messages_of(case.id)
    try:
        city_case_id = await run.city.open_case(message_ids)
    except MaybeHappened:
        known = await run.city.run()
        opened = [found.case_id for found in known.cases if message_ids[0] in found.message_ids]
        if not opened:
            raise
        city_case_id = opened[0]
    except CityError as error:
        if error.case_id is None:
            raise
        city_case_id = error.case_id  # we opened it before a restart
    async with new_session.begin() as db:
        await db.execute(update(Case).where(Case.id == case.id).values(city_case_id=city_case_id))
    case.city_case_id = city_case_id  # the work goes on with this object
    log.info("%s: opened %s", run.name, city_case_id)
