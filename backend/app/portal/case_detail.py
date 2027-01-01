"""One case, with everything that this viewer may see."""

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from app.db.models import Action, Case, CaseLink, CaseStep, Evidence, File, Freeze, Message
from app.errors import not_found
from app.portal.access import Database, Viewer, WithAccess
from app.portal.case_list import CaseSummary, find_cases, masks_for, may_see
from app.portal.documents import DocumentName, names_of_documents
from app.portal.freezes import FreezeRow, describe_freeze

router = APIRouter()


class FileName(BaseModel):
    id: uuid.UUID
    file_id: str
    name: str


class CaseMessage(BaseModel):
    """For other banks, only the fact that a customer wrote."""

    id: uuid.UUID
    message_id: str
    bank_id: str
    city_at: datetime
    hidden: bool
    customer_name: str | None = None
    text: str | None = None
    transfer_ref: str | None = None
    files: list[FileName] = []


class StepAction(BaseModel):
    type: str
    status: str
    ready_at: datetime | None
    reason: str | None


class Step(BaseModel):
    id: int
    kind: str
    status: str
    title: str
    reason: str | None
    uncertainty: str | None
    bank_id: str | None
    detail: dict[str, Any] | None
    documents: list[DocumentName]
    evidence_ids: list[str]
    action: StepAction | None
    city_at: datetime
    finished_at: datetime | None


class EvidenceItem(BaseModel):
    evidence_id: str
    kind: str
    bank_id: str | None
    info: str | None
    hidden: bool
    text: str | None
    city_at: datetime


class LinkedCase(BaseModel):
    case_id: uuid.UUID
    city_case_id: str | None
    account_id: str
    reason: str


class CaseDetail(CaseSummary):
    message_to_caller: str | None
    report_to_bank: str | None
    messages: list[CaseMessage]
    steps: list[Step]
    evidence: list[EvidenceItem]
    freezes: list[FreezeRow]
    links: list[LinkedCase]
    links_at_other_banks: int


@router.get("/cases/{case_id}")
async def get_case(case_id: uuid.UUID, viewer: WithAccess, db: Database) -> CaseDetail:
    summaries = await find_cases(db, viewer, [Case.id == case_id])
    if not summaries:
        raise not_found()
    summary = summaries[0]
    case = await db.get_one(Case, case_id)
    links, links_elsewhere = await _links(db, viewer, case_id)
    freezes = await db.scalars(
        select(Freeze).where(Freeze.case_id == case_id).order_by(Freeze.freeze_id)
    )
    # These two texts are written for the caller and the caller's bank.
    for_callers_bank = viewer.bank_id is None or "VICTIM" in summary.our_role
    detail = CaseDetail(
        **summary.model_dump(),
        message_to_caller=case.message_to_caller if for_callers_bank else None,
        report_to_bank=case.report_to_bank if for_callers_bank else None,
        messages=await _messages(db, viewer, case),
        steps=await _steps(db, viewer, case),
        evidence=await _evidence(db, viewer, case_id),
        freezes=[describe_freeze(freeze, summary.run) for freeze in freezes],
        links=links,
        links_at_other_banks=links_elsewhere,
    )
    masks = await masks_for(db, viewer, [case_id])
    return masks[case_id].clean(detail)


def _owns(viewer: Viewer, bank_id: str | None) -> bool:
    return viewer.bank_id is None or viewer.bank_id == bank_id


async def _messages(db: Database, viewer: Viewer, case: Case) -> list[CaseMessage]:
    messages = (
        await db.scalars(
            select(Message).where(Message.case_id == case.id).order_by(Message.city_at)
        )
    ).all()
    files = defaultdict(list)
    for file_id, name, id_, message_id in await db.execute(
        select(File.file_id, File.name, File.id, File.message_id)
        .where(File.run_id == case.run_id, File.message_id.in_([m.message_id for m in messages]))
        .order_by(File.file_id)
    ):
        files[message_id].append(FileName(id=id_, file_id=file_id, name=name))

    def describe(message: Message) -> CaseMessage:
        basics = {
            "id": message.id,
            "message_id": message.message_id,
            "bank_id": message.bank_id,
            "city_at": message.city_at,
        }
        if not _owns(viewer, message.bank_id):
            return CaseMessage(**basics, hidden=True)
        return CaseMessage(
            **basics,
            hidden=False,
            customer_name=message.customer_name,
            text=message.body,
            transfer_ref=message.transfer_ref,
            files=files[message.message_id],
        )

    return [describe(message) for message in messages]


async def _steps(db: Database, viewer: Viewer, case: Case) -> list[Step]:
    rows = (
        await db.execute(
            select(CaseStep, Action)
            .outerjoin(Action, Action.id == CaseStep.action_id)
            .where(CaseStep.case_id == case.id)
            .order_by(CaseStep.id)
        )
    ).all()
    documents = await names_of_documents(
        db, case.run_id, {id_ for step, _ in rows for id_ in step.document_ids}
    )
    return [
        Step(
            id=step.id,
            kind=step.kind,
            status=step.status,
            title=step.title,
            reason=step.reason,
            uncertainty=step.uncertainty,
            bank_id=step.bank_id,
            detail=step.detail if _owns(viewer, step.bank_id) and step.detail else None,
            documents=[documents[id_] for id_ in step.document_ids],
            evidence_ids=step.evidence_ids,
            action=StepAction(
                type=action.type,
                status=action.status,
                ready_at=action.ready_at,
                reason=action.reason,
            )
            if action
            else None,
            city_at=step.city_at,
            finished_at=step.finished_at,
        )
        for step, action in rows
    ]


async def _evidence(db: Database, viewer: Viewer, case_id: uuid.UUID) -> list[EvidenceItem]:
    rows = await db.scalars(
        select(Evidence).where(Evidence.case_id == case_id).order_by(Evidence.city_at)
    )
    return [
        EvidenceItem(
            evidence_id=item.evidence_id,
            kind=item.kind,
            bank_id=item.bank_id,
            info=item.info,
            hidden=not _owns(viewer, item.bank_id),
            text=item.body if _owns(viewer, item.bank_id) else None,
            city_at=item.city_at,
        )
        for item in rows
    ]


async def _links(db: Database, viewer: Viewer, case_id: uuid.UUID) -> tuple[list[LinkedCase], int]:
    """Cases with the same suspicious account. Of other banks' cases we tell only the number."""
    is_linked = or_(
        (CaseLink.case_a == case_id) & (CaseLink.case_b == Case.id),
        (CaseLink.case_b == case_id) & (CaseLink.case_a == Case.id),
    )
    all_linked = await db.scalar(
        select(func.count(Case.id.distinct())).select_from(CaseLink).join(Case, is_linked)
    )
    rows = await db.execute(
        select(CaseLink, Case).join(Case, is_linked).where(may_see(viewer)).order_by(Case.opened_at)
    )
    visible = [
        LinkedCase(
            case_id=other.id,
            city_case_id=other.city_case_id,
            account_id=link.account_id,
            reason=link.reason,
        )
        for link, other in rows
    ]
    return visible, (all_linked or 0) - len({link.case_id for link in visible})
