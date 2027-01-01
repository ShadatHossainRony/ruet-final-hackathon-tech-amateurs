"""Messages that were answered without a case, such as a question about opening hours."""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import String, cast, select

from app.db.models import File, Message, Notice, Run
from app.errors import not_found
from app.portal.access import Database, WithAccess
from app.portal.documents import names_of_documents, pdf_response
from app.records.masking import Mask

router = APIRouter()


class Source(BaseModel):
    kind: Literal["NOTICE", "DOCUMENT"]
    title: str


class AnsweredMessage(BaseModel):
    id: uuid.UUID
    message_id: str
    run: str
    bank_id: str
    customer_name: str
    text: str
    intent: str | None
    language: str | None
    reply: str | None
    sources: list[Source]
    city_at: datetime
    replied_at: datetime | None


@router.get("/messages")
async def list_messages_without_case(
    viewer: WithAccess, db: Database, run: uuid.UUID | None = None
) -> list[AnsweredMessage]:
    query = (
        select(Message, Run.city_run_id)
        .join(Run, Run.id == Message.run_id)
        .where(Message.case_id.is_(None))
    )
    if viewer.bank_id is not None:
        query = query.where(Message.bank_id == viewer.bank_id)
    if run:
        query = query.where(Message.run_id == run)
    rows = (await db.execute(query.order_by(Message.city_at.desc()).limit(200))).all()

    mask = Mask(viewer.bank_id)
    return [
        mask.clean(
            AnsweredMessage(
                id=message.id,
                message_id=message.message_id,
                run=run_name,
                bank_id=message.bank_id,
                customer_name=message.customer_name,
                text=message.body,
                intent=message.intent,
                language=message.language,
                reply=message.reply,
                sources=await _sources(db, message),
                city_at=message.city_at,
                replied_at=message.replied_at,
            )
        )
        for message, run_name in rows
    ]


async def _sources(db: Database, message: Message) -> list[Source]:
    if not message.reply_sources:
        return []
    notices = dict(
        (
            await db.execute(
                select(cast(Notice.id, String), Notice.title).where(
                    cast(Notice.id, String).in_(message.reply_sources)
                )
            )
        ).all()
    )
    document_ids = {id_ for id_ in message.reply_sources if id_ not in notices}
    documents = await names_of_documents(db, message.run_id, document_ids)
    return [
        Source(kind="NOTICE", title=notices[id_])
        if id_ in notices
        else Source(kind="DOCUMENT", title=documents[id_].title)
        for id_ in message.reply_sources
    ]


@router.get("/files/{file_id}/pdf")
async def get_callers_file(file_id: uuid.UUID, viewer: WithAccess, db: Database):
    """Only for the bank whose customer sent the file."""
    query = (
        select(File)
        .join(Message, (Message.run_id == File.run_id) & (Message.message_id == File.message_id))
        .where(File.id == file_id)
    )
    if viewer.bank_id is not None:
        query = query.where(Message.bank_id == viewer.bank_id)
    file = await db.scalar(query)
    if file is None or file.pdf is None:
        raise not_found()
    return pdf_response(file.pdf)
