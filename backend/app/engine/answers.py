"""What a caller tells us later: answers to our questions, with their files."""

import logging
import re
import unicodedata
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.city.models import Transfer
from app.db.models import Action, CaseStep, Evidence, File, InboxEvent, Message
from app.db.session import new_session
from app.engine.context import RunContext
from app.engine.understanding import Understanding, understand, understand_statement
from app.engine.words import in_words
from app.extraction.pdf import extract_pdf
from app.records.codes import says_code
from app.records.steps import add_step

# We keep whether a code was right, and never the code.
RIGHT_CODE, WRONG_CODE = "The right code", "A wrong code, or none"

log = logging.getLogger(__name__)

# A report becomes POLICE_REPORT, which is what a bank gets, after we compared it.
UNCHECKED_REPORT, WRONG_REPORT = "UNCHECKED_POLICE_REPORT", "POLICE_REPORT_OF_ANOTHER_THEFT"
_REPORT = re.compile(r"general diary|police station|\bGD\b|জিডি|সাধারণ ডায়েরি|থানা", re.IGNORECASE)
# Code compares these. The model has no use for a one-time code.
NOT_FOR_THE_MODEL = (UNCHECKED_REPORT, WRONG_REPORT, "POLICE_REPORT", "ONE_TIME_CODE")


async def save_answer(
    db: AsyncSession,
    run: RunContext,
    case_id: uuid.UUID,
    info: str,
    answer: dict[str, Any],
    at: datetime,
    message: Message | None = None,
) -> None:
    """A statement of the caller, and every file with it. They count as evidence in this case.

    Without `message`, the one who wrote first has answered.
    """
    message = message or await first_message(db, case_id)
    text = answer["text"]
    if info == "ONE_TIME_CODE":
        text = RIGHT_CODE if await _is_right_code(db, case_id, text) else WRONG_CODE
    rows = [(answer["evidence_id"], "STATEMENT", text)]
    for attachment in answer["attachments"]:
        rows.append((attachment["id"], "FILE", None))
        await db.execute(
            insert(File)
            .values(
                run_id=run.run_id,
                file_id=attachment["id"],
                name=attachment["name"],
                message_id=message.message_id,
            )
            .on_conflict_do_nothing()
        )
    for evidence_id, kind, text in rows:
        await db.execute(
            insert(Evidence)
            .values(
                run_id=run.run_id,
                case_id=case_id,
                evidence_id=evidence_id,
                kind=kind,
                bank_id=message.bank_id,
                info=UNCHECKED_REPORT if kind == "FILE" and info == "POLICE_REPORT" else info,
                body=text,
                city_at=at,
            )
            .on_conflict_do_update(
                index_elements=["case_id", "evidence_id"],
                set_={"info": info if kind == "STATEMENT" else UNCHECKED_REPORT},
                where=(Evidence.info == "ATTACHED") & (info == "POLICE_REPORT"),
            )
        )


async def _is_right_code(db: AsyncSession, case_id: uuid.UUID, answer: str) -> bool:
    sent = await db.scalar(
        select(Action.result)
        .where(Action.case_id == case_id, Action.type == "SEND_CODE", Action.result.is_not(None))
        .order_by(Action.created_at.desc())
        .limit(1)
    )
    return bool(sent) and says_code(answer, sent["code_proof"])


async def caller_update(db: AsyncSession, run: RunContext, event: InboxEvent) -> None:
    """The caller has found something that we asked for, or writes by themselves."""
    update_ = event.payload
    message = await db.scalar(
        select(Message).where(
            Message.run_id == run.run_id, Message.message_id == update_["message_id"]
        )
    )
    if message is None or message.case_id is None:
        if message and message.replied_at is None:
            raise LookupError("the message has no case yet")  # the event is tried again
        log.warning("%s: an update for a message without a case", run.name)
        return
    await save_answer(db, run, message.case_id, update_["info"], update_, event.city_at, message)
    run.wake(message.case_id)


async def read_answers(run: RunContext, case_id: uuid.UUID) -> None:
    """Understands each statement and file once. Without the model, we try again later."""
    await _download_files(run, case_id)
    async with new_session() as db:
        message = await first_message(db, case_id)
        read = {
            evidence_id
            for ids in await db.scalars(
                select(CaseStep.evidence_ids).where(
                    CaseStep.case_id == case_id, CaseStep.kind == "ANSWER"
                )
            )
            for evidence_id in ids
        }
        rows = list(
            await db.scalars(
                select(Evidence)
                .where(Evidence.case_id == case_id, Evidence.kind.in_(("STATEMENT", "FILE")))
                .order_by(Evidence.city_at, Evidence.evidence_id)
            )
        )
    for row in rows:
        if row.evidence_id in read:
            continue
        claims = None
        if row.body and row.info not in NOT_FOR_THE_MODEL:
            ids = {
                "at": row.city_at,
                "run_id": run.run_id,
                "case_id": case_id,
                "message_id": message.id,
            }
            if row.info == "HOW_IT_HAPPENED":
                claims = await understand_statement(message.body, row.body, **ids)
            else:
                claims = await understand(row.body, **ids)
            if not claims.read_by_model:
                continue
        await _add_answer_step(row, claims)


