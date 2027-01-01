"""The notices that a bank writes itself. They help to answer questions and never allow a freeze."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Notice


async def notices_in_use(session: AsyncSession, bank_id: str) -> list[Notice]:
    """Read this again for every answer, because an officer can change a notice at any time."""
    found = await session.scalars(
        select(Notice)
        .where(Notice.bank_id == bank_id, Notice.removed_at.is_(None))
        .order_by(Notice.created_at.desc())
    )
    return list(found)
