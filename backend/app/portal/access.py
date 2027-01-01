"""Who is asking, and may they see anything?

Checked again on every request, so a suspension works at once.
"""

import hashlib
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Bank, Session, User
from app.db.session import get_session
from app.errors import ApiError

COOKIE = "session"

Access = Literal["OPEN", "WAITING_FOR_APPROVAL", "REJECTED", "BANK_SUSPENDED"]

_CLOSED_BECAUSE: dict[Access, str] = {
    "WAITING_FOR_APPROVAL": "Your account or your bank is waiting for approval.",
    "REJECTED": "Your account was not approved.",
    "BANK_SUSPENDED": "The portal is closed for your bank.",
}

Database = Annotated[AsyncSession, Depends(get_session)]


@dataclass(frozen=True)
class Viewer:
    """The signed-in person. An admin has no bank."""

    user: User
    bank: Bank | None

    @property
    def bank_id(self) -> str | None:
        return self.user.bank_id

    @property
    def access(self) -> Access:
        if self.user.status == "REJECTED":
            return "REJECTED"
        if self.user.status != "APPROVED":
            return "WAITING_FOR_APPROVAL"
        if self.bank is None or self.bank.portal_status == "APPROVED":
            return "OPEN"
        if self.bank.portal_status == "SUSPENDED":
            return "BANK_SUSPENDED"
        return "WAITING_FOR_APPROVAL"


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def signed_in(request: Request, db: Database) -> Viewer:
    """Anyone with a session, also without approval. Only for the routes under /auth."""
    found = await db.execute(
        select(User, Bank)
        .join(Session, Session.user_id == User.id)
        .outerjoin(Bank, Bank.id == User.bank_id)
        .where(
            Session.token_hash == hash_token(request.cookies.get(COOKIE, "")),
            Session.expires_at > func.now(),
        )
    )
    row = found.one_or_none()
    if row is None:
        raise ApiError(401, "NOT_SIGNED_IN", "Please sign in.")
    return Viewer(user=row.User, bank=row.Bank)


async def with_access(viewer: Annotated[Viewer, Depends(signed_in)]) -> Viewer:
    """An admin, or an approved officer of an approved bank."""
    if viewer.access != "OPEN":
        raise ApiError(403, viewer.access, _CLOSED_BECAUSE[viewer.access])
    return viewer


async def admin_only(viewer: Annotated[Viewer, Depends(with_access)]) -> Viewer:
    if viewer.user.role != "ADMIN":
        raise ApiError(403, "NOT_ALLOWED", "Only an admin can do this.")
    return viewer


async def same_site_only(request: Request) -> None:
    """Another website must not act with the cookie of a signed-in person."""
    if request.method == "GET":
        return
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        raise ApiError(403, "NOT_ALLOWED", "This request came from another website.")


SignedIn = Annotated[Viewer, Depends(signed_in)]
WithAccess = Annotated[Viewer, Depends(with_access)]
