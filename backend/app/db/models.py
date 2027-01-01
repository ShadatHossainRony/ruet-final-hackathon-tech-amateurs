"""The tables as Python classes.

The migrations create the tables and hold all checks and indexes.
docs/DATABASE_SCHEMA.md explains the meaning of each column.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Numeric, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {
        str: Text,
        datetime: DateTime(timezone=True),
        Decimal: Numeric(12, 6),
        list[str]: ARRAY(Text),
        dict[str, Any]: JSONB,
    }


def new_id() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def counted_id() -> Mapped[int]:
    return mapped_column(BigInteger, Identity(always=True), primary_key=True)


def now() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


# Portal


class Bank(Base):
    __tablename__ = "banks"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    account_prefix: Mapped[str]
    portal_status: Mapped[str] = mapped_column(default="NONE")
    portal_status_at: Mapped[datetime | None]


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = new_id()
    email: Mapped[str]
    name: Mapped[str]
    password_hash: Mapped[str]
    role: Mapped[str]
    bank_id: Mapped[str | None] = mapped_column(ForeignKey("banks.id"))
    status: Mapped[str] = mapped_column(default="PENDING")
    created_at: Mapped[datetime] = now()


class Session(Base):
    __tablename__ = "sessions"

    token_hash: Mapped[bytes] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = now()
    expires_at: Mapped[datetime]


class Notice(Base):
    __tablename__ = "notices"

    id: Mapped[uuid.UUID] = new_id()
    bank_id: Mapped[str] = mapped_column(ForeignKey("banks.id"))
    title: Mapped[str]
    body: Mapped[str]
    replaces: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("notices.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = now()
    removed_at: Mapped[datetime | None]


# Runs and events


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[uuid.UUID] = new_id()
    source_id: Mapped[str]
    city_run_id: Mapped[str]
    incarnation: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(default="JOINING")
    starts_at: Mapped[datetime | None]
    ends_at: Mapped[datetime | None]
    seconds_per_minute: Mapped[int | None]
    created_at: Mapped[datetime] = now()


class RunBank(Base):
    __tablename__ = "run_banks"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
    )
    bank_id: Mapped[str] = mapped_column(ForeignKey("banks.id"), primary_key=True)
    token: Mapped[str | None]
    connected_at: Mapped[datetime | None]


class InboxEvent(Base):
    __tablename__ = "inbox_events"

    id: Mapped[int] = counted_id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    n: Mapped[int]
    kind: Mapped[str]
    city_at: Mapped[datetime]
    payload: Mapped[dict[str, Any]]
    payload_hash: Mapped[bytes]
    status: Mapped[str] = mapped_column(default="NEW")
    attempts: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None]
    last_error: Mapped[str | None]
    received_at: Mapped[datetime] = now()
    processed_at: Mapped[datetime | None]


class Heartbeat(Base):
    __tablename__ = "heartbeats"

    name: Mapped[str] = mapped_column(primary_key=True)
    beat_at: Mapped[datetime]


# Bank documents


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = new_id()
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    document_id: Mapped[str]
    issuer: Mapped[str]
    title: Mapped[str]
    issued: Mapped[date]
    effective: Mapped[date]
    replaces: Mapped[str | None]
    body: Mapped[str]
    pdf: Mapped[bytes | None]
    extraction_method: Mapped[str]
    content_hash: Mapped[bytes]
    created_at: Mapped[datetime] = now()


class FreezeRules(Base):
    __tablename__ = "freeze_rules"

    documents_hash: Mapped[bytes] = mapped_column(primary_key=True)
    bank_id: Mapped[str] = mapped_column(ForeignKey("banks.id"))
    document_ids: Mapped[list[str]]
    rules: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = now()


class DocumentWithdrawal(Base):
    __tablename__ = "document_withdrawals"

    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[str] = mapped_column(primary_key=True)
    replaced_by: Mapped[str | None]
    withdrawn_at: Mapped[datetime]


# Cases


class Case(Base):
    __tablename__ = "cases"

    id: Mapped[uuid.UUID] = new_id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    city_case_id: Mapped[str | None]
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(default="OPEN")
    outcome: Mapped[str | None]
    summary: Mapped[str | None]
    confidence: Mapped[str | None]
    stolen_amount: Mapped[int | None] = mapped_column(BigInteger)
    message_to_caller: Mapped[str | None]
    report_to_bank: Mapped[str | None]
    opened_at: Mapped[datetime]
    closed_at: Mapped[datetime | None]


class CaseBank(Base):
    __tablename__ = "case_banks"

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True
    )
    bank_id: Mapped[str] = mapped_column(ForeignKey("banks.id"), primary_key=True)
    role: Mapped[str] = mapped_column(primary_key=True)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = new_id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    message_id: Mapped[str]
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cases.id"))
    bank_id: Mapped[str] = mapped_column(ForeignKey("banks.id"))
    customer_id: Mapped[str]
    customer_name: Mapped[str]
    customer_accounts: Mapped[list[str]]
    body: Mapped[str]
    transfer_ref: Mapped[str | None]
    city_at: Mapped[datetime]
    intent: Mapped[str | None]
    language: Mapped[str | None]
    reply: Mapped[str | None]
    reply_sources: Mapped[list[str]] = mapped_column(default=list)
    replied_at: Mapped[datetime | None]


class Evidence(Base):
    __tablename__ = "evidence"

    id: Mapped[uuid.UUID] = new_id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    evidence_id: Mapped[str]
    kind: Mapped[str]
    bank_id: Mapped[str | None] = mapped_column(ForeignKey("banks.id"))
    info: Mapped[str | None]
    body: Mapped[str | None]
    city_at: Mapped[datetime]


class File(Base):
    __tablename__ = "files"

    id: Mapped[uuid.UUID] = new_id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    file_id: Mapped[str]
    name: Mapped[str]
    message_id: Mapped[str | None]
    pdf: Mapped[bytes | None]
    body: Mapped[str | None]
    extraction_method: Mapped[str | None]


class Action(Base):
    __tablename__ = "actions"

    id: Mapped[uuid.UUID] = new_id()
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    city_action_id: Mapped[str | None]
    type: Mapped[str]
    bank_id: Mapped[str | None] = mapped_column(ForeignKey("banks.id"))
    idempotency_key: Mapped[str]
    request: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(default="PLANNED")
    ready_at: Mapped[datetime | None]
    result: Mapped[dict[str, Any] | None]
    reason: Mapped[str | None]
    attempts: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = now()
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Freeze(Base):
    __tablename__ = "freezes"

    id: Mapped[uuid.UUID] = new_id()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    freeze_id: Mapped[str]
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cases.id"))
    account_id: Mapped[str]
    bank_id: Mapped[str] = mapped_column(ForeignKey("banks.id"))
    amount: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str]
    status: Mapped[str]
    basis: Mapped[str | None]
    expires_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


# Records for officers


class CaseStep(Base):
    __tablename__ = "case_steps"

    id: Mapped[int] = counted_id()
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(default="DONE")
    title: Mapped[str]
    reason: Mapped[str | None]
    uncertainty: Mapped[str | None]
    bank_id: Mapped[str | None] = mapped_column(ForeignKey("banks.id"))
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    features: Mapped[dict[str, Any] | None]
    document_ids: Mapped[list[str]] = mapped_column(default=list)
    evidence_ids: Mapped[list[str]] = mapped_column(default=list)
    action_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("actions.id"))
    city_at: Mapped[datetime]
    created_at: Mapped[datetime] = now()
    finished_at: Mapped[datetime | None]


class CaseTransfer(Base):
    __tablename__ = "case_transfers"

    case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True
    )
    ref: Mapped[str] = mapped_column(primary_key=True)
    from_account: Mapped[str]
    from_bank: Mapped[str]
    to_account: Mapped[str]
    to_bank: Mapped[str]
    amount: Mapped[int] = mapped_column(BigInteger)
    stolen: Mapped[int] = mapped_column(BigInteger)
    city_at: Mapped[datetime]


class CaseLink(Base):
    __tablename__ = "case_links"

    case_a: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True
    )
    case_b: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[str] = mapped_column(primary_key=True)
    reason: Mapped[str]
    created_at: Mapped[datetime] = now()


class LLMCall(Base):
    __tablename__ = "llm_calls"

    id: Mapped[int] = counted_id()
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    case_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE")
    )
    purpose: Mapped[str]
    model: Mapped[str]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cost_usd: Mapped[Decimal] = mapped_column(default=Decimal(0))
    latency_ms: Mapped[int]
    status: Mapped[str]
    created_at: Mapped[datetime] = now()


class Correction(Base):
    __tablename__ = "corrections"

    id: Mapped[uuid.UUID] = new_id()
    step_id: Mapped[int] = mapped_column(ForeignKey("case_steps.id"))
    bank_id: Mapped[str] = mapped_column(ForeignKey("banks.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    right_answer: Mapped[str]
    reason: Mapped[str]
    features: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = now()
    removed_at: Mapped[datetime | None]


class CorrectionUse(Base):
    __tablename__ = "correction_uses"

    correction_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("corrections.id"), primary_key=True)
    step_id: Mapped[int] = mapped_column(
        ForeignKey("case_steps.id", ondelete="CASCADE"), primary_key=True
    )
    effect: Mapped[str]
