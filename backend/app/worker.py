"""The worker process: python -m app.worker"""

import asyncio
import logging
import signal

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.db.models import Heartbeat
from app.db.session import engine, new_session
from app.documents.freeze_rules import prepare_freeze_rules
from app.documents.library import keep_library
from app.engine import loop
from app.logs import setup_logging

log = logging.getLogger(__name__)

BEAT_SECONDS = 5
SECONDS_BEFORE_PREPARING_AGAIN = 90


async def save_heartbeat() -> None:
    beat = insert(Heartbeat).values(name="worker", beat_at=func.now())
    beat = beat.on_conflict_do_update(
        index_elements=[Heartbeat.name], set_={"beat_at": beat.excluded.beat_at}
    )
    async with new_session.begin() as session:
        await session.execute(beat)


async def keep_beating(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await save_heartbeat()
        except SQLAlchemyError:
            log.warning("Could not save the heartbeat. Trying again")
        try:
            await asyncio.wait_for(stop.wait(), BEAT_SECONDS)
        except TimeoutError:
            pass


async def prepare_documents(stop: asyncio.Event) -> None:
    await keep_library(stop)
    while not stop.is_set():
        try:
            if await prepare_freeze_rules():
                return
        except SQLAlchemyError:
            log.exception("Could not prepare the freeze rules")
        # Until then, they are read when the first case needs them.
        try:
            await asyncio.wait_for(stop.wait(), SECONDS_BEFORE_PREPARING_AGAIN)
        except TimeoutError:
            pass


async def main() -> None:
    setup_logging(get_settings().log_level)
    stop = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)

    log.info("Worker started")
    # If the engine fails, the whole process ends and the container starts again.
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(keep_beating(stop))
        preparing = tasks.create_task(prepare_documents(stop))
        await loop.run(stop)
        preparing.cancel()  # reading a document may take longer than we have to stop
    await engine.dispose()
    log.info("Worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
