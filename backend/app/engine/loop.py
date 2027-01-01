"""Takes saved events out of the inbox and hands them to their handlers.

Events of one run are handled in order, different runs at the same time.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import or_, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.city.client import CityClient, new_connection
from app.city.errors import CityError
from app.db.models import InboxEvent, Run
from app.db.session import new_session
from app.documents.freeze_rules import rules_of
from app.documents.rules import read_new_rules, runs_with_unread_rules
from app.engine.catch_up import (
    catch_up,
    end_replaced_runs,
    open_runs,
    put_back_unfinished,
)
from app.engine.context import RunContext, correct_clock
from app.engine.desk import Desk
from app.engine.handlers import HANDLERS
from app.events.inbox import source_id

log = logging.getLogger(__name__)

LOOK_EVERY = 0.3
CATCH_UP_EVERY = 20
MOST_ATTEMPTS = 5
LONGEST_PAUSE = 32
LONGEST_PAUSE_BEFORE_THE_START = 5
SECONDS_TO_FINISH = 8  # Docker may stop us after ten


async def run(stop: asyncio.Event) -> None:
    """Work through saved events until stop is set."""
    async with new_connection() as connection:
        engine = Engine(connection)
        async with asyncio.TaskGroup() as tasks:
            starting = tasks.create_task(_repeat(engine.start_due_work, LOOK_EVERY, stop))
            others = [
                tasks.create_task(_repeat(engine.handle_new_events, LOOK_EVERY, stop)),
                tasks.create_task(_repeat(engine.catch_up, CATCH_UP_EVERY, stop)),
            ]
            await stop.wait()
            await _finish(engine, starting, others)


async def _finish(engine: "Engine", starting: asyncio.Task, others: list[asyncio.Task]) -> None:
    """Lets running work end. What takes longer continues after the restart."""
    try:
        async with asyncio.timeout(SECONDS_TO_FINISH):
            await starting  # then nobody starts new work
            await engine.desk.finish()
            await asyncio.wait(others)
    except TimeoutError:
        log.warning("Some work was not finished. It continues after the restart")
    for task in others:
        task.cancel()


async def _repeat(work, seconds: float, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await work()
        except SQLAlchemyError as error:
            log.warning("The database failed: %s. Trying again", type(error).__name__)
        try:
            await asyncio.wait_for(stop.wait(), seconds)
        except TimeoutError:
            pass


class Engine:
    def __init__(self, connection: httpx.AsyncClient) -> None:
        self._connection = connection
        self._runs: dict[uuid.UUID, RunContext] = {}
        self.desk = Desk()
        self._reading: set[asyncio.Task] = set()  # otherwise Python may drop them

    def context(self, run: Run) -> RunContext:
        if run.id not in self._runs:
            city = CityClient(self._connection, run.city_run_id)
            self._runs[run.id] = RunContext(run_id=run.id, name=run.city_run_id, city=city)
        return self._runs[run.id]

    async def catch_up(self) -> None:
        async with new_session.begin() as db:
            await end_replaced_runs(db)
            runs = await open_runs(db)
        await asyncio.gather(*(catch_up(run, self.context(run).city) for run in runs))
        await asyncio.gather(*(correct_clock(self.context(run)) for run in runs))
        if not self._reading:  # a rule that we could not read, or that a restart interrupted
            async with new_session() as db:
                unread = await runs_with_unread_rules(db, [run.id for run in runs])
            for run in runs:
                if run.id in unread:
                    self._start_reading(self.context(run))

    async def start_due_work(self) -> None:
        async with new_session() as db:
            runs = [run for run in await open_runs(db) if run.status == "RUNNING"]
        for run in runs:
            await self.desk.start_due_work(self.context(run))

    async def handle_new_events(self) -> None:
        """Everything that waits now, run by run."""
        async with new_session.begin() as db:
            # Nothing is in work at this moment. So these were left by a crash, or because
            # the database failed.
            await put_back_unfinished(db)
            waiting = await db.scalars(
                select(Run)
                .where(
                    Run.source_id == source_id(),
                    Run.id.in_(select(InboxEvent.run_id).where(_is_waiting())),
                )
                .order_by(Run.created_at)
            )
            runs = list(waiting)
        # Waits for all of them, also if one fails. Otherwise the next round would begin too early.
        results = await asyncio.gather(
            *(self._handle_events_of(self.context(run)) for run in runs), return_exceptions=True
        )
        for error in results:
            if error is not None:
                raise error

    async def _handle_events_of(self, run: RunContext) -> None:
        async with new_session() as db:
            ids = await db.scalars(
                select(InboxEvent.id)
                .where(InboxEvent.run_id == run.run_id, _is_waiting())
                .order_by(InboxEvent.n)
            )
            waiting = list(ids)
        for event_id in waiting:
            await self._handle(run, event_id)

    async def _handle(self, run: RunContext, event_id: int) -> None:
        async with new_session.begin() as db:
            event = await db.get_one(InboxEvent, event_id)
            event.status = "WORKING"
            event.attempts += 1
        handler = HANDLERS.get(event.kind)
        try:
            with run.hold_wakes():
                async with new_session.begin() as db:
                    if handler:
                        await handler(db, run, event)
                    await db.execute(
                        update(InboxEvent)
                        .where(InboxEvent.id == event_id)
                        .values(status="DONE", processed_at=datetime.now(UTC), last_error=None)
                    )
            if event.kind == "RULE_CHANGE":
                self._start_reading(run, event.payload["bank"])
        except Exception as error:  # one bad event must not stop the others
            log.exception("%s: event %s (%s) failed", run.name, event.n, event.kind)
            await _try_later(event, error)

    def _start_reading(self, run: RunContext, bank_id: str | None = None) -> None:
        """Right away, because reading takes a while and the next freeze needs them.
        Events and cases go on meanwhile."""
        task = asyncio.create_task(self._read_new_rules(run, bank_id))
        self._reading.add(task)
        task.add_done_callback(self._reading.discard)

    async def _read_new_rules(self, run: RunContext, bank_id: str | None) -> None:
        try:
            await read_new_rules(run.run_id, run.city)
            run.wake_all()  # also closed cases, whose freezes are under review
            if bank_id:
                now = run.clock.now() if run.clock else datetime.now(UTC)
                await rules_of(run.run_id, bank_id, now)
        except (CityError, SQLAlchemyError) as error:
            log.warning("%s: could not read a new rule: %s", run.name, type(error).__name__)


def _is_waiting():
    return (InboxEvent.status == "NEW") & or_(
        InboxEvent.locked_until.is_(None), InboxEvent.locked_until < datetime.now(UTC)
    )


async def _try_later(event: InboxEvent, error: Exception) -> None:
    async with new_session.begin() as db:
        # The clock starts only when every bank is connected, so we go on until then.
        must_work = event.kind == "BANK_JOINED" and await db.scalar(
            select(Run.status == "JOINING").where(Run.id == event.run_id)
        )
        gives_up = event.attempts >= MOST_ATTEMPTS and not must_work
        longest = LONGEST_PAUSE_BEFORE_THE_START if must_work else LONGEST_PAUSE
        pause = min(2**event.attempts, longest)
        await db.execute(
            update(InboxEvent)
            .where(InboxEvent.id == event.id)
            .values(
                status="FAILED" if gives_up else "NEW",
                locked_until=datetime.now(UTC) + timedelta(seconds=pause),
                # Only the kind of error. Its text may repeat what a customer wrote.
                last_error=type(error).__name__,
            )
        )
