import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Request, Response
from pydantic import AfterValidator, BaseModel, StringConstraints
from pydantic_core import PydanticCustomError
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db.models import Bank, Session, User
from app.errors import ApiError
from app.portal.access import COOKIE, Access, Database, SignedIn, Viewer, hash_token
from app.portal.passwords import hash_password, password_is_right
from app.portal.rate_limit import RateLimit

router = APIRouter(prefix="/auth")

SESSION_LENGTH = timedelta(hours=12)

wrong_sign_ins = RateLimit(per_minute=20)
sign_ups = RateLimit(per_minute=20)

Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00]+$"),
]


def _looks_like_an_email(text: str) -> str:
    """We never send an email, so a made-up address is fine."""
    if not re.fullmatch(r"[^@\s\x00]+@[^@\s\x00]+\.[^@\s\x00.]+", text):
        raise PydanticCustomError("email", "Please enter an email address, like name@bank.com.")
    return text


Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=254),
    AfterValidator(_looks_like_an_email),
]


class SignUp(BaseModel):
    name: Name
    email: Email
    password: Annotated[str, StringConstraints(min_length=10, max_length=128)]
    bank_id: str


class SignIn(BaseModel):
    email: Annotated[str, StringConstraints(max_length=320, pattern=r"^[^\x00]+$")]
    password: Annotated[str, StringConstraints(max_length=128)]


class BankName(BaseModel):
    id: str
    name: str


class Me(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    role: str
    bank: BankName | None
    access: Access


def describe(viewer: Viewer) -> Me:
    bank = viewer.bank
    return Me(
        id=viewer.user.id,
        name=viewer.user.name,
        email=viewer.user.email,
        role=viewer.user.role,
        bank=BankName(id=bank.id, name=bank.name) if bank else None,
        access=viewer.access,
    )


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def start_session(db: Database, user: User, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    db.add(
        Session(
            token_hash=hash_token(token),
            user_id=user.id,
            expires_at=datetime.now(UTC) + SESSION_LENGTH,
        )
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(SESSION_LENGTH.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=get_settings().app_env == "production",
    )


@router.post("/signup", status_code=201)
async def sign_up(form: SignUp, request: Request, response: Response, db: Database) -> Me:
    """Creates an officer who waits for approval."""
    sign_ups.check(client_address(request))
    sign_ups.count(client_address(request))

    bank = await db.get(Bank, form.bank_id)
    if bank is None:
        raise ApiError(422, "INVALID", "There is no bank with this id.")
    user = User(
        id=uuid.uuid4(),
        name=form.name,
        email=form.email.lower(),
        password_hash=await hash_password(form.password),
        role="OFFICER",
        status="PENDING",
        bank_id=bank.id,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as error:
        raise ApiError(
            409, "EMAIL_TAKEN", "There is already an account with this email."
        ) from error

    await db.execute(
        update(Bank)
        .where(Bank.id == bank.id, Bank.portal_status == "NONE")
        .values(portal_status="PENDING", portal_status_at=func.now())
    )
    start_session(db, user, response)
    await db.commit()
    await db.refresh(bank)
    return describe(Viewer(user=user, bank=bank))


@router.post("/login")
async def sign_in(form: SignIn, request: Request, response: Response, db: Database) -> Me:
    email = form.email.strip().lower()
    # The address is part of the key, so nobody can lock out a stranger from elsewhere.
    attempt = f"{client_address(request)} {email}"
    wrong_sign_ins.check(attempt)

    user = await db.scalar(select(User).where(func.lower(User.email) == email))
    if not await password_is_right(form.password, user.password_hash if user else None):
        wrong_sign_ins.count(attempt)
        raise ApiError(401, "WRONG_LOGIN", "The email or the password is wrong.")

    await db.execute(delete(Session).where(Session.expires_at < func.now()))
    start_session(db, user, response)
    await db.commit()
    bank = await db.get(Bank, user.bank_id) if user.bank_id else None
    return describe(Viewer(user=user, bank=bank))


@router.post("/logout", status_code=204)
async def sign_out(request: Request, response: Response, db: Database) -> None:
    token = request.cookies.get(COOKIE, "")
    await db.execute(delete(Session).where(Session.token_hash == hash_token(token)))
    await db.commit()
    response.delete_cookie(COOKIE)


@router.get("/me")
async def me(viewer: SignedIn) -> Me:
    return describe(viewer)
