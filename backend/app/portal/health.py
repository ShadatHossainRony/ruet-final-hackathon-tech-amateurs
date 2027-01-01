from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Heartbeat
from app.db.session import get_session

router = APIRouter()

WORKER_IS_LATE_AFTER = timedelta(seconds=20)


class Health(BaseModel):
    database: Literal["ok", "down"]
    worker: Literal["ok", "late", "unknown"]
    commit: str


@router.get("/health")
async def health(
    response: Response, session: Annotated[AsyncSession, Depends(get_session)]
) -> Health:
    commit = get_settings().git_commit
    try:
        beat = await session.scalar(select(Heartbeat.beat_at).where(Heartbeat.name == "worker"))
    except SQLAlchemyError:
        response.status_code = 503
        return Health(database="down", worker="unknown", commit=commit)
    if beat is None:
        return Health(database="ok", worker="unknown", commit=commit)
    late = datetime.now(UTC) - beat > WORKER_IS_LATE_AFTER
    return Health(database="ok", worker="late" if late else "ok", commit=commit)
