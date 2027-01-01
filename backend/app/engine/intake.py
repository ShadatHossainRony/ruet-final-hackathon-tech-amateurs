"""Decides what a new message needs: a reply, a new case, or a place in an open case."""

import uuid
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.city.models import Transfer
from app.db.models import Case, CaseBank, CaseTransfer, Evidence, Message
from app.db.session import new_session
from app.engine import words
from app.engine.answers import shared_doubt
from app.engine.context import RunContext
from app.engine.questions import answer_question
from app.engine.transfers import REPORTED, Found, find_transfer
from app.engine.understanding import Understanding, understand
from app.engine.words import Say, taka
from app.records.steps import add_step

WAIT_FOR_THE_MODEL = timedelta(minutes=15)
WAIT_WITH_AN_ID = timedelta(minutes=3)  # then we start from the transfer that it names
SECONDS_BETWEEN_TRIES = 10
ANSWER_BEFORE_THE_END = timedelta(minutes=5)
CASH = "CASH"  # the city's name for money that left the banks

STORY_IN_WORDS = {
    "CODE_SHARED": "The caller gave a code to somebody",
    "IMPERSONATION": "Somebody pretended to be a person or office the caller trusts",
    "PRIZE_OR_JOB": "The caller paid for a promised prize, job or profit",
    "UNKNOWN_PAYMENT": "The caller says they did not make the payment",
    "SENT_BY_MISTAKE": "The caller sent the money to the wrong account",
    "GOODS_DISPUTE": "The caller paid for goods or services",
    "UNCLEAR": "The caller has not said how it happened",
}


async def take_message(run: RunContext, id_: uuid.UUID) -> None:
    async with new_session() as db:
        message = await db.get_one(Message, id_)
    if message.case_id or message.replied_at:
        return  # finished in the meantime
    claims = run.understood.get(id_) or await understand(
        message.body,
        at=message.city_at,
        run_id=run.run_id,
        message_id=id_,
        transfer_ref=message.transfer_ref,
    )
    if claims.read_by_model:
        run.understood[id_] = claims
    elif run.clock.now() < min(
        message.city_at + (WAIT_WITH_AN_ID if message.transfer_ref else WAIT_FOR_THE_MODEL),
        run.clock.ends_at - ANSWER_BEFORE_THE_END,
    ):
        # A reply is final, and nobody has read whether this is a theft.
        run.look_again(id_, SECONDS_BETWEEN_TRIES)
        return

    if claims.intent == "THEFT":
        found = await find_transfer(run, message.customer_accounts, claims, message.transfer_ref)
        async with run.grouping:
            await _add_to_case(run, message, claims, found)
    elif claims.intent == "FREEZE_COMPLAINT":
        await _open_complaint(run, message, claims)
    else:
        say = _what_to_say(message, claims)
        answer = None
        if claims.intent == "QUESTION" and say is words.RECEIVED:
            answer = await answer_question(run, message, claims)
        text = answer.text if answer else say.fixed(claims.language)
        await _reply(run, message, claims, text, answer.sources if answer else [])


def _what_to_say(message: Message, claims: Understanding) -> Say:
    others = set(claims.account_ids) - set(message.customer_accounts)
    if claims.about == "COURT_ORDER":
        return words.COURT
    if claims.about == "GOODS_DISPUTE":
        return words.DISPUTE
    if claims.about == "SOMEONE_ELSES_ACCOUNT" or others:
        return words.ONLY_THE_OWNER
    return words.RECEIVED


async def _reply(
    run: RunContext, message: Message, claims: Understanding, text: str, sources: list[str]
) -> None:
    await run.city.reply(message.message_id, text)
    async with new_session.begin() as db:
        await db.execute(
            update(Message)
            .where(Message.id == message.id)
            .values(
                intent=claims.intent,
                language=claims.language,
                reply=text,
                reply_sources=sources,
                replied_at=func.now(),
            )
        )


