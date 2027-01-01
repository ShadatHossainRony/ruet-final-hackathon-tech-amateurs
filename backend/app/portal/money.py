"""Where the money of a case went, as points and arrows for a drawing."""

import uuid
from collections import Counter
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from app.db.models import Case, CaseTransfer, Freeze
from app.errors import not_found
from app.portal.access import Database, WithAccess
from app.portal.case_list import HOLDS_MONEY, masks_for, may_see

router = APIRouter()


class Place(BaseModel):
    """The id is only a number in this drawing. Two masked accounts can look the same."""

    id: int
    kind: Literal["ACCOUNT", "CASH", "UNKNOWN"]
    bank: str | None
    account: str | None
    is_start: bool
    frozen: int


class Move(BaseModel):
    ref: str
    from_place: int
    to_place: int
    amount: int
    stolen: int
    city_at: datetime


class MoneyMap(BaseModel):
    places: list[Place]
    moves: list[Move]
    stolen: int | None
    frozen: int
    cashed_out: int


@router.get("/cases/{case_id}/money")
async def get_money_map(case_id: uuid.UUID, viewer: WithAccess, db: Database) -> MoneyMap:
    case = await db.scalar(select(Case).where(Case.id == case_id, may_see(viewer)))
    if case is None:
        raise not_found()
    transfers = (
        await db.scalars(
            select(CaseTransfer)
            .where(CaseTransfer.case_id == case_id)
            .order_by(CaseTransfer.city_at, CaseTransfer.ref)
        )
    ).all()
    frozen = Counter(
        dict(
            (
                await db.execute(
                    select(Freeze.account_id, func.sum(Freeze.amount))
                    .where(Freeze.case_id == case_id, Freeze.status.in_(HOLDS_MONEY))
                    .group_by(Freeze.account_id)
                )
            ).all()
        )
    )

    banks: dict[str, str] = {}
    for transfer in transfers:
        banks.setdefault(transfer.from_account, transfer.from_bank)
        banks.setdefault(transfer.to_account, transfer.to_bank)
    number = {account: index for index, account in enumerate(banks)}
    receivers = {transfer.to_account for transfer in transfers}

    def place(account: str) -> Place:
        is_account = account not in ("CASH", "UNKNOWN")
        return Place(
            id=number[account],
            kind="ACCOUNT" if is_account else account,
            bank=banks[account] if is_account else None,
            account=account if is_account else None,
            is_start=account not in receivers,
            frozen=int(frozen[account]),
        )

    money_map = MoneyMap(
        places=[place(account) for account in banks],
        moves=[
            Move(
                ref=transfer.ref,
                from_place=number[transfer.from_account],
                to_place=number[transfer.to_account],
                amount=transfer.amount,
                stolen=transfer.stolen,
                city_at=transfer.city_at,
            )
            for transfer in transfers
        ],
        stolen=case.stolen_amount,
        frozen=int(frozen.total()),
        cashed_out=sum(t.stolen for t in transfers if t.to_account == "CASH"),
    )
    masks = await masks_for(db, viewer, [case_id])
    return masks[case_id].clean(money_map)
