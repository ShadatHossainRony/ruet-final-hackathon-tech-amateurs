"""The bank documents. Every bank may read all of them, and nobody can change them here."""

import uuid
from collections.abc import Collection
from datetime import date, datetime

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from app.db.models import Document, DocumentWithdrawal
from app.errors import not_found
from app.portal.access import Database

router = APIRouter()


class DocumentName(BaseModel):
    """Without an id we don't have the document, and the page shows no link."""

    document_id: str
    id: uuid.UUID | None
    title: str


class DocumentRow(BaseModel):
    id: uuid.UUID
    document_id: str
    issuer: str
    title: str
    issued: date
    effective: date
    replaces: str | None
    has_pdf: bool
    only_in_this_run: bool
    withdrawn_at: datetime | None


class DocumentText(DocumentRow):
    text: str


def pdf_response(pdf: bytes) -> Response:
    return Response(pdf, media_type="application/pdf", headers={"Cache-Control": "private"})


def _describe(document: Document, withdrawn_at: datetime | None) -> DocumentRow:
    return DocumentRow(
        id=document.id,
        document_id=document.document_id,
        issuer=document.issuer,
        title=document.title,
        issued=document.issued,
        effective=document.effective,
        replaces=document.replaces,
        has_pdf=document.extraction_method != "ORIGINAL",
        only_in_this_run=document.run_id is not None,
        withdrawn_at=withdrawn_at,
    )


@router.get("/documents")
async def list_documents(
    db: Database, run: uuid.UUID | None = None, issuer: str | None = None, q: str | None = None
) -> list[DocumentRow]:
    """The library. With a run, also the documents that came or went during that run."""
    withdrawn = DocumentWithdrawal
    query = select(Document, withdrawn.withdrawn_at).outerjoin(
        withdrawn, (withdrawn.document_id == Document.document_id) & (withdrawn.run_id == run)
    )
    query = query.where(or_(Document.run_id.is_(None), Document.run_id == run))
    if issuer:
        query = query.where(Document.issuer == issuer)
    if q:
        query = query.where(
            or_(
                Document.title.icontains(q, autoescape=True),
                Document.body.icontains(q, autoescape=True),
                func.lower(Document.document_id) == q.lower(),
            )
        )
    rows = await db.execute(query.order_by(Document.issuer, Document.effective.desc()).limit(500))
    return [_describe(document, withdrawn_at) for document, withdrawn_at in rows]


@router.get("/documents/{document_id}")
async def get_document(
    document_id: uuid.UUID, db: Database, run: uuid.UUID | None = None
) -> DocumentText:
    """With a run, it also says when the document was withdrawn in that run."""
    document = await db.get(Document, document_id)
    if document is None:
        raise not_found()
    withdrawn_at = await db.scalar(
        select(DocumentWithdrawal.withdrawn_at).where(
            DocumentWithdrawal.document_id == document.document_id, DocumentWithdrawal.run_id == run
        )
    )
    return DocumentText(**_describe(document, withdrawn_at).model_dump(), text=document.body)


@router.get("/documents/{document_id}/pdf")
async def get_document_pdf(document_id: uuid.UUID, db: Database):
    document = await db.get(Document, document_id)
    if document is None or document.pdf is None:
        raise not_found()
    return pdf_response(document.pdf)


async def names_of_documents(
    db: Database, run_id: uuid.UUID, document_ids: Collection[str]
) -> dict[str, DocumentName]:
    """Finds the titles for ids that a step or a reply has used."""
    names = {id_: DocumentName(document_id=id_, id=None, title=id_) for id_ in document_ids}
    rows = await db.execute(
        select(Document.document_id, Document.id, Document.title)
        .where(
            Document.document_id.in_(document_ids),
            or_(Document.run_id.is_(None), Document.run_id == run_id),
        )
        # The version of this run comes last and wins.
        .order_by(Document.run_id.is_not(None))
    )
    for document_id, id_, title in rows:
        names[document_id] = DocumentName(document_id=document_id, id=id_, title=title)
    return names
