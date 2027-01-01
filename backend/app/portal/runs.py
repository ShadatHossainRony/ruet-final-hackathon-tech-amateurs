import uuid
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from app.db.models import Case, Run
from app.portal.access import Database, WithAccess
from app.portal.case_list import may_see

router = APIRouter()


class RunRow(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    starts_at: datetime | None
    ends_at: datetime | None
    created_at: datetime
    cases: int


@router.get("/runs")
async def list_runs(viewer: WithAccess, db: Database) -> list[RunRow]:
    cases = (
        select(func.count())
        .select_from(Case)
        .where(Case.run_id == Run.id, may_see(viewer))
        .scalar_subquery()
    )
    rows = await db.execute(select(Run, cases).order_by(Run.created_at.desc()).limit(100))
    return [
        RunRow(
            id=run.id,
            name=run.city_run_id,
            status=run.status,
            starts_at=run.starts_at,
            ends_at=run.ends_at,
            created_at=run.created_at,
            cases=count,
        )
        for run, count in rows
    ]
