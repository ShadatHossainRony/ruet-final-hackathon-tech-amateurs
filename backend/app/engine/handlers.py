"""What each event means. A handler saves facts and does nothing slow.

It may run again for the same event after a crash, so doing it twice must change nothing.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Case, CaseTransfer, File, Freeze, InboxEvent, Message, Run, RunBank
from app.documents.rules import save_rule_change
from app.engine.actions import save_result
from app.engine.answers import caller_update
from app.engine.context import RunContext
from app.engine.words import taka
from app.records.steps import add_step

log = logging.getLogger(__name__)

Handler = Callable[[AsyncSession, RunContext, InboxEvent], Awaitable[None]]


async def bank_joined(db: AsyncSession, run: RunContext, event: InboxEvent) -> None:
    bank_id = event.payload["bank"]
    token = await db.scalar(
        select(RunBank.token).where(RunBank.run_id == run.run_id, RunBank.bank_id == bank_id)
    )
    if token is None:
        return  # connected before
    await run.city.connect(bank_id, token)
    await db.execute(
        update(RunBank)
        .where(RunBank.run_id == run.run_id, RunBank.bank_id == bank_id)
        .values(token=None, connected_at=func.now())
    )
    log.info("%s: %s is connected", run.name, bank_id)


async def run_started(db: AsyncSession, run: RunContext, event: InboxEvent) -> None:
    payload = event.payload
    await db.execute(
        update(Run)
        .where(Run.id == run.run_id, Run.status == "JOINING")
        .values(
            status="RUNNING",
            starts_at=datetime.fromisoformat(payload["starts_at"]),
            ends_at=datetime.fromisoformat(payload["ends_at"]),
            # The city sends 9.0, and only whole seconds are possible.
            seconds_per_minute=round(payload["seconds_per_minute"]),
        )
    )
    log.info("%s has started", run.name)


async def run_ended(db: AsyncSession, run: RunContext, event: InboxEvent) -> None:
    await db.execute(update(Run).where(Run.id == run.run_id).values(status="ENDED"))
    log.info("%s has ended", run.name)


async def message(db: AsyncSession, run: RunContext, event: InboxEvent) -> None:
    payload = event.payload
    customer = payload["customer"]
    await db.execute(
        insert(Message)
        .values(
            run_id=run.run_id,
            message_id=payload["id"],
            bank_id=payload["bank"],
            customer_id=customer["id"],
            customer_name=customer["name"],
            customer_accounts=customer["accounts"],
            body=payload["text"],
            transfer_ref=payload["transfer_ref"],
            reply_sources=[],
            city_at=event.city_at,
        )
        .on_conflict_do_nothing()
    )
    await save_files(db, run, payload["attachments"], payload["id"])


async def save_files(
    db: AsyncSession, run: RunContext, attachments: list[dict[str, Any]], message_id: str
) -> None:
    """Only that they exist. They are downloaded when a case needs them."""
    for attachment in attachments:
        await db.execute(
            insert(File)
            .values(
                run_id=run.run_id,
                file_id=attachment["id"],
                name=attachment["name"],
                message_id=message_id,
            )
            .on_conflict_do_nothing()
        )


async def rule_change(db: AsyncSession, run: RunContext, event: InboxEvent) -> None:
    await save_rule_change(db, run.city, event)
    payload = event.payload
    new_id = payload["document"]["id"]
    freezes = await db.scalars(
        select(Freeze).where(
            Freeze.run_id == run.run_id,
            Freeze.case_id.is_not(None),
            Freeze.freeze_id.in_(payload["freezes_under_review"]),
        )
    )
    for freeze in freezes:
        await add_step(
            db,
            freeze.case_id,
            "RULE_CHANGE",
            f"The rule behind the freeze {freeze.freeze_id} changed",
            city_at=event.city_at,
            reason=f"{new_id} replaces {payload['withdrawn']}. {freeze.bank_id} keeps the freeze "
            "only if we confirm it under the new rule.",
            document_ids=[new_id],
        )
    run.wake_all()  # what was impossible under the old rule may be possible now


async def transfer_seen(db: AsyncSession, run: RunContext, event: InboxEvent) -> None:
    """Money moved on an account that we watch. Every case whose money is there follows it."""
    cases = await db.scalars(
        select(CaseTransfer.case_id)
        .join(Case, Case.id == CaseTransfer.case_id)
        .where(
            Case.run_id == run.run_id,
            Case.status != "CLOSED",
            CaseTransfer.to_account == event.payload["account_id"],
        )
        .distinct()
    )
    for case_id in cases:
        run.wake(case_id)


async def freeze_lapsed(db: AsyncSession, run: RunContext, event: InboxEvent) -> None:
    payload = event.payload
    case_id = await db.scalar(
        update(Freeze)
        .where(
            Freeze.run_id == run.run_id,
            Freeze.freeze_id == payload["freeze_id"],
            Freeze.status != "LAPSED",
        )
        .values(status="LAPSED", expires_at=None)
        .returning(Freeze.case_id)
    )
    if case_id is None:
        return
    await add_step(
        db,
        case_id,
        "RESULT",
        f"The temporary freeze {payload['freeze_id']} ended: {taka(payload['amount'])} on "
        f"{payload['account_id']} can move again",
        city_at=event.city_at,
        status="FAILED",
        reason="It was not made permanent in time.",
    )
    run.wake(case_id)


async def action_result(db: AsyncSession, run: RunContext, event: InboxEvent) -> None:
    await save_result(db, run, event.payload["action_id"], event.payload["result"], event.city_at)


HANDLERS: dict[str, Handler] = {
    "BANK_JOINED": bank_joined,
    "RUN_STARTED": run_started,
    "RUN_ENDED": run_ended,
    "MESSAGE": message,
    "ACTION_RESULT": action_result,
    "CALLER_UPDATE": caller_update,
    "TRANSFER_SEEN": transfer_seen,
    "FREEZE_LAPSED": freeze_lapsed,
    "RULE_CHANGE": rule_change,
}
