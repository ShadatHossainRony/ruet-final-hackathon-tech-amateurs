"""The list of cases, with the urgent and unsure ones first."""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, column, exists, func, or_, select, table, true
from sqlalchemy.orm import aliased

from app.db.models import Action, Case, CaseBank, CaseLink, CaseStep, Freeze, Message, Run
from app.portal.access import Database, Viewer, WithAccess
from app.records.masking import Mask

router = APIRouter()

MOST_ROWS = 200
HOLDS_MONEY = ("ACTIVE", "UNDER_REVIEW")

Attention = Literal["FREEZE_ENDS_SOON", "RULE_CHANGED", "ACTION_FAILED", "UNSURE"]

Linked = aliased(Case)
case_costs = table("case_costs", column("case_id"), column("cost_usd"))


class CaseSummary(BaseModel):
    id: uuid.UUID
    city_case_id: str | None
    run_id: uuid.UUID
    run: str
    kind: str
    status: str
    outcome: str | None
    confidence: str | None
    summary: str | None
    stolen: int | None
    frozen: int
    banks: list[str]
    our_role: list[str]
    attention: list[Attention]
    linked_cases: int  # also those of other banks, but only how many
    cost_usd: Decimal
    opened_at: datetime
    closed_at: datetime | None


def may_see(viewer: Viewer) -> ColumnElement[bool]:
    """A bank sees a case only if it is part of it."""
    if viewer.bank_id is None:
        return true()
    return exists().where(CaseBank.case_id == Case.id, CaseBank.bank_id == viewer.bank_id)


def worked_later() -> ColumnElement[bool]:
    """A later action of the same type worked, so the failure of this one is repaired."""
    later = aliased(Action)
    return exists().where(
        later.case_id == Action.case_id,
        later.type == Action.type,
        later.status == "DONE",
        later.created_at > Action.created_at,
    )


def _reasons_for_attention() -> dict[Attention, ColumnElement[bool]]:
    def has_freeze(*conditions: ColumnElement[bool]) -> ColumnElement[bool]:
        return exists().where(Freeze.case_id == Case.id, *conditions)

    newest_doubt = (
        select(CaseStep.uncertainty)
        .where(CaseStep.case_id == Case.id, CaseStep.kind == "DECISION")
        .order_by(CaseStep.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    return {
        # Also for closed cases: closing doesn't keep a temporary freeze alive.
        "FREEZE_ENDS_SOON": has_freeze(
            Freeze.kind == "TEMPORARY", Freeze.status.in_(("STARTING", "ACTIVE"))
        ),
        "RULE_CHANGED": has_freeze(Freeze.status == "UNDER_REVIEW"),
        "ACTION_FAILED": (Case.status != "CLOSED")
        & exists().where(
            Action.case_id == Case.id,
            or_(Action.status == "UNKNOWN", and_(Action.status == "FAILED", ~worked_later())),
        ),
        "UNSURE": or_(
            func.coalesce(Case.confidence == "LOW", False),
            newest_doubt.is_not(None),
            exists().where(
                CaseStep.case_id == Case.id,
                CaseStep.kind == "CLOSE",
                CaseStep.uncertainty.is_not(None),
            ),
        ),
    }


def _linked_cases() -> ColumnElement[int]:
    return (
        select(func.count(Linked.id.distinct()))
        .select_from(CaseLink)
        .join(Linked, Linked.id.in_((CaseLink.case_a, CaseLink.case_b)))
        .where(Case.id.in_((CaseLink.case_a, CaseLink.case_b)), Linked.id != Case.id)
        .correlate(Case)
        .scalar_subquery()
    )


@router.get("/cases")
async def list_cases(
    viewer: WithAccess,
    db: Database,
    run: uuid.UUID | None = None,
    status: Literal["OPEN", "WAITING", "CLOSED"] | None = None,
    attention: Annotated[Attention | None, Query()] = None,
) -> list[CaseSummary]:
    conditions = []
    if run:
        conditions.append(Case.run_id == run)
    if status:
        conditions.append(Case.status == status)
    if attention:
        conditions.append(_reasons_for_attention()[attention])
    return await find_cases(db, viewer, conditions)


async def find_cases(
    db: Database, viewer: Viewer, conditions: Sequence[ColumnElement[bool]]
) -> list[CaseSummary]:
    reasons = _reasons_for_attention()
    frozen = (
        select(func.coalesce(func.sum(Freeze.amount), 0))
        .where(Freeze.case_id == Case.id, Freeze.status.in_(HOLDS_MONEY))
        .scalar_subquery()
    )
    cost = select(case_costs.c.cost_usd).where(case_costs.c.case_id == Case.id).scalar_subquery()
    urgent = or_(*(is_true for name, is_true in reasons.items() if name != "UNSURE"))
    rows = (
        await db.execute(
            select(Case, Run.city_run_id, frozen, cost, _linked_cases(), *reasons.values())
            .join(Run, Run.id == Case.run_id)
            .where(may_see(viewer), *conditions)
            .order_by(urgent.desc(), reasons["UNSURE"].desc(), Case.opened_at.desc())
            .limit(MOST_ROWS)
        )
    ).all()

    case_ids = [row[0].id for row in rows]
    banks = await _banks_of(db, case_ids)
    masks = await masks_for(db, viewer, case_ids)
    return [
        masks[case.id].clean(
            CaseSummary(
                id=case.id,
                city_case_id=case.city_case_id,
                run_id=case.run_id,
                run=run_name,
                kind=case.kind,
                status=case.status,
                outcome=case.outcome,
                confidence=case.confidence,
                summary=case.summary,
                stolen=case.stolen_amount,
                frozen=frozen_amount,
                banks=sorted({bank for bank, _ in banks[case.id]}),
                our_role=sorted(role for bank, role in banks[case.id] if bank == viewer.bank_id),
                attention=[name for name, is_true in zip(reasons, flags, strict=True) if is_true],
                linked_cases=linked,
                cost_usd=cost_usd,
                opened_at=case.opened_at,
                closed_at=case.closed_at,
            )
        )
        for case, run_name, frozen_amount, cost_usd, linked, *flags in rows
    ]


async def _banks_of(
    db: Database, case_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[str, str]]]:
    banks = defaultdict(list)
    rows = await db.execute(
        select(CaseBank.case_id, CaseBank.bank_id, CaseBank.role).where(
            CaseBank.case_id.in_(case_ids)
        )
    )
    for case_id, bank_id, role in rows:
        banks[case_id].append((bank_id, role))
    return banks


async def masks_for(
    db: Database, viewer: Viewer, case_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, Mask]:
    """One mask per case, which also hides the names of other banks' callers."""
    names: dict[uuid.UUID, dict[str, str]] = {case_id: {} for case_id in case_ids}
    if viewer.bank_id is not None:
        rows = await db.execute(
            select(Message.case_id, Message.customer_name, Message.bank_id).where(
                Message.case_id.in_(case_ids), Message.bank_id != viewer.bank_id
            )
        )
        for case_id, name, bank_id in rows:
            names[case_id][name] = f"a customer of {bank_id}"
    return {case_id: Mask(viewer.bank_id, names[case_id]) for case_id in case_ids}
