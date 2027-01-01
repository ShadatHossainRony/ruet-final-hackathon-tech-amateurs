"""Moves a case forward. It reads the saved rows and does what is missing.

So it can run at any time and any number of times, also after a restart.
"""

import logging
import uuid
from datetime import timedelta

from sqlalchemy import select, update

from app.city.errors import CityError, MaybeHappened
from app.db.models import Case, Message
from app.db.session import new_session
from app.engine.actions import check_starting_freezes, continue_open_actions
from app.engine.closing import close_complaint, close_theft
from app.engine.complaints import work_on_complaint
from app.engine.context import RunContext
from app.engine.theft import confirm_again, has_open_freeze_work, work_on_theft

log = logging.getLogger(__name__)

# Closing is final, and the city stops listening when the run ends.
# In judging, six minutes are 54 seconds, and all open cases need them together.
CLOSE_BEFORE_THE_END = timedelta(minutes=6)
LAST_MOMENT = timedelta(minutes=3)
LOOK_EVERY_MINUTES = 2


async def advance(run: RunContext, case_id: uuid.UUID) -> None:
    # Set first, so that an event during the work can still wake the case.
    run.look_again(case_id, LOOK_EVERY_MINUTES * run.clock.seconds_per_minute)
    async with new_session() as db:
        case = await db.get_one(Case, case_id)
    if case.status == "CLOSED":
        await continue_open_actions(run, case)
        await confirm_again(run, case)
        return
    if case.city_case_id is None:
        await _open_at_the_city(run, case)
    else:
        await _add_later_messages(run, case)
    await continue_open_actions(run, case)
    await check_starting_freezes(run, case_id)
    time_left = run.clock.ends_at - run.clock.now()
    if time_left <= CLOSE_BEFORE_THE_END:
        if time_left > LAST_MOMENT and await has_open_freeze_work(case_id):
            run.look_again(case_id, run.clock.seconds_per_minute)  # a result is on its way
            return
        close = close_theft if case.kind == "THEFT" else close_complaint
        await close(run, case_id)
    elif case.kind == "THEFT":
        if await work_on_theft(run, case):
            await close_theft(run, case_id)
    else:
        await work_on_complaint(run, case)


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
