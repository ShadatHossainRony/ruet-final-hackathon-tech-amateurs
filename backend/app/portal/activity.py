"""What happens across all banks, and what went wrong. Only for admins."""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from app.db.models import Action, Case, Freeze, InboxEvent, LLMCall, Message, Run
from app.portal.access import Database
from app.portal.case_list import HOLDS_MONEY

router = APIRouter(prefix="/admin")

MOST_ROWS = 100


class Overview(BaseModel):
    messages: int
    answered_without_case: int
    cases_by_status: dict[str, int]
    cases_by_outcome: dict[str, int]
    stolen: int
    frozen: int
    waiting_events: int
    failures: int


class Failure(BaseModel):
    kind: Literal["EVENT", "ACTION", "MODEL_CALL"]
    what: str
    status: str
    reason: str | None
    attempts: int
    run: str | None
    case_id: uuid.UUID | None
    at: datetime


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
        failures=len(await get_failures(db, run)),
    )


@router.get("/failures")
async def get_failures(db: Database, run: uuid.UUID | None = None) -> list[Failure]:
    """The newest failures of each kind."""
    events = (
        select(InboxEvent, Run.city_run_id)
        .join(Run, Run.id == InboxEvent.run_id)
        .where(InboxEvent.status == "FAILED")
        .order_by(InboxEvent.id.desc())
    )
    actions = (
        select(Action, Case.id, Run.city_run_id)
        .join(Case, Case.id == Action.case_id)
        .join(Run, Run.id == Case.run_id)
        .where(Action.status.in_(("FAILED", "UNKNOWN")))
        .order_by(Action.updated_at.desc())
    )
    calls = (
        select(LLMCall, func.coalesce(LLMCall.case_id, Message.case_id), Run.city_run_id)
        .outerjoin(Message, Message.id == LLMCall.message_id)
        .outerjoin(Run, Run.id == LLMCall.run_id)
        .where(LLMCall.status != "OK")
        .order_by(LLMCall.id.desc())
    )
    if run:
        events, actions, calls = (query.where(Run.id == run) for query in (events, actions, calls))

    failures = [
        Failure(
            kind="EVENT",
            what=event.kind,
            status=event.status,
            reason=event.last_error,
            attempts=event.attempts,
            run=run_name,
            case_id=None,
            at=event.processed_at or event.received_at,
        )
        for event, run_name in await db.execute(events.limit(MOST_ROWS))
    ]
    failures += [
        Failure(
            kind="ACTION",
            what=action.type,
            status=action.status,
            reason=action.reason,
            attempts=action.attempts,
            run=run_name,
            case_id=case_id,
            at=action.updated_at,
        )
        for action, case_id, run_name in await db.execute(actions.limit(MOST_ROWS))
    ]
    failures += [
        Failure(
            kind="MODEL_CALL",
            what=call.purpose,
            status=call.status,
            reason=None,
            attempts=1,
            run=run_name,
            case_id=case_id,
            at=call.created_at,
        )
        for call, case_id, run_name in await db.execute(calls.limit(MOST_ROWS))
    ]
    return sorted(failures, key=lambda failure: failure.at, reverse=True)