async def _add_to_case(
    run: RunContext, message: Message, claims: Understanding, found: Found
) -> None:
    """Callers who mean the same transfer share a case. Everybody else gets their own."""
    async with new_session.begin() as db:
        case = None
        if found.transfer:
            case = await db.scalar(
                select(Case)
                .join(Evidence, Evidence.case_id == Case.id)
                .where(
                    Case.run_id == run.run_id,
                    Case.kind == "THEFT",
                    Case.status != "CLOSED",
                    Evidence.evidence_id == found.transfer.ref,
                    Evidence.info == REPORTED,
                )
            )
        is_new = case is None
        if case is None:
            case = _new_theft(run, message, found.transfer)
            db.add(case)
            await db.flush()
        # Also when another caller opened the case: this bank answers its own customer.
        await _add_bank(db, case.id, message.bank_id, "VICTIM")
        await _connect(db, run, message, claims, case.id)
        if is_new and found.transfer:
            await save_reported_transfer(db, run, case.id, found.transfer)
        if is_new:
            await add_lookup_step(db, run, case.id, found)
    run.wake(case.id)


def _new_theft(run: RunContext, message: Message, transfer: Transfer | None) -> Case:
    amount = f" of {taka(transfer.amount)}" if transfer else ""
    return Case(
        run_id=run.run_id,
        kind="THEFT",
        status="OPEN",
        summary=f"A customer of {message.bank_id} reports a theft{amount}.",
        stolen_amount=transfer.amount if transfer else None,
        opened_at=run.clock.now(),
    )


async def _open_complaint(run: RunContext, message: Message, claims: Understanding) -> None:
    async with new_session.begin() as db:
        case = Case(
            run_id=run.run_id,
            kind="FREEZE_COMPLAINT",
            status="OPEN",
            summary=f"A customer of {message.bank_id} asks for frozen money to be released.",
            opened_at=run.clock.now(),
        )
        db.add(case)
        await db.flush()
        await _add_bank(db, case.id, message.bank_id, "VICTIM")
        await _connect(db, run, message, claims, case.id)
    run.wake(case.id)


async def _connect(
    db: AsyncSession, run: RunContext, message: Message, claims: Understanding, case_id: uuid.UUID
) -> None:
    """Puts the message into the case and records what we understood."""
    await db.execute(
        update(Message)
        .where(Message.id == message.id)
        .values(case_id=case_id, intent=claims.intent, language=claims.language)
    )
    doubts = [shared_doubt(claims)]
    if claims.gives_orders_to_the_system:
        doubts.append("The message tries to give orders to our system. They have no effect.")
    await add_step(
        db,
        case_id,
        "MESSAGE",
        f"A customer of {message.bank_id} wrote to us",
        city_at=message.city_at,
        reason=f"{STORY_IN_WORDS[claims.story]}." if claims.intent == "THEFT" else None,
        uncertainty=" ".join(doubt for doubt in doubts if doubt) or None,
        bank_id=message.bank_id,
        detail={
            "customer": message.customer_name,
            "message_id": message.message_id,
            "text": message.body,
            "understood": claims.as_detail(),
        },
    )


async def save_reported_transfer(
    db: AsyncSession, run: RunContext, case_id: uuid.UUID, transfer: Transfer
) -> None:
    await _add_bank(db, case_id, transfer.from_bank, "VICTIM")
    if transfer.to_bank != CASH:
        await _add_bank(db, case_id, transfer.to_bank, "HOLDER")
    db.add(
        Evidence(
            run_id=run.run_id,
            case_id=case_id,
            evidence_id=transfer.ref,
            kind="TRANSFER",
            info=REPORTED,
            city_at=transfer.at,
        )
    )
    db.add(
        CaseTransfer(
            case_id=case_id,
            ref=transfer.ref,
            from_account=transfer.from_account,
            from_bank=transfer.from_bank,
            to_account=transfer.to_account,
            to_bank=transfer.to_bank,
            amount=transfer.amount,
            stolen=transfer.amount,
            city_at=transfer.at,
        )
    )


async def add_lookup_step(
    db: AsyncSession, run: RunContext, case_id: uuid.UUID, found: Found
) -> None:
    transfer = found.transfer
    if transfer is None:
        title = "We don't know yet which transfer the caller means"
    else:
        title = (
            f"{transfer.ref}: {taka(transfer.amount)} went from {transfer.from_account} "
            f"to {transfer.to_account}"
        )
    await add_step(
        db,
        case_id,
        "LOOKUP",
        title,
        city_at=run.clock.now(),
        reason=found.how,
        uncertainty=found.doubt,
        evidence_ids=[transfer.ref] if transfer else [],
    )


async def _add_bank(db: AsyncSession, case_id: uuid.UUID, bank_id: str, role: str) -> None:
    await db.execute(
        insert(CaseBank)
        .values(case_id=case_id, bank_id=bank_id, role=role)
        .on_conflict_do_nothing()
    )
