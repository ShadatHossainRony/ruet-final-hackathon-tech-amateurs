"""Finds work in the database and starts it: new messages, and cases that are due.

Each message and each case is worked on by one task at a time, and all of them side by side.
A case that waits for a caller or a bank holds up nobody.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import or_, select

from app.db.models import Case, Freeze, Message
from app.db.session import new_session
from app.engine.casework import advance
from app.engine.context import RunContext, load_clock
from app.engine.intake import take_message

log = logging.getLogger(__name__)

AFTER_A_FAILURE = 3.0

Work = Callable[[RunContext, uuid.UUID], Awaitable[None]]


def _has_a_freeze_under_review():
    """A new rule can do that after the case was closed, and then the freeze still needs us."""
    return (
        select(Freeze.id).where(Freeze.case_id == Case.id, Freeze.status == "UNDER_REVIEW").exists()
    )


class Desk:
    def __init__(self) -> None:
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    async def start_due_work(self, run: RunContext) -> None:
        async with new_session() as db:
            if run.clock is None:
                run.clock = await load_clock(db, run.run_id)
                if run.clock is None:
                    return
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
        except Exception:  # one bad case must not stop the others
            log.exception("%s: %s failed. Trying again", run.name, do.__name__)
            run.look_again(id_, AFTER_A_FAILURE)

    async def finish(self) -> None:
        """Waits for the work that has started."""
        while self._tasks:
            await asyncio.gather(*self._tasks.values())
            await asyncio.sleep(0)
