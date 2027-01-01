"""What happens across all banks, and what went wrong. Only for admins."""

import uuid
from collections import Counter
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, cast, exists, func, select
from sqlalchemy.dialects.postgresql import INTERVAL
from sqlalchemy.orm import aliased

from app.db.models import (
    Action,
    Bank,
    Case,
    CaseBank,
    CaseStep,
    Freeze,
    InboxEvent,
    LLMCall,
    Message,
    Run,
)
from app.portal.access import Database
from app.portal.case_list import HOLDS_MONEY, work_went_on, worked_later
from app.records.masking import Mask

router = APIRouter(prefix="/admin")

MOST_ROWS = 100
LATEST_STEPS = 30
# The second attempt starts right after the first, or after a short wait.
SECOND_ATTEMPT_WITHIN = timedelta(seconds=6)


class Overview(BaseModel):
    messages: int
    answered_without_case: int
    cases_by_status: dict[str, int]
    cases_by_outcome: dict[str, int]
    stolen: int
    frozen: int
    waiting_events: int
    failures: int  # without the repaired ones


class Failure(BaseModel):
    kind: Literal["EVENT", "ACTION", "MODEL_CALL", "CASE_WORK"]
    what: str  # a code, or a sentence for CASE_WORK
    status: str
    reason: str | None
    attempts: int
    repaired: bool  # a later attempt worked, or the work on the case went on
    model: str | None
    bank_id: str | None
    run: str | None
    case_id: uuid.UUID | None
    city_case_id: str | None
    at: datetime


class BankActivity(BaseModel):
    bank_id: str
    cases: int
    open_cases: int
    frozen: int  # on accounts at this bank
    failures: int


class LatestStep(BaseModel):
    id: int
    at: datetime  # real time
    city_at: datetime
    run: str
    bank_id: str | None
    case_id: uuid.UUID
    city_case_id: str | None
    kind: str
    title: str
    status: str


class WaitingMessage(BaseModel):
    """The caller has no answer yet. With a case, the answer comes when the case is closed."""

    id: uuid.UUID
    run: str
    bank_id: str
    customer_name: str
    text: str
    case_id: uuid.UUID | None
    city_case_id: str | None
    city_at: datetime


class Activity(BaseModel):
    banks: list[BankActivity]
    steps: list[LatestStep]
    waiting: list[WaitingMessage]


@router.get("/overview")
async def get_overview(db: Database, run: uuid.UUID | None = None) -> Overview:
    def only(query, run_id):
        return query.where(run_id == run) if run else query

    async def count_by(what) -> dict[str, int]:
        query = select(what, func.count()).where(what.is_not(None)).group_by(what)
        return dict((await db.execute(only(query, Case.run_id))).all())

    async def one(query, run_id) -> int:
        return int(await db.scalar(only(query, run_id)) or 0)

    return Overview(
        messages=await one(select(func.count(Message.id)), Message.run_id),
        answered_without_case=await one(
            select(func.count(Message.id)).where(
                Message.case_id.is_(None), Message.replied_at.is_not(None)
            ),
            Message.run_id,
        ),
        cases_by_status=await count_by(Case.status),
        cases_by_outcome=await count_by(Case.outcome),
        stolen=await one(
            select(func.sum(Case.stolen_amount)).where(
                Case.kind == "THEFT", Case.outcome.is_distinct_from("DUPLICATE")
            ),
            Case.run_id,
        ),
        frozen=await one(
            select(func.sum(Freeze.amount)).where(Freeze.status.in_(HOLDS_MONEY)), Freeze.run_id
        ),
        waiting_events=await one(
            select(func.count(InboxEvent.id)).where(InboxEvent.status.in_(("NEW", "WORKING"))),
            InboxEvent.run_id,
        ),
        failures=sum(not failure.repaired for failure in await get_failures(db, run)),
    )


@router.get("/activity")
async def get_activity(db: Database, run: uuid.UUID | None = None) -> Activity:
    """Who is busy, what happened last, and who still waits."""
    return Activity(
        banks=await _banks(db, run),
        steps=await _latest_steps(db, run),
        waiting=await _waiting_messages(db, run),
    )


