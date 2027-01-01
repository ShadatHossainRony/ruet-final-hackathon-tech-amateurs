"""What the language model costs. An estimate from the tokens and the price list."""

import uuid
from decimal import Decimal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from app.db.models import Case, LLMCall, Message, Run
from app.portal.access import Database

router = APIRouter(prefix="/admin")


class CostOfPurpose(BaseModel):
    purpose: str
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal


class CostOfCase(BaseModel):
    case_id: uuid.UUID
    city_case_id: str | None
    run: str
    summary: str | None
    calls: int
    cost_usd: Decimal


class Costs(BaseModel):
    """The total is always the sum of all cases, messages without a case, and shared work."""

    total_usd: Decimal
    calls: int
    without_case_usd: Decimal
    calls_without_case: int
    shared_usd: Decimal  # for no single message or case, such as reading the rules of a bank
    calls_shared: int
    calls_of_unknown_cost: int
    by_purpose: list[CostOfPurpose]
    by_case: list[CostOfCase]


@router.get("/costs")
async def get_costs(db: Database, run: uuid.UUID | None = None) -> Costs:
    # A call for a message counts toward the case that the message later became part of.
    query = (
        select(
            LLMCall.purpose,
            LLMCall.model,
            LLMCall.cost_usd,
            LLMCall.input_tokens,
            LLMCall.output_tokens,
            LLMCall.status,
            LLMCall.message_id,
            func.coalesce(LLMCall.case_id, Message.case_id).label("case_id"),
        )
        .outerjoin(Message, Message.id == LLMCall.message_id)
        .outerjoin(Case, Case.id == LLMCall.case_id)
    )
    if run:
        query = query.where(func.coalesce(LLMCall.run_id, Message.run_id, Case.run_id) == run)
    calls = query.subquery()

    count, cost = func.count(), func.coalesce(func.sum(calls.c.cost_usd), 0)
    by_purpose = await db.execute(
        select(
            calls.c.purpose,
            calls.c.model,
            count,
            func.coalesce(func.sum(calls.c.input_tokens), 0),
            func.coalesce(func.sum(calls.c.output_tokens), 0),
            cost,
        )
        .group_by(calls.c.purpose, calls.c.model)
        .order_by(cost.desc())
    )
    by_case = await db.execute(
        select(Case.id, Case.city_case_id, Run.city_run_id, Case.summary, count, cost)
        .select_from(calls)
        .join(Case, Case.id == calls.c.case_id)
        .join(Run, Run.id == Case.run_id)
        .group_by(Case.id, Run.id)
        .order_by(cost.desc())
    )
    total = (await db.execute(select(count, cost).select_from(calls))).one()
    rest = select(count, cost).select_from(calls).where(calls.c.case_id.is_(None))
    without_case = (await db.execute(rest.where(calls.c.message_id.is_not(None)))).one()
    shared = (await db.execute(rest.where(calls.c.message_id.is_(None)))).one()
    # We stopped waiting for these, but the provider may have finished and charged for them.
    unknown = await db.scalar(select(count).select_from(calls).where(calls.c.status == "TIMEOUT"))
    return Costs(
        total_usd=total[1],
        calls=total[0],
        without_case_usd=without_case[1],
        calls_without_case=without_case[0],
        shared_usd=shared[1],
        calls_shared=shared[0],
        calls_of_unknown_cost=unknown or 0,
        by_purpose=[
            CostOfPurpose(**dict(zip(CostOfPurpose.model_fields, row, strict=True)))
            for row in by_purpose
        ],
        by_case=[
            CostOfCase(**dict(zip(CostOfCase.model_fields, row, strict=True))) for row in by_case
        ],
    )
