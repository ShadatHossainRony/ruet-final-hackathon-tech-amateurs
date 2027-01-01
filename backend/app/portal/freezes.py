import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from app.db.models import Freeze, Run
from app.portal.access import Database, WithAccess
from app.records.masking import Mask

router = APIRouter()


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
    basis: str | None
    expires_at: datetime | None


def describe_freeze(freeze: Freeze, run_name: str) -> FreezeRow:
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
        basis=freeze.basis,
        expires_at=freeze.expires_at,
    )


@router.get("/freezes")
async def list_freezes(
    viewer: WithAccess,
    db: Database,
    run: uuid.UUID | None = None,
    status: Literal["STARTING", "ACTIVE", "UNDER_REVIEW", "LAPSED", "RELEASED"] | None = None,
) -> list[FreezeRow]:
    """Freezes on accounts of this bank. Those at other banks are shown in their case."""
    query = select(Freeze, Run.city_run_id).join(Run, Run.id == Freeze.run_id)
    if viewer.bank_id is not None:
        query = query.where(Freeze.bank_id == viewer.bank_id)
    if run:
        query = query.where(Freeze.run_id == run)
    if status:
        query = query.where(Freeze.status == status)
    rows = await db.execute(query.order_by(Freeze.updated_at.desc()).limit(200))
    mask = Mask(viewer.bank_id)
    return [mask.clean(describe_freeze(freeze, name)) for freeze, name in rows]
