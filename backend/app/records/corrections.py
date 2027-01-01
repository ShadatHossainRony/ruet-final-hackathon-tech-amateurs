"""What officers said about wrong decisions, and where it was used later.

A correction belongs to one bank. It guides similar cases, and never replaces a rule or evidence.
"""

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CaseStep, Correction, CorrectionUse

MUST_MATCH = ("case_kind",)
NOT_COMPARED = ("case_kind", "decision")
ENOUGH_IN_COMMON = 3
NOT_KNOWN = (None, "", "UNKNOWN", "UNCLEAR")


async def find_corrections(
    session: AsyncSession, bank_ids: list[str], features: dict, not_of: uuid.UUID | None = None
) -> list[Correction]:
    """Corrections of these banks for similar decisions, the newest first.

    `not_of` leaves out a case: what an officer says about it is for later ones.
    Read this again for every decision, because an officer can remove a correction at any time.
    """
    found = await session.scalars(
        select(Correction)
        .join(CaseStep, CaseStep.id == Correction.step_id)
        .where(
            Correction.bank_id.in_(bank_ids),
            Correction.removed_at.is_(None),
            CaseStep.case_id.is_distinct_from(not_of),
        )
        .order_by(Correction.created_at.desc(), Correction.id)
    )
    return [correction for correction in found if _are_similar(correction.features, features)]


async def save_correction_use(
    session: AsyncSession, correction_id: uuid.UUID, step_id: int, effect: str
) -> None:
    """Records what a correction changed in a decision. The caller commits.

    Every bank in the case reads the effect, so it contains no quote of the officer's reason.
    """
    await session.execute(
        insert(CorrectionUse)
        .values(correction_id=correction_id, step_id=step_id, effect=effect)
        .on_conflict_do_nothing()
    )


def _are_similar(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    def is_equal(name: str) -> bool:
        return one.get(name) not in NOT_KNOWN and one.get(name) == other.get(name)

    in_common = [name for name in one if name not in NOT_COMPARED and is_equal(name)]
    return all(map(is_equal, MUST_MATCH)) and len(in_common) >= ENOUGH_IN_COMMON