async def _download_files(run: RunContext, case_id: uuid.UUID) -> None:
    """Reads the PDFs of the messages and answers in this case."""
    async with new_session() as db:
        message_ids = select(Message.message_id).where(Message.case_id == case_id)
        files = list(
            await db.scalars(
                select(File).where(
                    File.run_id == run.run_id,
                    File.message_id.in_(message_ids),
                    File.extraction_method.is_(None),
                )
            )
        )
        bank_id = (await first_message(db, case_id)).bank_id
    for file in files:
        try:
            pdf = await run.city.file(file.file_id)
            read = await extract_pdf(pdf)
        except Exception:  # one bad file must not stop the case
            log.exception("%s: could not read %s. Trying again", run.name, file.file_id)
            continue
        text = read.text.replace("\x00", "") if read.readable else ""
        async with new_session.begin() as db:
            await db.execute(
                update(File)
                .where(File.id == file.id)
                .values(pdf=pdf, body=text, extraction_method=read.method)
            )
            await db.execute(
                insert(Evidence)
                .values(
                    run_id=run.run_id,
                    case_id=case_id,
                    evidence_id=file.file_id,
                    kind="FILE",
                    bank_id=bank_id,
                    info=UNCHECKED_REPORT if _REPORT.search(text) else "ATTACHED",
                    body=text,
                    city_at=run.clock.now(),
                )
                .on_conflict_do_update(
                    index_elements=["case_id", "evidence_id"], set_={"body": text}
                )
            )


async def check_police_reports(case_id: uuid.UUID, reported: Transfer) -> None:
    """A report counts only if it is about this theft. Banks compare it with their records."""
    async with new_session() as db:
        reports = list(
            await db.scalars(
                select(Evidence).where(
                    Evidence.case_id == case_id,
                    Evidence.kind == "FILE",
                    Evidence.info == UNCHECKED_REPORT,
                    Evidence.body.is_not(None),
                )
            )
        )
    for report in reports:
        problem = find_mismatch(report.body or "", reported)
        async with new_session.begin() as db:
            await db.execute(
                update(Evidence)
                .where(Evidence.id == report.id)
                .values(info=WRONG_REPORT if problem else "POLICE_REPORT")
            )
            await add_step(
                db,
                case_id,
                "LOOKUP",
                "The police report doesn't fit this theft"
                if problem
                else "We checked the police report",
                city_at=report.city_at,
                reason=problem,
                uncertainty=None if report.body else "We can't read the file. The bank has to.",
                evidence_ids=[report.evidence_id],
            )


def find_mismatch(text: str, reported: Transfer) -> str | None:
    if not text:
        return None
    plain = "".join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)
    refs = {ref.upper() for ref in re.findall(r"\bTX-\d+", plain, re.IGNORECASE)}
    if reported.ref in refs:
        return None  # a scan may garble the amount
    if refs:
        return f"It names another transfer than {reported.ref}."
    amounts = {int(number.replace(",", "")) for number in re.findall(r"\d[\d,]*", plain)}
    if reported.amount not in amounts:
        return f"It doesn't name the amount of {reported.ref}."
    return None


async def _add_answer_step(row: Evidence, claims: Understanding | None) -> None:
    is_file = row.kind == "FILE"
    unread = "We can't read this file." if is_file and not row.body else None
    async with new_session.begin() as db:
        await add_step(
            db,
            row.case_id,
            "ANSWER",
            f"The caller sent the file {row.evidence_id}"
            if is_file
            else f"The caller told us {in_words(row.info)}",
            city_at=row.city_at,
            uncertainty=unread or shared_doubt(claims),
            bank_id=row.bank_id,
            detail={
                "info": row.info,
                "text": row.body,
                "understood": claims.as_detail() if claims else None,
            },
            evidence_ids=[row.evidence_id],
        )


def shared_doubt(claims: Understanding | None) -> str | None:
    """The model's own words may name people, so they stay in the detail of this step."""
    if claims is None or not claims.unsure_about:
        return None
    return (
        "Something in the text is unclear. The caller's bank can see what."
        if claims.read_by_model
        else claims.unsure_about
    )


async def latest_answer(case_id: uuid.UUID, *infos: str) -> str | None:
    async with new_session() as db:
        return await db.scalar(
            select(Evidence.body)
            .where(
                Evidence.case_id == case_id,
                Evidence.kind == "STATEMENT",
                Evidence.info.in_(infos),
            )
            .order_by(Evidence.city_at.desc())
            .limit(1)
        )


async def everything_said(case_id: uuid.UUID) -> Understanding:
    """What the caller has told us so far, as one. The newest word on each point counts."""
    async with new_session() as db:
        details = await db.scalars(
            select(CaseStep.detail)
            .where(CaseStep.case_id == case_id, CaseStep.kind.in_(("MESSAGE", "ANSWER")))
            .order_by(CaseStep.id)
        )
        said = [detail["understood"] for detail in details if detail.get("understood")]
    first, *later = said
    together = dict(first)
    for claims in later:
        for name in ("amount_taka", "time"):
            together[name] = claims.get(name) or together.get(name)
        for name in ("transfer_ids", "account_ids"):
            together[name] = [*claims[name], *together[name]]
    return Understanding(**together)


async def first_message(db: AsyncSession, case_id: uuid.UUID) -> Message:
    return (
        await db.scalars(
            select(Message).where(Message.case_id == case_id).order_by(Message.city_at).limit(1)
        )
    ).one()
