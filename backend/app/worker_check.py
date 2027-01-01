"""Is the worker alive? Docker asks with: python -m app.worker_check"""

import asyncio
import sys

from sqlalchemy import func, select

from app.db.models import Heartbeat
from app.db.session import engine, new_session

OLDEST_HEARTBEAT = 30  # seconds


async def is_alive() -> bool:
    async with new_session() as db:
        seconds = await db.scalar(
            select(func.extract("epoch", func.now() - Heartbeat.beat_at)).where(
                Heartbeat.name == "worker"
            )
        )
    return seconds is not None and seconds <= OLDEST_HEARTBEAT


async def main() -> None:
    alive = await is_alive()
    await engine.dispose()
    sys.exit(0 if alive else "The worker has no fresh heartbeat.")


if __name__ == "__main__":
    asyncio.run(main())
