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
from app.documents.freeze_rules import count_prepared_banks

router = APIRouter()

WORKER_IS_LATE_AFTER = timedelta(seconds=20)
COUNT_RULES_EVERY = timedelta(seconds=30)  # it reads many texts, and anybody can ask for it
_last_count = (datetime.min.replace(tzinfo=UTC), "unknown")


class Health(BaseModel):
    database: Literal["ok", "down"]
    worker: Literal["ok", "late", "unknown"]
    rules: str  # 4/5: the freeze rules of four of five banks are ready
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
        return Health(database="down", worker="unknown", rules="unknown", commit=commit)
    rules = await _rules()
    if beat is None:
        return Health(database="ok", worker="unknown", rules=rules, commit=commit)
    late = datetime.now(UTC) - beat > WORKER_IS_LATE_AFTER
    return Health(database="ok", worker="late" if late else "ok", rules=rules, commit=commit)


async def _rules() -> str:
    global _last_count
    counted_at, text = _last_count
    if datetime.now(UTC) - counted_at > COUNT_RULES_EVERY:
        try:
            ready, banks = await count_prepared_banks()
        except SQLAlchemyError:
            return "unknown"
        text = f"{ready}/{banks}"
        _last_count = (datetime.now(UTC), text)
    return text