async def _banks(db: Database, run: uuid.UUID | None) -> list[BankActivity]:
    case_id = CaseBank.case_id.distinct()
    cases = (
        select(
            CaseBank.bank_id,
            func.count(case_id),
            func.count(case_id).filter(Case.status != "CLOSED"),
        )
        .join(Case, Case.id == CaseBank.case_id)
        .group_by(CaseBank.bank_id)
    )
    frozen = (
        select(Freeze.bank_id, func.sum(Freeze.amount))
        .where(Freeze.status.in_(HOLDS_MONEY))
        .group_by(Freeze.bank_id)
    )
    if run:
        cases, frozen = cases.where(Case.run_id == run), frozen.where(Freeze.run_id == run)
    cases_of = {bank_id: counts for bank_id, *counts in await db.execute(cases)}
    frozen_at = dict((await db.execute(frozen)).all())
    failures_of = Counter(
        failure.bank_id for failure in await get_failures(db, run) if not failure.repaired
    )
    return [
        BankActivity(
            bank_id=bank_id,
            cases=cases_of.get(bank_id, (0, 0))[0],
            open_cases=cases_of.get(bank_id, (0, 0))[1],
            frozen=int(frozen_at.get(bank_id, 0)),
            failures=failures_of[bank_id],
        )
        for bank_id in await db.scalars(select(Bank.id).order_by(Bank.name))
    ]


async def _latest_steps(db: Database, run: uuid.UUID | None) -> list[LatestStep]:
    query = (
        select(
            CaseStep, func.coalesce(CaseStep.bank_id, Action.bank_id, _callers_bank()), Case, Run
        )
        .join(Case, Case.id == CaseStep.case_id)
        .join(Run, Run.id == Case.run_id)
        .outerjoin(Action, Action.id == CaseStep.action_id)
        .order_by(CaseStep.id.desc())
        .limit(LATEST_STEPS)
    )
    if run:
        query = query.where(Run.id == run)
    return [
        LatestStep(
            id=step.id,
            at=step.created_at,
            city_at=step.city_at,
            run=its_run.city_run_id,
            bank_id=bank_id,
            case_id=case.id,
            city_case_id=case.city_case_id,
            kind=step.kind,
            title=step.title,
            status=step.status,
        )
        for step, bank_id, case, its_run in await db.execute(query)
    ]


async def _waiting_messages(db: Database, run: uuid.UUID | None) -> list[WaitingMessage]:
    """The ones without a case first, because nothing was done for them yet."""
    query = (
        select(Message, Case.city_case_id, Run.city_run_id)
        .join(Run, Run.id == Message.run_id)
        .outerjoin(Case, Case.id == Message.case_id)
        .where(Message.replied_at.is_(None), Case.status.is_distinct_from("CLOSED"))
        .order_by(Message.case_id.is_not(None), Message.city_at)
        .limit(MOST_ROWS)
    )
    if run:
        query = query.where(Run.id == run)
    mask = Mask(None)  # shortens the phone numbers in the text
    return [
        mask.clean(
            WaitingMessage(
                id=message.id,
                run=run_name,
                bank_id=message.bank_id,
                customer_name=message.customer_name,
                text=message.body,
                case_id=message.case_id,
                city_case_id=case_name,
                city_at=message.city_at,
            )
        )
        for message, case_name, run_name in await db.execute(query)
    ]


def _callers_bank() -> ColumnElement[str]:
    return (
        select(func.min(CaseBank.bank_id))
        .where(CaseBank.case_id == Case.id, CaseBank.role == "VICTIM")
        .correlate(Case)
        .scalar_subquery()
    )


@router.get("/failures")
async def get_failures(db: Database, run: uuid.UUID | None = None) -> list[Failure]:
    """The newest failures of each kind."""
    failures = [
        *await _failed_events(db, run),
        *await _failed_actions(db, run),
        *await _failed_model_calls(db, run),
        *await _failed_case_work(db, run),
    ]
    return sorted(failures, key=lambda failure: failure.at, reverse=True)


async def _failed_events(db: Database, run: uuid.UUID | None) -> list[Failure]:
    query = (
        select(InboxEvent, InboxEvent.payload["bank"].astext, Run.city_run_id)
        .join(Run, Run.id == InboxEvent.run_id)
        .where(InboxEvent.status == "FAILED")
        .order_by(InboxEvent.id.desc())
        .limit(MOST_ROWS)
    )
    if run:
        query = query.where(Run.id == run)
    return [
        Failure(
            kind="EVENT",
            what=event.kind,
            status=event.status,
            reason=event.last_error,
            attempts=event.attempts,
            repaired=False,
            model=None,
            bank_id=bank_id,
            run=run_name,
            case_id=None,
            city_case_id=None,
            at=event.processed_at or event.received_at,
        )
        for event, bank_id, run_name in await db.execute(query)
    ]


