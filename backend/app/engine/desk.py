"""Finds work in the database and starts it: new messages, and cases that are due.

Each message and each case is worked on by one task at a time, and all of them side by side.
A case that waits for a caller or a bank holds up nobody.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from app.city.errors import CityError, DidNotHappen, MaybeHappened
from app.db.models import Case, Freeze, Message
from app.db.session import new_session
from app.engine.casework import advance
from app.engine.context import RunContext, correct_clock, load_clock
from app.engine.intake import take_message
from app.records.steps import add_step

log = logging.getLogger(__name__)

AFTER_A_FAILURE = 3.0  # seconds, and twice as long after each failure in a row
LONGEST_PAUSE = 60.0

Work = Callable[[RunContext, uuid.UUID], Awaitable[None]]


def _has_a_freeze_under_review():
    """A new rule can do that after the case was closed, and then the freeze still needs us."""
    return (
        select(Freeze.id).where(Freeze.case_id == Case.id, Freeze.status == "UNDER_REVIEW").exists()
    )


class Desk:
    def __init__(self) -> None:
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        # What went wrong with a case or message since it last worked, the newest last.
        self._failures: dict[uuid.UUID, list[str]] = {}

    async def start_due_work(self, run: RunContext) -> None:
        async with new_session() as db:
            if run.clock is None:
                run.clock = await load_clock(db, run.run_id)
                if run.clock is None:
                    return
                await correct_clock(run)
            messages = await db.scalars(
                select(Message.id)
                .where(
                    Message.run_id == run.run_id,
                    Message.case_id.is_(None),
                    Message.replied_at.is_(None),
                )
                .order_by(Message.city_at)
            )
            cases = await db.scalars(
                select(Case.id)
                .where(
                    Case.run_id == run.run_id,
                    or_(Case.status != "CLOSED", _has_a_freeze_under_review()),
                )
                .order_by(Case.opened_at)
            )
            work: list[tuple[uuid.UUID, Work]] = [
                *((id_, take_message) for id_ in messages),
                *((id_, advance) for id_ in cases),
            ]
        for id_, do in work:
            if id_ not in self._tasks and run.is_due(id_):
                task = asyncio.create_task(self._do(do, run, id_))
                self._tasks[id_] = task
                task.add_done_callback(lambda _, id_=id_: self._tasks.pop(id_, None))

    async def _do(self, do: Work, run: RunContext, id_: uuid.UUID) -> None:
        try:
            await do(run, id_)
            self._failures.pop(id_, None)
        except Exception as error:  # one bad case must not stop the others
            log.exception("%s: %s failed. Trying again", run.name, do.__name__)
            failures = self._failures.setdefault(id_, [])
            what = _in_plain_words(error)
            is_new = not failures or failures[-1] != what
            failures.append(what)
            run.look_again(id_, _pause(run, len(failures)))
            if is_new:
                await _add_error_step(run, id_, what)

    async def finish(self) -> None:
        """Waits for the work that has started."""
        while self._tasks:
            await asyncio.gather(*self._tasks.values())
            await asyncio.sleep(0)


def _pause(run: RunContext, failures: int) -> float:
    """Grows, but no case may sleep while the others are being closed."""
    pause = min(AFTER_A_FAILURE * 2 ** min(failures - 1, 10), LONGEST_PAUSE)
    return max(AFTER_A_FAILURE, min(pause, run.seconds_until_closing()))


def _in_plain_words(error: Exception) -> str:
    """Officers of every bank in the case read this, so it repeats nothing from the error."""
    if isinstance(error, DidNotHappen):
        return "The city or a bank can't be reached at the moment."
    if isinstance(error, MaybeHappened):
        return "The city or a bank didn't answer in time."
    if isinstance(error, CityError):
        return "The city refused one of our requests."
    if isinstance(error, SQLAlchemyError):
        return "Our database didn't do what we asked."
    return "Something unexpected happened in our own program. The details are in its log."


async def _add_error_step(run: RunContext, id_: uuid.UUID, what: str) -> None:
    try:
        async with new_session.begin() as db:
            if await db.get(Case, id_) is None:
                return  # a message that has no case yet
            await add_step(
                db,
                id_,
                "ERROR",
                "Our work on this case failed, and we try again",
                city_at=run.clock.now(),
                status="FAILED",
                reason=what,
            )
    except SQLAlchemyError as error:
        log.warning("%s: could not record a failure: %s", run.name, type(error).__name__)
