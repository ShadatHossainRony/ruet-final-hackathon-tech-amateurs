"""Which bank documents count, for one bank and at one moment of a run."""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.city.client import CityClient
from app.city.models import BankDocument
from app.db.models import Document, DocumentWithdrawal, Freeze, InboxEvent
from app.db.session import new_session
from app.documents.library import NOT_READ_YET, save_document, save_new_rule

CITY_OFFICE = "CITY"
CITY_TIME = timezone(timedelta(hours=6))


async def documents_in_force(
    db: AsyncSession, run_id: uuid.UUID | None, bank_id: str, at: datetime
) -> list[Document]:
    """What applies to accounts at this bank at this city time. The latest comes first.
    Without a run, only the library counts.

    Only the bank itself and the City Banking Office can make rules for it. A document
    from anybody else has no force, whatever it says about itself.

    A document that a bank sent during this run counts at once, because the old one is
    already withdrawn.
    """
    found = await db.scalars(
        select(Document)
        .options(defer(Document.pdf))
        .where(
            or_(Document.run_id.is_(None), Document.run_id == run_id),
            Document.issuer.in_((bank_id, CITY_OFFICE)),
            or_(
                Document.run_id.is_not(None),
                Document.effective <= at.astimezone(CITY_TIME).date(),
            ),
        )
        .order_by(Document.effective.desc(), Document.issued.desc(), Document.document_id)
    )
    documents = list(found)
    withdrawn = set(
        await db.scalars(
            select(DocumentWithdrawal.document_id).where(DocumentWithdrawal.run_id == run_id)
        )
    )
    replaced = {(document.issuer, document.replaces) for document in documents}
    changed_tonight = {document.document_id for document in documents if document.run_id}
    return [
        document
        for document in documents
        if document.document_id not in withdrawn
        and (document.issuer, document.document_id) not in replaced
        and (document.run_id or document.document_id not in changed_tonight)
    ]


async def save_rule_change(db: AsyncSession, event: InboxEvent) -> None:
    """The new document, the old one's end, and the freezes that need a new confirmation."""
    payload, run_id = event.payload, event.run_id
    document = BankDocument.model_validate(payload["document"])
    await save_new_rule(db, document, run_id)
    await db.execute(
        insert(DocumentWithdrawal)
        .values(
            run_id=run_id,
            document_id=payload["withdrawn"],
            replaced_by=document.id,
            withdrawn_at=event.city_at,
        )
        .on_conflict_do_nothing()
    )
    await db.execute(
        update(Freeze)
        .where(
            Freeze.run_id == run_id,
            Freeze.freeze_id.in_(payload["freezes_under_review"]),
            Freeze.status.in_(("STARTING", "ACTIVE")),
        )
        .values(status="UNDER_REVIEW")
    )


async def runs_with_unread_rules(db: AsyncSession, run_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    found = await db.scalars(
        select(Document.run_id).where(
            Document.run_id.in_(run_ids), Document.content_hash == NOT_READ_YET
        )
    )
    return set(found)


async def read_new_rules(run_id: uuid.UUID, city: CityClient) -> None:
    """Downloads and reads the PDFs that a rule change brought. The event says where they are."""
    async with new_session() as db:
        unread = set(
            await db.scalars(
                select(Document.document_id).where(
                    Document.run_id == run_id, Document.content_hash == NOT_READ_YET
                )
            )
        )
        events = await db.scalars(
            select(InboxEvent.payload).where(
                InboxEvent.run_id == run_id, InboxEvent.kind == "RULE_CHANGE"
            )
        )
        documents = [BankDocument.model_validate(payload["document"]) for payload in events]
    for document in documents:
        if document.id in unread:
            await save_document(city, document, run_id)