async def _failed_actions(db: Database, run: uuid.UUID | None) -> list[Failure]:
    bank_id = func.coalesce(Action.bank_id, _callers_bank())
    repaired = and_(Action.status == "FAILED", worked_later())
    query = (
        select(Action, Case, bank_id, repaired, Run.city_run_id)
        .join(Case, Case.id == Action.case_id)
        .join(Run, Run.id == Case.run_id)
        .where(Action.status.in_(("FAILED", "UNKNOWN")))
        .order_by(Action.updated_at.desc())
        .limit(MOST_ROWS)
    )
    if run:
        query = query.where(Run.id == run)
    return [
        Failure(
            kind="ACTION",
            what=action.type,
            status=action.status,
            reason=action.reason,
            attempts=action.attempts,
            repaired=was_repaired,
            model=None,
            bank_id=its_bank,
            run=run_name,
            case_id=case.id,
            city_case_id=case.city_case_id,
            at=action.updated_at,
        )
        for action, case, its_bank, was_repaired, run_name in await db.execute(query)
    ]


async def _failed_model_calls(db: Database, run: uuid.UUID | None) -> list[Failure]:
    query = (
        select(
            LLMCall,
            Case,
            func.coalesce(Message.bank_id, _callers_bank()),
            _second_attempt_worked(),
            Run.city_run_id,
        )
        .outerjoin(Message, Message.id == LLMCall.message_id)
        .outerjoin(Case, Case.id == func.coalesce(LLMCall.case_id, Message.case_id))
        .outerjoin(Run, Run.id == func.coalesce(LLMCall.run_id, Case.run_id))
        .where(LLMCall.status != "OK")
        .order_by(LLMCall.id.desc())
        .limit(MOST_ROWS)
    )
    if run:
        query = query.where(Run.id == run)
    return [
        Failure(
            kind="MODEL_CALL",
            what=call.purpose,
            status=call.status,
            reason=None,
            attempts=1,
            repaired=repaired,
            model=call.model,
            bank_id=bank_id,
            run=run_name,
            case_id=case.id if case else None,
            city_case_id=case.city_case_id if case else None,
            at=call.created_at,
        )
        for call, case, bank_id, repaired, run_name in await db.execute(query)
    ]


async def _failed_case_work(db: Database, run: uuid.UUID | None) -> list[Failure]:
    """Errors in our own work on a case."""
    query = (
        select(
            CaseStep,
            Case,
            func.coalesce(CaseStep.bank_id, _callers_bank()),
            work_went_on(),
            Run.city_run_id,
        )
        .join(Case, Case.id == CaseStep.case_id)
        .join(Run, Run.id == Case.run_id)
        .where(CaseStep.kind == "ERROR", CaseStep.status == "FAILED")
        .order_by(CaseStep.id.desc())
        .limit(MOST_ROWS)
    )
    if run:
        query = query.where(Run.id == run)
    return [
        Failure(
            kind="CASE_WORK",
            what=step.title,
            status=step.status,
            reason=step.reason,
            attempts=1,
            repaired=went_on,
            model=None,
            bank_id=bank_id,
            run=run_name,
            case_id=case.id,
            city_case_id=case.city_case_id,
            at=step.created_at,
        )
        for step, case, bank_id, went_on, run_name in await db.execute(query)
    ]


def _second_attempt_worked() -> ColumnElement[bool]:
    """Each attempt is an own row, and only the time tells which two belong together."""
    second = aliased(LLMCall)
    started_at = second.created_at - func.make_interval(
        0, 0, 0, 0, 0, 0, second.latency_ms / 1000.0
    )
    return exists().where(
        second.id > LLMCall.id,
        second.status == "OK",
        second.purpose == LLMCall.purpose,
        *(
            getattr(second, name).is_not_distinct_from(getattr(LLMCall, name))
            for name in ("run_id", "case_id", "message_id")
        ),
        started_at <= LLMCall.created_at + cast(SECOND_ATTEMPT_WITHIN, INTERVAL),
    )
