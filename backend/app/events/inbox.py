"""Saves the events of Byte City, each one exactly once."""

import hashlib
import json
import logging
import uuid
from datetime import datetime
from functools import lru_cache
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import InboxEvent, Run, RunBank
from app.records.codes import hide_code

log = logging.getLogger(__name__)


@lru_cache
def source_id() -> str:
    """Keeps the runs of the Test Runner and the Evaluator apart. Both have an R-1."""
    settings = get_settings()
    # Without the last slash, as in the client: the same city must stay the same.
    source = f"{settings.city_url.rstrip('/')} {settings.city_key.get_secret_value()}"
    return hashlib.sha256(source.encode()).hexdigest()[:12]


async def save_event(session: AsyncSession, event: dict[str, Any]) -> bool:
    """Returns False if we already had this event. The caller commits."""
    city_run_id, n = event["run_id"], event["n"]
    payload_hash = _hash(event)
    await _wait_for_our_turn(session, city_run_id)

    run = await session.scalar(
        select(Run)
        .where(Run.source_id == source_id(), Run.city_run_id == city_run_id)
        .order_by(Run.incarnation.desc())
        .limit(1)
    )
    if run is None:
        run = await _add_run(session, city_run_id, incarnation=1)
    else:
        known_hash = await session.scalar(
            select(InboxEvent.payload_hash).where(InboxEvent.run_id == run.id, InboxEvent.n == n)
        )
        if known_hash == payload_hash:
            return False
        if known_hash is not None:
            if event["kind"] != "BANK_JOINED":
                log.warning("Event %s of %s came again with other content", n, city_run_id)
                return False
            # A new token under a known number: a new Test Runner counts from R-1 again.
            run = await _add_run(session, city_run_id, incarnation=run.incarnation + 1)

    payload = dict(event)
    if event["kind"] == "BANK_JOINED":
        await _keep_token(session, run.id, event["bank"], payload.pop("token"))
    if event["kind"] == "ACTION_RESULT":
        payload["result"] = hide_code(event["result"])
    session.add(
        InboxEvent(
            run_id=run.id,
            n=n,
            kind=event["kind"],
            city_at=datetime.fromisoformat(event["at"]),
            payload=payload,
            payload_hash=payload_hash,
        )
    )
    return True


async def _wait_for_our_turn(session: AsyncSession, city_run_id: str) -> None:
    """Two events of one run are saved one after the other, until the commit."""
    key = func.hashtextextended(f"{source_id()} {city_run_id}", 0)
    await session.execute(select(func.pg_advisory_xact_lock(key)))


async def _add_run(session: AsyncSession, city_run_id: str, incarnation: int) -> Run:
    run = Run(source_id=source_id(), city_run_id=city_run_id, incarnation=incarnation)
    session.add(run)
    await session.flush()
    log.info("New run %s, number %s with this name", city_run_id, incarnation)
    return run


async def _keep_token(session: AsyncSession, run_id: uuid.UUID, bank_id: str, token: str) -> None:
    await session.execute(
        insert(RunBank)
        .values(run_id=run_id, bank_id=bank_id, token=token)
        .on_conflict_do_update(
            index_elements=[RunBank.run_id, RunBank.bank_id],
            set_={"token": token, "connected_at": None},
        )
    )


def _hash(event: dict[str, Any]) -> bytes:
    # Only the token tells a new run from an old one. The rest could be written differently
    # when we read the event again from the city's inbox, for example the time.
    content = (
        event["token"] if event["kind"] == "BANK_JOINED" else json.dumps(event, sort_keys=True)
    )
    return hashlib.sha256(content.encode()).digest()
