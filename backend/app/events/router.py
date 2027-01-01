"""The event API. Byte City calls it and expects 200 within five seconds."""

import logging
import secrets
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.db.session import new_session
from app.errors import ApiError
from app.events.inbox import save_event

log = logging.getLogger(__name__)
router = APIRouter()


class Event(BaseModel):
    """What every event has. The rest is different for each kind."""

    model_config = ConfigDict(extra="allow")

    run_id: str = Field(max_length=50)
    n: int = Field(ge=0, le=999_999_999)
    kind: str = Field(max_length=50)
    at: datetime


class BankJoined(Event):
    kind: Literal["BANK_JOINED"]
    bank: Literal["BCB", "DOEL", "NEON", "OHB", "SKY"]
    token: str


@router.post("/events")
async def receive_event(request: Request) -> dict[str, str]:
    _check_key(request)
    event = _read(await request.body())
    if event["kind"] == "CONNECTION_CHECK":
        return {"status": "ok"}
    try:
        async with new_session.begin() as session:
            is_new = await save_event(session, event)
    except SQLAlchemyError as error:
        # Without a 200, the city sends the event again after five seconds.
        log.exception("Could not save event %s of %s", event["n"], event["run_id"])
        raise ApiError(503, "TRY_AGAIN", "The event could not be saved.") from error
    return {"status": "saved" if is_new else "known"}


@router.api_route("/events", methods=["GET", "HEAD"], include_in_schema=False)
async def describe() -> dict[str, str]:
    """For a person or a link checker that opens the address. It says nothing about our data."""
    return {"status": "ready", "message": "Byte City sends its events here with POST."}


def _check_key(request: Request) -> None:
    key = get_settings().city_key.get_secret_value()
    received = request.headers.get("authorization", "")
    if not key or not secrets.compare_digest(received.encode(), f"Bearer {key}".encode()):
        raise ApiError(401, "WRONG_KEY", "This request doesn't have the key of Byte City.")


def _read(body: bytes) -> dict:
    # PostgreSQL can't store the character zero, and no event needs it.
    body = body.replace(b"\\u0000", b"")
    try:
        event = Event.model_validate_json(body)
        if event.kind == "BANK_JOINED":
            event = BankJoined.model_validate_json(body)
    except ValidationError as error:
        # Only the fields: the values may contain a token or a customer's text.
        fields = [".".join(map(str, problem["loc"])) for problem in error.errors()]
        log.error("Refused an event. Wrong fields: %s", fields)
        raise ApiError(422, "INVALID", "This is not an event of Byte City.") from error
    return event.model_dump(mode="json")
