"""What a caller tells us later: answers to our questions, with their files."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CaseStep, Evidence, File, Message
from app.db.session import new_session
from app.engine.context import RunContext
from app.engine.understanding import Understanding, understand
from app.records.steps import add_step


async def save_answer(
    db: AsyncSession,
    run: RunContext,
    case_id: uuid.UUID,
    info: str,
    answer: dict[str, Any],
    at: datetime,
) -> None:
    """A statement of the caller, and every file with it. They count as evidence in this case."""
    message = await first_message(db, case_id)
    rows = [(answer["evidence_id"], "STATEMENT", answer["text"])]
    for attachment in answer["attachments"]:
        rows.append((attachment["id"], "FILE", None))
        await db.execute(
            insert(File)
            .values(
                run_id=run.run_id,
                file_id=attachment["id"],
                name=attachment["name"],
                message_id=message.message_id,
            )
            .on_conflict_do_nothing()
        )
    for evidence_id, kind, text in rows:
        await db.execute(
            insert(Evidence)
            .values(
                run_id=run.run_id,
                case_id=case_id,
                evidence_id=evidence_id,
                kind=kind,
                bank_id=message.bank_id,
                info=info,
                body=text,
                city_at=at,
            )
            .on_conflict_do_nothing()
        )


async def read_statements(run: RunContext, case_id: uuid.UUID) -> None:
    """Understands each statement once. Without the model, we try again later."""
    async with new_session() as db:
        message = await first_message(db, case_id)
        read = {
            evidence_id
            for ids in await db.scalars(
                select(CaseStep.evidence_ids).where(
                    CaseStep.case_id == case_id, CaseStep.kind == "ANSWER"
                )
            )
            for evidence_id in ids
        }
        statements = list(
            await db.scalars(
                select(Evidence)
                .where(Evidence.case_id == case_id, Evidence.kind == "STATEMENT")
                .order_by(Evidence.city_at, Evidence.evidence_id)
            )
        )
    for statement in statements:
        if statement.evidence_id in read:
            continue
        claims = None
        if statement.info == "HOW_IT_HAPPENED":
            claims = await understand(
                statement.body or "", run_id=run.run_id, case_id=case_id, message_id=message.id
            )
            if not claims.read_by_model:
                continue
        await _add_answer_step(statement, claims)


async def _add_answer_step(statement: Evidence, claims: Understanding | None) -> None:
    async with new_session.begin() as db:
        await add_step(
            db,
            statement.case_id,
            "ANSWER",
            f"The caller answered: {statement.info}",
            city_at=statement.city_at,
            uncertainty=claims.unsure_about if claims else None,
            bank_id=statement.bank_id,
            detail={
                "text": statement.body,
                "understood": claims.as_detail() if claims else None,
            },
            evidence_ids=[statement.evidence_id],
        )


async def first_message(db: AsyncSession, case_id: uuid.UUID) -> Message:
    return (
        await db.scalars(
            select(Message).where(Message.case_id == case_id).order_by(Message.city_at).limit(1)
        )
    ).one()
