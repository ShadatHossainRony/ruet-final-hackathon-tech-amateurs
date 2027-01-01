"""The city's answers, as far as we use them. Amounts are whole Taka."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Month(BaseModel):
    month: str
    money_in: int = Field(alias="in")
    money_out: int = Field(alias="out")
    count: int


class Freeze(BaseModel):
    freeze_id: str
    account_id: str
    amount: int
    kind: Literal["TEMPORARY", "PERMANENT"]
    basis: str | None
    status: Literal["STARTING", "ACTIVE", "UNDER_REVIEW", "LAPSED", "RELEASED"]


class Transfer(BaseModel):
    ref: str
    at: datetime
    amount: int
    memo: str
    from_account: str
    from_bank: str
    to_account: str
    to_bank: str


class AccountTransfer(BaseModel):
    """Seen from one account. `other` and `memo` are missing at a bank that isn't connected."""

    ref: str
    at: datetime
    dir: Literal["IN", "OUT"]
    amount: int
    other_bank: str
    other: str | None = None
    memo: str | None = None
    dealt_before: bool | None = None


class Account(BaseModel):
    """With view LIMITED, everything that is None here is unknown to us."""

    account_id: str
    bank: str
    view: Literal["FULL", "LIMITED"]
    type: str
    opened: date
    monthly: list[Month]
    customer_id: str | None = None
    owner: str | None = None
    phone: str | None = None
    sim_changed: str | None = None
    balance: int | None = None
    freezes: list[Freeze] = []
    own_freezes: list[Freeze] = []


class CityFile(BaseModel):
    """Always a PDF."""

    id: str
    name: str
    url: str


class BankDocument(BaseModel):
    """Either a text in `body`, or a PDF in `attachment`."""

    id: str
    issuer: str
    title: str
    issued: date
    effective: date
    replaces: str | None
    body: str | None
    attachment: CityFile | None


class Started(BaseModel):
    action_id: str
    ready_at: datetime


class Action(BaseModel):
    action_id: str
    case_id: str
    type: str
    ready_at: datetime
    result: dict[str, Any] | None


class CityCase(BaseModel):
    case_id: str
    opened_at: datetime
    closed_at: datetime | None
    outcome: str | None
    message_ids: list[str]
    action_ids: list[str]
    freeze_ids: list[str]


class CityRun(BaseModel):
    model_config = ConfigDict(extra="ignore")

    run_id: str
    status: Literal["JOINING", "RUNNING", "ENDED"]
    at: datetime
    ends_at: datetime
    messages: list[str]
    cases: list[CityCase]
