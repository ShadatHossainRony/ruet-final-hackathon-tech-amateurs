"""Our copy of the bank documents. They are the same for every run, so we read them once."""

import asyncio
import hashlib
import logging
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.city.client import CityClient, CityLibrary, new_connection
from app.city.errors import CityError
from app.city.models import BankDocument
from app.db.models import Document
from app.db.session import new_session
from app.extraction.pdf import extract_pdf

log = logging.getLogger(__name__)

TRY_AGAIN_AFTER = 30
NOT_READ_YET = b""  # in place of the hash of a PDF that we only know about


async def keep_library(stop: asyncio.Event) -> None:
    """Loads the library when the worker starts, and tries again until it is complete."""
    async with new_connection() as connection:
        while not stop.is_set():
            try:
                return await load_library(connection)
            except CityError as error:
                log.warning(
                    "Could not load the library: the city answered %s (status %s). "
                    "Check CITY_URL and CITY_KEY. Trying again",
                    error.code,
                    error.status,
                )
            except Exception as error:  # the engine must go on without the library
                log.warning("Could not load the library: %s. Trying again", type(error).__name__)
            try:
                await asyncio.wait_for(stop.wait(), TRY_AGAIN_AFTER)
            except TimeoutError:
                pass


async def load_library(connection: httpx.AsyncClient) -> None:
    city = CityLibrary(connection)
    documents = await city.documents()
    changed = 0
    for document in documents:
        # One by one, so that a restart continues where we stopped.
        changed += await save_document(city, document)
    log.info("The library has %s documents, %s of them new or changed", len(documents), changed)


async def save_document(
    city: CityClient | CityLibrary, document: BankDocument, run_id: uuid.UUID | None = None
) -> bool:
    """With a run, the document counts only there. Returns False if we already had it.

    A scan takes up to 40 seconds, and no transaction is open meanwhile.
    """
    pdf = await city.download(document.attachment.url) if document.attachment else None
    content_hash = _hash(document, pdf)
    same_place = Document.run_id.is_(None) if run_id is None else Document.run_id == run_id
    async with new_session() as db:
        known_hash = await db.scalar(
            select(Document.content_hash).where(Document.document_id == document.id, same_place)
        )
    if known_hash == content_hash:
        return False

    body, method = document.body or "", "ORIGINAL"
    if pdf is not None:
        body, method = await _read(document.id, pdf)
    async with new_session.begin() as db:
        await _store(db, document, run_id, body, method, content_hash, pdf)
    return True


async def save_new_rule(db: AsyncSession, document: BankDocument, run_id: uuid.UUID) -> None:
    """Without reading a PDF. Until somebody has read it, we don't freeze under these rules."""
    if document.attachment:
        await _store(db, document, run_id, "", "TEXT_LAYER", NOT_READ_YET)
    else:
        body = document.body or ""
        await _store(db, document, run_id, body, "ORIGINAL", _hash(document, None))


def _hash(document: BankDocument, pdf: bytes | None) -> bytes:
    return hashlib.sha256(document.model_dump_json().encode() + (pdf or b"")).digest()


async def _store(
    db: AsyncSession,
    document: BankDocument,
    run_id: uuid.UUID | None,
    body: str,
    method: str,
    content_hash: bytes,
    pdf: bytes | None = None,
) -> None:
    content = {
        "issuer": document.issuer,
        "title": document.title,
        "issued": document.issued,
        "effective": document.effective,
        "replaces": document.replaces,
        "body": body,
        "pdf": pdf,
        "extraction_method": method,
        "content_hash": content_hash,
    }
    await db.execute(
        insert(Document)
        .values(run_id=run_id, document_id=document.id, **content)
        .on_conflict_do_update(
            index_elements=["document_id"] if run_id is None else ["run_id", "document_id"],
            index_where=Document.run_id.is_(None)
            if run_id is None
            else Document.run_id.is_not(None),
            set_=content,
        )
    )


async def _read(document_id: str, pdf: bytes) -> tuple[str, str]:
    """An unreadable document has no text, so that nobody takes a half-read rule for a rule."""
    read = await extract_pdf(pdf)
    if not read.readable:
        log.warning("The PDF of %s can't be read", document_id)
        return "", read.method
    return read.text, read.method
