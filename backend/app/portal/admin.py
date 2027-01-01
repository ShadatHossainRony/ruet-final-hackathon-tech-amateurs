"""The admin decides which banks and officers may use the portal.

This never touches the engine: the AI handles every case, whatever stands here.
"""

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.db.models import Bank, Case, CaseBank, Run, RunBank, User
from app.errors import not_found
from app.portal.access import Database

router = APIRouter(prefix="/admin")


class Officer(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    email: str
    status: str
    created_at: datetime


class BankStatus(BaseModel):
    id: str
    name: str
    portal_status: str
    portal_status_at: datetime | None
    officers: list[Officer]
    connection: Literal["CONNECTED", "JOINING", "NOT_IN_RUN"]  # in the newest run
    cases: int  # in the newest run, like the next one
    open_cases: int


@router.get("/banks")
async def list_banks(db: Database) -> list[BankStatus]:
    officers = defaultdict(list)
    for user in await db.scalars(
        select(User).where(User.role == "OFFICER").order_by(User.created_at)
    ):
        officers[user.bank_id].append(Officer.model_validate(user))
    return [
        await describe(db, bank, officers[bank.id])
        for bank in await db.scalars(select(Bank).order_by(Bank.name))
    ]


@router.post("/banks/{bank_id}/approve")
async def approve_bank(bank_id: str, db: Database) -> BankStatus:
    return await set_bank_status(db, bank_id, "APPROVED")


@router.post("/banks/{bank_id}/suspend")
async def suspend_bank(bank_id: str, db: Database) -> BankStatus:
    return await set_bank_status(db, bank_id, "SUSPENDED")


@router.post("/users/{user_id}/approve")
async def approve_officer(user_id: uuid.UUID, db: Database) -> Officer:
    return await set_officer_status(db, user_id, "APPROVED")


@router.post("/users/{user_id}/reject")
async def reject_officer(user_id: uuid.UUID, db: Database) -> Officer:
    return await set_officer_status(db, user_id, "REJECTED")


async def describe(db: Database, bank: Bank, officers: list[Officer]) -> BankStatus:
    newest_run = select(Run.id).order_by(Run.created_at.desc()).limit(1).scalar_subquery()
    joined = await db.scalar(
        select(RunBank).where(RunBank.run_id == newest_run, RunBank.bank_id == bank.id)
    )
    connection = "NOT_IN_RUN"
    if joined:
        connection = "CONNECTED" if joined.connected_at else "JOINING"
    case_id = CaseBank.case_id.distinct()
    counts = await db.execute(
        select(func.count(case_id), func.count(case_id).filter(Case.status != "CLOSED"))
        .join(Case, Case.id == CaseBank.case_id)
        .where(CaseBank.bank_id == bank.id, Case.run_id == newest_run)
    )
    cases, open_cases = counts.one()
    return BankStatus(
        id=bank.id,
        name=bank.name,
        portal_status=bank.portal_status,
        portal_status_at=bank.portal_status_at,
        officers=officers,
        connection=connection,
        cases=cases,
        open_cases=open_cases,
    )


async def set_bank_status(
    db: Database, bank_id: str, status: Literal["APPROVED", "SUSPENDED"]
) -> BankStatus:
    bank = await db.get(Bank, bank_id)
    if bank is None:
        raise not_found()
    bank.portal_status = status
    bank.portal_status_at = func.now()
    await db.commit()
    await db.refresh(bank)
    officers = await db.scalars(
        select(User).where(User.bank_id == bank.id).order_by(User.created_at)
    )
    return await describe(db, bank, [Officer.model_validate(user) for user in officers])


async def set_officer_status(
    db: Database, user_id: uuid.UUID, status: Literal["APPROVED", "REJECTED"]
) -> Officer:
    user = await db.get(User, user_id)
    if user is None or user.role != "OFFICER":
        raise not_found()
    user.status = status
    await db.commit()
    return Officer.model_validate(user)
