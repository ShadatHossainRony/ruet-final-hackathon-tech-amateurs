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
from app.db.models import InboxEvent, Run
from app.db.session import new_session
from app.documents.freeze_rules import rules_of
from app.engine.catch_up import (
    catch_up,
    end_replaced_runs,
    open_runs,
    put_back_unfinished,
)
from app.engine.context import RunContext
from app.engine.desk import Desk
from app.engine.handlers import HANDLERS
from app.events.inbox import source_id

log = logging.getLogger(__name__)

LOOK_EVERY = 0.3
CATCH_UP_EVERY = 20
MOST_ATTEMPTS = 5


async def run(stop: asyncio.Event) -> None:
    """Work through saved events until stop is set."""
    async with new_session.begin() as db:
        await put_back_unfinished(db)
    async with new_connection() as connection:
        engine = Engine(connection)
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(_repeat(engine.handle_new_events, LOOK_EVERY, stop))
            tasks.create_task(_repeat(engine.start_due_work, LOOK_EVERY, stop))
            tasks.create_task(_repeat(engine.catch_up, CATCH_UP_EVERY, stop))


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

    async def start_due_work(self) -> None:
        async with new_session() as db:
            runs = [run for run in await open_runs(db) if run.status == "RUNNING"]
        for run in runs:
            await self.desk.start_due_work(self.context(run))

    async def handle_new_events(self) -> None:
        """Everything that waits now, run by run."""
        async with new_session() as db:
            waiting = await db.scalars(
                select(Run)
                .where(
                    Run.source_id == source_id(),
                    Run.id.in_(select(InboxEvent.run_id).where(_is_waiting())),
                )
                .order_by(Run.created_at)
            )
            runs = list(waiting)
        await asyncio.gather(*(self._handle_events_of(self.context(run)) for run in runs))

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
            async with new_session.begin() as db:
                if handler:
                    await handler(db, run, event)
                await db.execute(
                    update(InboxEvent)
                    .where(InboxEvent.id == event_id)
                    .values(status="DONE", processed_at=datetime.now(UTC), last_error=None)
                )
            if event.kind == "RULE_CHANGE":
                self._read_new_rules(run, event.payload["bank"])
        except Exception as error:  # one bad event must not stop the others
            log.exception("%s: event %s (%s) failed", run.name, event.n, event.kind)
            await _try_later(event, error)

    def _read_new_rules(self, run: RunContext, bank_id: str) -> None:
        """Right away, because reading takes a while and the next freeze needs them."""
        now = run.clock.now() if run.clock else datetime.now(UTC)

        async def read() -> None:
            await rules_of(run.run_id, bank_id, now, patient=True)
            run.wake_all()  # the cases didn't wait for it

        task = asyncio.create_task(read())
        self._reading.add(task)
        task.add_done_callback(self._reading.discard)


def _is_waiting():
    return (InboxEvent.status == "NEW") & or_(
        InboxEvent.locked_until.is_(None), InboxEvent.locked_until < datetime.now(UTC)
    )


async def _try_later(event: InboxEvent, error: Exception) -> None:
    gives_up = event.attempts >= MOST_ATTEMPTS
    async with new_session.begin() as db:
        await db.execute(
            update(InboxEvent)
            .where(InboxEvent.id == event.id)
            .values(
                status="FAILED" if gives_up else "NEW",
                locked_until=datetime.now(UTC) + timedelta(seconds=2**event.attempts),
                # Only the kind of error. Its text may repeat what a customer wrote.
                last_error=type(error).__name__,
            )
        )
