"""The record of a case, step by step. The engine writes it, officers read it."""

import logging
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CaseStep
from app.phones import shorten_phones

log = logging.getLogger(__name__)

StepKind = Literal[
    "MESSAGE", "LOOKUP", "QUESTION", "ANSWER", "DECISION", "ACTION",
    "RESULT", "RULE_CHANGE", "REPLY", "CLOSE", "ERROR",
]  # fmt: skip
StepStatus = Literal["WAITING", "DONE", "FAILED"]


async def add_step(
    session: AsyncSession,
    case_id: uuid.UUID,
    kind: StepKind,
    title: str,
    *,
    city_at: datetime,
    status: StepStatus = "DONE",
    reason: str | None = None,
    uncertainty: str | None = None,
    bank_id: str | None = None,
    detail: dict[str, Any] | None = None,
    features: dict[str, Any] | None = None,
    document_ids: Sequence[str] = (),
    evidence_ids: Sequence[str] = (),
    action_id: uuid.UUID | None = None,
) -> int:
    """Saves one step and returns its id. The caller commits.

    Every bank in the case reads title, reason and uncertainty. Names, phone numbers and
    quotes belong into detail, which only bank_id and the admin can read.
    """
    step = CaseStep(
        case_id=case_id,
        kind=kind,
        status=status,
        title=_shared(title),
        reason=_shared(reason),
        uncertainty=_shared(uncertainty),
        bank_id=bank_id,
        detail=detail or {},
        features=features,
        document_ids=list(document_ids),
        evidence_ids=list(evidence_ids),
        action_id=action_id,
        city_at=city_at,
        finished_at=None if status == "WAITING" else func.now(),
    )
    session.add(step)
    await session.flush()
    return step.id


async def finish_step(
    session: AsyncSession, step_id: int, status: Literal["DONE", "FAILED"] = "DONE"
) -> None:
    """Ends a step that was WAITING. The caller commits."""
    await session.execute(
        update(CaseStep).where(CaseStep.id == step_id).values(status=status, finished_at=func.now())
    )


def _shared(text: str | None) -> str | None:
    if text is None:
        return None
    # A case in the middle of a run must not fail because of this, so we repair the text.
    shortened = shorten_phones(text)
    if shortened != text:
        log.warning("A step had a phone number in shared text. It was shortened")
    return shortened
