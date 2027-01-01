"""What officers have said about earlier decisions, used in a new and similar one."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CaseBank, Correction
from app.db.session import new_session
from app.engine.judgement import sign_of_correction
from app.records.corrections import find_corrections, save_correction_use


async def find_correction(case_id: uuid.UUID, alike: dict[str, Any]) -> Correction | None:
    """The newest one about a similar decision, from a bank in this case."""
    async with new_session() as db:
        banks = list(await db.scalars(select(CaseBank.bank_id).where(CaseBank.case_id == case_id)))
        return next(iter(await find_corrections(db, banks, alike)), None)


async def note_use(db: AsyncSession, correction: Correction, step_id: int, title: str) -> None:
    points = sign_of_correction(correction.bank_id, correction.right_answer).points
    effect = f"It changed the total by {points:+} points. We decided: {title}."
    await save_correction_use(db, correction.id, step_id, effect)
