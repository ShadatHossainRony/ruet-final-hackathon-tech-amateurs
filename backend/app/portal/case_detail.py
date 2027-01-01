"""One case, with everything that this viewer may see."""

import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from app.db.models import (
    Action,
    Case,
    CaseLink,
    CaseStep,
    CaseTransfer,
    Correction,
    CorrectionUse,
    Evidence,
    File,
    Freeze,
    Message,
    User,
)
from app.engine.words import taka
from app.errors import not_found
from app.portal.access import Database, Viewer, WithAccess
from app.portal.case_list import (
    CaseSummary,
    complained_about,
    find_cases,
    masks_for,
    may_see,
)
from app.portal.corrections import Answer, CorrectionRow, describe_correction
from app.portal.documents import DocumentName, names_of_documents
from app.portal.freezes import FreezeRow, describe_freeze, rules_of

router = APIRouter()

CITY_ZONE = timezone(timedelta(hours=6))  # Bangladesh, without summer time
FACTS = ("TRANSFER", "ACCOUNT", "APPROVAL")  # records of the banks, not words of the caller


class FileName(BaseModel):
    """Without the PDF we only know that the customer sent the file."""

    id: uuid.UUID
    file_id: str
    name: str
    has_pdf: bool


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
    """What was asked. A later step with the same id brings the result."""

    id: uuid.UUID
    type: str
    bank_id: str | None
    status: str
    attempts: int
    ready_at: datetime | None
    reason: str | None


class SourceCase(BaseModel):
    id: uuid.UUID
    city_case_id: str | None


class UsedCorrection(BaseModel):
    """What a correction changed here. Other banks don't see the officer's reason."""

    bank_id: str
    effect: str
    reason: str | None
    source: SourceCase | None


class Step(BaseModel):
    """`decision` is what an officer can correct."""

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
    decision: Answer | None
    corrections: list[CorrectionRow]
    uses: list[UsedCorrection]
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
    # These two texts are written for the caller and the caller's bank.
    for_callers_bank = viewer.bank_id is None or "VICTIM" in summary.our_role
    detail = CaseDetail(
        **summary.model_dump(),
        message_to_caller=case.message_to_caller if for_callers_bank else None,
        report_to_bank=case.report_to_bank if for_callers_bank else None,
        messages=await _messages(db, viewer, case),
        steps=await _steps(db, viewer, case),
        evidence=await _evidence(db, viewer, case),
        freezes=await _freezes(db, case, summary.run),
        links=links,
        links_at_other_banks=links_elsewhere,
    )
    masks = await masks_for(db, viewer, [case_id])
    return masks[case_id].clean(detail)


async def _freezes(db: Database, case: Case, run_name: str) -> list[FreezeRow]:
    """Of a complaint also the freeze it is about, without naming the case that made it."""
    freezes = (
        await db.scalars(
            select(Freeze)
            .join(Case, Case.id == case.id)
            .where(or_(Freeze.case_id == Case.id, complained_about()))
            .order_by(Freeze.freeze_id)
        )
    ).all()
    rules = await rules_of(db, freezes)
    return [
        describe_freeze(freeze, run_name, rules.get(freeze.id)).model_copy(
            update={"case_id": case.id}
        )
        for freeze in freezes
    ]


def _owns(viewer: Viewer, bank_id: str | None) -> bool:
    return viewer.bank_id is None or viewer.bank_id == bank_id


async def _messages(db: Database, viewer: Viewer, case: Case) -> list[CaseMessage]:
    messages = (
        await db.scalars(
            select(Message).where(Message.case_id == case.id).order_by(Message.city_at)
        )
    ).all()
    files = defaultdict(list)
    for file_id, name, id_, message_id, has_pdf in await db.execute(
        select(File.file_id, File.name, File.id, File.message_id, File.pdf.is_not(None))
        .where(File.run_id == case.run_id, File.message_id.in_([m.message_id for m in messages]))
        .order_by(File.file_id)
    ):
        files[message_id].append(FileName(id=id_, file_id=file_id, name=name, has_pdf=has_pdf))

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
    corrections = await _corrections(db, viewer, case.id)
    uses = await _used_corrections(db, viewer, case.id)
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
                id=action.id,
                type=action.type,
                bank_id=action.bank_id,
                status=action.status,
                attempts=action.attempts,
                ready_at=action.ready_at,
                reason=action.reason,
            )
            if action
            else None,
            decision=(step.features or {}).get("decision") if step.kind == "DECISION" else None,
            corrections=corrections[step.id],
            uses=uses[step.id],
            city_at=step.city_at,
            finished_at=step.finished_at,
        )
        for step, action in rows
    ]


