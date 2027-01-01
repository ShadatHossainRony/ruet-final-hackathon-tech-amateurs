"""Officers write the notices of their bank. An old version stays in the database."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select

from app.db.models import Notice, User
from app.errors import ApiError, not_found
from app.portal.access import Database, Viewer, WithAccess
from app.records.notices import notices_in_use


async def officer_only(viewer: WithAccess) -> Viewer:
    if viewer.bank_id is None:
        raise ApiError(403, "NOT_ALLOWED", "Only an officer of the bank can do this.")
    return viewer


Officer = Annotated[Viewer, Depends(officer_only)]
router = APIRouter(prefix="/notices")


def _text(most: int) -> StringConstraints:
    return StringConstraints(
        strip_whitespace=True, min_length=1, max_length=most, pattern=r"^[^\x00]+$"
    )


class NoticeForm(BaseModel):
    title: Annotated[str, _text(200)]
    text: Annotated[str, _text(4000)]


class NoticeRow(BaseModel):
    id: uuid.UUID
    title: str
    text: str
    written_by: str
    created_at: datetime  # of this version
    replaced_another: bool  # so created_at is the time of the last change


def _describe(notice: Notice, writer: str) -> NoticeRow:
    return NoticeRow(
        id=notice.id,
        title=notice.title,
        text=notice.body,
        written_by=writer,
        created_at=notice.created_at,
        replaced_another=notice.replaces is not None,
    )


@router.get("")
async def list_notices(officer: Officer, db: Database) -> list[NoticeRow]:
    notices = await notices_in_use(db, officer.bank_id)
    writers = {notice.created_by for notice in notices}
    rows = await db.execute(select(User.id, User.name).where(User.id.in_(writers)))
    names = dict(rows.all())
    return [_describe(notice, names[notice.created_by]) for notice in notices]


@router.post("", status_code=201)
async def add_notice(form: NoticeForm, officer: Officer, db: Database) -> NoticeRow:
    return await _save(db, officer, form, replaces=None)


@router.put("/{notice_id}")
async def replace_notice(
    notice_id: uuid.UUID, form: NoticeForm, officer: Officer, db: Database
) -> NoticeRow:
    await _take_out_of_use(db, officer, notice_id)
    return await _save(db, officer, form, replaces=notice_id)


@router.delete("/{notice_id}", status_code=204)
async def remove_notice(notice_id: uuid.UUID, officer: Officer, db: Database) -> None:
    await _take_out_of_use(db, officer, notice_id)
    await db.commit()


async def _take_out_of_use(db: Database, officer: Viewer, notice_id: uuid.UUID) -> None:
    # With the lock, two officers can't both replace the same notice.
    notice = await db.scalar(
        select(Notice)
        .where(
            Notice.id == notice_id, Notice.bank_id == officer.bank_id, Notice.removed_at.is_(None)
        )
        .with_for_update()
    )
    if notice is None:
        raise not_found()
    notice.removed_at = func.now()


async def _save(
    db: Database, officer: Viewer, form: NoticeForm, replaces: uuid.UUID | None
) -> NoticeRow:
    notice = Notice(
        bank_id=officer.bank_id,
        title=form.title,
        body=form.text,
        replaces=replaces,
        created_by=officer.user.id,
    )
    db.add(notice)
    await db.commit()
    await db.refresh(notice)
    return _describe(notice, officer.user.name)
