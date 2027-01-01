"""An officer marks a decision as wrong and says why. Later, similar cases use it."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select

from app.db.models import Case, CaseStep, Correction
from app.errors import ApiError, not_found
from app.portal.access import Database
from app.portal.case_list import may_see
from app.portal.notices import Officer
from app.records.masking import Mask

router = APIRouter()

Answer = Literal["FREEZE", "NO_FREEZE", "RELEASE", "REFUSE_RELEASE"]
OPPOSITE = {
    "FREEZE": "NO_FREEZE",
    "NO_FREEZE": "FREEZE",
    "RELEASE": "REFUSE_RELEASE",
    "REFUSE_RELEASE": "RELEASE",
}
Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]+$"),
]


class CorrectionForm(BaseModel):
    right_answer: Answer
    reason: Reason


class CorrectionRow(BaseModel):
    """Only the officer's own bank and the admin get this."""

    id: uuid.UUID
    bank_id: str
    officer: str
    right_answer: Answer
    reason: str
    created_at: datetime


def describe_correction(correction: Correction, officer: str) -> CorrectionRow:
    return CorrectionRow(
        id=correction.id,
        bank_id=correction.bank_id,
        officer=officer,
        right_answer=correction.right_answer,
        reason=correction.reason,
        created_at=correction.created_at,
    )


@router.post("/steps/{step_id}/corrections", status_code=201)
async def correct_decision(
    step_id: int, form: CorrectionForm, officer: Officer, db: Database
) -> CorrectionRow:
    # With the lock, two officers can't both correct the same decision.
    step = await db.scalar(
        select(CaseStep)
        .join(Case, Case.id == CaseStep.case_id)
        .where(CaseStep.id == step_id, CaseStep.kind == "DECISION", may_see(officer))
        .with_for_update(of=CaseStep)
    )
    if step is None or not step.features:
        raise not_found()
    if OPPOSITE.get(step.features.get("decision")) != form.right_answer:
        raise ApiError(422, "INVALID", "This must be the opposite of what the AI decided.")
    if await _has_correction(db, step_id, officer.bank_id):
        raise ApiError(409, "ALREADY_CORRECTED", "Your bank has already corrected this decision.")
    correction = Correction(
        step_id=step_id,
        bank_id=officer.bank_id,
        created_by=officer.user.id,
        right_answer=form.right_answer,
        reason=form.reason,
        features=step.features,
    )
    db.add(correction)
    await db.commit()
    await db.refresh(correction)
    return Mask(officer.bank_id).clean(describe_correction(correction, officer.user.name))


@router.delete("/corrections/{correction_id}", status_code=204)
async def remove_correction(correction_id: uuid.UUID, officer: Officer, db: Database) -> None:
    """Later decisions don't use it any more. Where it was used already stays on record."""
    correction = await db.scalar(
        select(Correction)
        .where(
            Correction.id == correction_id,
            Correction.bank_id == officer.bank_id,
            Correction.removed_at.is_(None),
        )
        .with_for_update()
    )
    if correction is None:
        raise not_found()
    correction.removed_at = func.now()
    await db.commit()


async def _has_correction(db: Database, step_id: int, bank_id: str) -> bool:
    found = await db.scalar(
        select(Correction.id).where(
            Correction.step_id == step_id,
            Correction.bank_id == bank_id,
            Correction.removed_at.is_(None),
        )
    )
    return found is not None