async def _corrections(
    db: Database, viewer: Viewer, case_id: uuid.UUID
) -> dict[int, list[CorrectionRow]]:
    """What officers of the viewer's bank said about the decisions of this case."""
    query = (
        select(Correction, User.name)
        .join(CaseStep, CaseStep.id == Correction.step_id)
        .join(User, User.id == Correction.created_by)
        .where(CaseStep.case_id == case_id, Correction.removed_at.is_(None))
        .order_by(Correction.created_at)
    )
    if viewer.bank_id is not None:
        query = query.where(Correction.bank_id == viewer.bank_id)
    corrections = defaultdict(list)
    for correction, officer in await db.execute(query):
        corrections[correction.step_id].append(describe_correction(correction, officer))
    return corrections


async def _used_corrections(
    db: Database, viewer: Viewer, case_id: uuid.UUID
) -> dict[int, list[UsedCorrection]]:
    """Corrections of earlier cases that changed a decision here, also if removed since then."""
    source_step = aliased(CaseStep)
    rows = await db.execute(
        select(CorrectionUse, Correction, Case.id, Case.city_case_id, may_see(viewer))
        .join(CaseStep, CaseStep.id == CorrectionUse.step_id)
        .join(Correction, Correction.id == CorrectionUse.correction_id)
        .join(source_step, source_step.id == Correction.step_id)
        .join(Case, Case.id == source_step.case_id)
        .where(CaseStep.case_id == case_id)
        .order_by(Correction.created_at)
    )
    uses = defaultdict(list)
    for use, correction, source_id, source_name, sees_source in rows:
        uses[use.step_id].append(
            UsedCorrection(
                bank_id=correction.bank_id,
                effect=use.effect,
                reason=correction.reason if _owns(viewer, correction.bank_id) else None,
                source=SourceCase(id=source_id, city_case_id=source_name) if sees_source else None,
            )
        )
    return uses


async def _evidence(db: Database, viewer: Viewer, case: Case) -> list[EvidenceItem]:
    """Every bank may read the facts. What the caller wrote or sent is only for their own bank."""
    facts = await _facts_in_words(db, case)
    rows = await db.scalars(
        select(Evidence)
        .where(Evidence.case_id == case.id)
        .order_by(Evidence.city_at, Evidence.evidence_id)
    )

    def describe(item: Evidence) -> EvidenceItem:
        is_fact = item.kind in FACTS
        hidden = not is_fact and not _owns(viewer, item.bank_id)
        text = facts.get(item.evidence_id) or (None if is_fact else item.body)
        return EvidenceItem(
            evidence_id=item.evidence_id,
            kind=item.kind,
            bank_id=item.bank_id,
            # For an approval this is only the account, which the text names.
            info=None if item.kind == "APPROVAL" else item.info,
            hidden=hidden,
            text=None if hidden else text,
            city_at=item.city_at,
        )

    return [describe(item) for item in rows]


async def _facts_in_words(db: Database, case: Case) -> dict[str, str]:
    """One sentence for each piece of evidence, by its id."""
    words = {}
    rows = await db.execute(
        select(Evidence.evidence_id, Evidence.kind, Evidence.info, File.name)
        .outerjoin(File, (File.run_id == Evidence.run_id) & (File.file_id == Evidence.evidence_id))
        .where(Evidence.case_id == case.id)
    )
    for evidence_id, kind, info, file_name in rows:
        if kind == "TRANSFER":
            words[evidence_id] = "The bank's record of this transfer."
        elif kind == "ACCOUNT":
            words[evidence_id] = f"We looked up the account {evidence_id}."
        elif kind == "APPROVAL":
            words[evidence_id] = f"The duty manager approved a freeze on {info}."
        elif kind == "FILE" and file_name:
            words[evidence_id] = f"The customer sent the file {file_name}."

    for transfer in await db.scalars(select(CaseTransfer).where(CaseTransfer.case_id == case.id)):
        words[transfer.ref] = _transfer_in_words(transfer)
    results = await db.scalars(
        select(Action.result).where(Action.case_id == case.id, Action.result.is_not(None))
    )
    for result in results:
        if result.get("status") == "APPROVED" and result.get("evidence_id") in words:
            words[result["evidence_id"]] = (
                f"The duty manager approved a freeze of {taka(result['amount'])} "
                f"on {result['account_id']}."
            )
    return words


def _transfer_in_words(transfer: CaseTransfer) -> str:
    place = {
        "CASH": "was taken out as cash",
        "UNKNOWN": "went to an account that we can't see",
    }.get(transfer.to_account, f"went to {transfer.to_account}")
    text = f"At {transfer.city_at.astimezone(CITY_ZONE):%H:%M}, {taka(transfer.amount)} "
    text += f"from {transfer.from_account} {place}."
    if 0 < transfer.stolen < transfer.amount:
        text += f" {taka(transfer.stolen)} of it is stolen money."
    return text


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
