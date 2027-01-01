import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import or_, select

from app.db.models import Case, CaseBank, Freeze, Run
from app.engine.context import load_clock
from app.portal.access import Database, Viewer, WithAccess
from app.portal.documents import DocumentName, names_of_documents
from app.records.masking import Mask

router = APIRouter()

WhoseMoney = Literal["OUR_ACCOUNT", "OUR_CUSTOMERS_MONEY", "SAME_CASE"]


class FreezeRow(BaseModel):
    id: uuid.UUID
    freeze_id: str
    run: str
    case_id: uuid.UUID | None
    bank_id: str
    account_id: str
    amount: int
    kind: str
    status: str
    rule: DocumentName | None
    expires_at: datetime | None


class ListedFreeze(FreezeRow):
    city_case_id: str | None
    whose: WhoseMoney | None  # None for an admin
    minutes_left: int | None  # in city time, only for a temporary freeze in a run that started


def describe_freeze(freeze: Freeze, run_name: str, rule: DocumentName | None) -> FreezeRow:
    return FreezeRow(
        id=freeze.id,
        freeze_id=freeze.freeze_id,
        run=run_name,
        case_id=freeze.case_id,
        bank_id=freeze.bank_id,
        account_id=freeze.account_id,
        amount=freeze.amount,
        kind=freeze.kind,
        status=freeze.status,
        rule=rule,
        expires_at=freeze.expires_at,
    )


async def rules_of(db: Database, freezes: Sequence[Freeze]) -> dict[uuid.UUID, DocumentName]:
    """The rule behind each freeze, by the id of the freeze. A run can have own documents."""
    rules = {}
    for run_id in {freeze.run_id for freeze in freezes}:
        with_rule = [f for f in freezes if f.run_id == run_id and f.basis]
        names = await names_of_documents(db, run_id, {f.basis for f in with_rule})
        rules |= {f.id: names[f.basis] for f in with_rule}
    return rules


@router.get("/freezes")
async def list_freezes(
    viewer: WithAccess,
    db: Database,
    run: uuid.UUID | None = None,
    status: Literal["STARTING", "ACTIVE", "UNDER_REVIEW", "LAPSED", "RELEASED"] | None = None,
) -> list[ListedFreeze]:
    """Freezes on accounts of this bank, and those at other banks in cases it takes part in."""
    query = (
        select(Freeze, Run.city_run_id, Case.city_case_id)
        .join(Run, Run.id == Freeze.run_id)
        .outerjoin(Case, Case.id == Freeze.case_id)
    )
    if viewer.bank_id is not None:
        our_cases = select(CaseBank.case_id).where(CaseBank.bank_id == viewer.bank_id)
        query = query.where(
            or_(Freeze.bank_id == viewer.bank_id, Freeze.case_id.in_(our_cases)),
        )
    if run:
        query = query.where(Freeze.run_id == run)
    if status:
        query = query.where(Freeze.status == status)
    rows = (await db.execute(query.order_by(Freeze.updated_at.desc()).limit(200))).all()

    rules = await rules_of(db, [freeze for freeze, *_ in rows])
    roles = await _our_roles(db, viewer, [freeze.case_id for freeze, *_ in rows])
    clocks = {id_: await load_clock(db, id_) for id_ in {freeze.run_id for freeze, *_ in rows}}

    def describe(freeze: Freeze, run_name: str, case_name: str | None) -> ListedFreeze:
        row = describe_freeze(freeze, run_name, rules.get(freeze.id)).model_dump()
        if viewer.bank_id is not None and freeze.case_id not in roles:
            # Our account, but a case of others. It must look like no case.
            row["case_id"] = case_name = None
        minutes_left = None
        clock = clocks[freeze.run_id]
        if clock and freeze.expires_at and freeze.status not in ("LAPSED", "RELEASED"):
            minutes_left = max(0, int((freeze.expires_at - clock.now()).total_seconds() // 60))
        return ListedFreeze(
            **row,
            city_case_id=case_name,
            whose=_whose(viewer, freeze, roles),
            minutes_left=minutes_left,
        )

    mask = Mask(viewer.bank_id)
    return [mask.clean(describe(*row)) for row in rows]


async def _our_roles(
    db: Database, viewer: Viewer, case_ids: list[uuid.UUID | None]
) -> dict[uuid.UUID, set[str]]:
    roles = defaultdict(set)
    rows = await db.execute(
        select(CaseBank.case_id, CaseBank.role).where(
            CaseBank.bank_id == viewer.bank_id, CaseBank.case_id.in_(case_ids)
        )
    )
    for case_id, role in rows:
        roles[case_id].add(role)
    return roles


def _whose(viewer: Viewer, freeze: Freeze, roles: dict[uuid.UUID, set[str]]) -> WhoseMoney | None:
    if viewer.bank_id is None:
        return None
    if freeze.bank_id == viewer.bank_id:
        return "OUR_ACCOUNT"
    return "OUR_CUSTOMERS_MONEY" if "VICTIM" in roles[freeze.case_id] else "SAME_CASE"
