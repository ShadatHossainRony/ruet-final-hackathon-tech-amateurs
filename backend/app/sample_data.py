"""Fills an empty development database with an invented run, to work on the pages.

python -m app.sample_data

It replaces its own earlier run and touches nothing else. It refuses to run in production.
"""

import asyncio
import hashlib
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import (
    Action,
    Case,
    CaseBank,
    CaseLink,
    CaseStep,
    CaseTransfer,
    Correction,
    CorrectionUse,
    Document,
    Evidence,
    File,
    Freeze,
    LLMCall,
    Message,
    Run,
)
from app.db.session import engine, new_session
from app.records.steps import add_step

SOURCE = "sample"
START = datetime(2027, 1, 1, 17, 0, tzinfo=UTC)
SMALLEST_PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF"  # noqa: E501


LIKELY_MULE = {
    "case_kind": "THEFT",
    "how": "CODE_SHARED",
    "account_type": "STUDENT",
    "account_age": "UNDER_90_DAYS",
    "moved_on_fast": True,
    "dealt_before": False,
}


def minute(number: int) -> datetime:
    return START + timedelta(minutes=number)


async def fill(db: AsyncSession) -> None:
    await _remove_corrections(db)
    await db.execute(delete(Run).where(Run.source_id == SOURCE))
    await db.execute(delete(Document).where(Document.document_id.startswith("SAMPLE-")))
    run = Run(
        source_id=SOURCE,
        city_run_id="R-1",
        status="RUNNING",
        starts_at=START,
        ends_at=minute(70),
        seconds_per_minute=9,
    )
    db.add(run)
    _add_documents(db)
    await db.flush()
    first = await _add_theft_across_three_banks(db, run)
    second = await _add_theft_with_the_same_receiver(db, run)
    await _add_wrong_freeze(db, run)
    _add_question(db, run)
    case_a, case_b = sorted((first, second), key=lambda case: case.id)
    db.add(
        CaseLink(
            case_a=case_a.id,
            case_b=case_b.id,
            account_id="NB-7204",
            reason="Money of both victims arrived at NB-7204 within ten minutes.",
        )
    )


async def _remove_corrections(db: AsyncSession) -> None:
    """The database keeps the step of a correction, so these have to go first."""
    old = (
        select(Correction.id)
        .join(CaseStep, CaseStep.id == Correction.step_id)
        .join(Case, Case.id == CaseStep.case_id)
        .join(Run, Run.id == Case.run_id)
        .where(Run.source_id == SOURCE)
    )
    await db.execute(delete(CorrectionUse).where(CorrectionUse.correction_id.in_(old)))
    await db.execute(delete(Correction).where(Correction.id.in_(old)))


def _add_documents(db: AsyncSession) -> None:
    for document_id, issuer, title, body in [
        (
            "SAMPLE-NEON-FREEZE",
            "NEON",
            "Temporary freeze after a fraud report",
            "# Temporary freeze\nA traced transfer and the caller's statement are needed.",
        ),
        (
            "SAMPLE-DOEL-FREEZE",
            "DOEL",
            "সন্দেহজনক লেনদেন স্থগিত করার নিয়ম",
            "# নিয়ম\nলেনদেনের আইডি দিতে হবে।",
        ),
    ]:
        db.add(
            Document(
                document_id=document_id,
                issuer=issuer,
                title=title,
                issued=date(2026, 6, 1),
                effective=date(2026, 6, 15),
                body=body,
                extraction_method="ORIGINAL",
                content_hash=hashlib.sha256(body.encode()).digest(),
            )
        )


async def _add_theft_across_three_banks(db: AsyncSession, run: Run) -> Case:
    case = Case(
        run_id=run.id,
        city_case_id="K-1",
        kind="THEFT",
        status="WAITING",
        confidence="MEDIUM",
        summary="60,000 Tk went from BC-5101 to NB-7204 after a call about a blocked card. "
        "Part of it moved on to DW-8815.",
        stolen_amount=60_000,
        opened_at=minute(2),
    )
    db.add(case)
    await db.flush()
    message = Message(
        run_id=run.id,
        message_id="MSG-101",
        case_id=case.id,
        bank_id="BCB",
        customer_id="C-9001",
        customer_name="Farhana Akter",
        customer_accounts=["BC-5101"],
        body="amar account theke 60 hajar taka chole gese! 01711-223344 theke phone korsilo, "
        "bolse card block hobe. NB-7204 e gese",
        transfer_ref="TX-5550001",
        city_at=minute(1),
        intent="THEFT",
        language="banglish",
    )
    db.add_all(
        [
            message,
            CaseBank(case_id=case.id, bank_id="BCB", role="VICTIM"),
            CaseBank(case_id=case.id, bank_id="NEON", role="HOLDER"),
            CaseBank(case_id=case.id, bank_id="DOEL", role="HOLDER"),
            File(
                run_id=run.id,
                file_id="F-1",
                name="receipt.pdf",
                message_id="MSG-101",
                pdf=SMALLEST_PDF,
                body="Receipt TX-5550001",
                extraction_method="TEXT_LAYER",
            ),
            File(run_id=run.id, file_id="F-3", name="police_report.pdf", message_id="MSG-101"),
            Evidence(
                run_id=run.id,
                case_id=case.id,
                evidence_id="TX-5550001",
                kind="TRANSFER",
                info="REPORTED",
                city_at=minute(0),
            ),
            Evidence(
                run_id=run.id,
                case_id=case.id,
                evidence_id="NB-7204",
                kind="ACCOUNT",
                bank_id="NEON",
                city_at=minute(3),
            ),
            Evidence(
                run_id=run.id,
                case_id=case.id,
                evidence_id="AP-1",
                kind="APPROVAL",
                bank_id="DOEL",
                info="DW-8815",
                city_at=minute(12),
            ),
            Evidence(
                run_id=run.id,
                case_id=case.id,
                evidence_id="ST-1",
                kind="STATEMENT",
                bank_id="BCB",
                info="HOW_IT_HAPPENED",
                body="ekjon phone kore OTP chaise, ami diye disi",
                city_at=minute(8),
            ),
            Freeze(
                run_id=run.id,
                freeze_id="FZ-1",
                case_id=case.id,
                account_id="NB-7204",
                bank_id="NEON",
                amount=35_000,
                kind="TEMPORARY",
                status="ACTIVE",
                basis="SAMPLE-NEON-FREEZE",
                expires_at=minute(45),
            ),
            Freeze(
                run_id=run.id,
                freeze_id="FZ-2",
                case_id=case.id,
                account_id="DW-8815",
                bank_id="DOEL",
                amount=5_000,
                kind="PERMANENT",
                status="ACTIVE",
                basis="SAMPLE-DOEL-FREEZE",
            ),
        ]
    )
    for ref, source, target, amount, at in [
        ("TX-5550001", ("BC-5101", "BCB"), ("NB-7204", "NEON"), 60_000, 0),
        ("TX-5550002", ("NB-7204", "NEON"), ("DW-8815", "DOEL"), 25_000, 4),
        ("TX-5550003", ("DW-8815", "DOEL"), ("CASH", "CASH"), 20_000, 9),
    ]:
        db.add(
            CaseTransfer(
                case_id=case.id,
                ref=ref,
                from_account=source[0],
                from_bank=source[1],
                to_account=target[0],
                to_bank=target[1],
                amount=amount,
                stolen=amount,
                city_at=minute(at),
            )
        )
    freeze_request = Action(
        case_id=case.id,
        city_action_id="A-3",
        type="REQUEST_FREEZE",
        bank_id="NEON",
        idempotency_key="sample-freeze-1",
        request={"account_id": "NB-7204", "amount": 35_000},
        status="DONE",
        ready_at=minute(15),
        result={"status": "ACCEPTED", "freeze_id": "FZ-1", "kind": "TEMPORARY"},
    )
    police_report = Action(
        case_id=case.id,
        city_action_id="A-4",
        type="ASK_CALLER",
        bank_id="BCB",
        idempotency_key="sample-police-report",
        request={"info": "POLICE_REPORT"},
        status="STARTED",
        ready_at=minute(31),
    )
    db.add_all([freeze_request, police_report])
    await db.flush()
    await add_step(
        db,
        case.id,
        "MESSAGE",
        "A customer reported a theft",
        city_at=minute(1),
        bank_id="BCB",
        detail={"language": "banglish", "claim": "60,000 Tk, caller used 01711-223344"},
    )
    await add_step(
        db,
        case.id,
        "LOOKUP",
        "Followed the money from BC-5101",
        city_at=minute(2),
        reason="TX-5550001 exists, and the sending account belongs to the caller.",
        evidence_ids=["TX-5550001"],
    )
    await add_step(
        db,
        case.id,
        "LOOKUP",
        "Checked NB-7204",
        city_at=minute(3),
        reason="The account is 40 days old and sends money on within minutes.",
        bank_id="NEON",
        detail={"owner": "Jamal Uddin", "phone": "01XXX-720455", "balance": 35_000},
        evidence_ids=["NB-7204"],
    )
    await add_step(
        db,
        case.id,
        "DECISION",
        "Ask Neon Bank to freeze 35,000 Tk on NB-7204",
        city_at=minute(9),
        reason="The caller was tricked by phone, and the money arrived directly.",
        uncertainty="The account also received 2,000 Tk that may be honest money.",
        document_ids=["SAMPLE-NEON-FREEZE"],
        evidence_ids=["TX-5550001", "ST-1"],
        features={"decision": "FREEZE", **LIKELY_MULE},
    )
    await add_step(
        db,
        case.id,
        "ACTION",
        "Neon Bank accepted a temporary freeze",
        city_at=minute(15),
        document_ids=["SAMPLE-NEON-FREEZE"],
        action_id=freeze_request.id,
    )
    await add_step(
        db,
        case.id,
        "QUESTION",
        "Waiting for the police report",
        city_at=minute(16),
        status="WAITING",
        bank_id="BCB",
        action_id=police_report.id,
    )
    db.add_all(
        [
            _llm_call(run, message_id=message.id, purpose="triage", cost="0.000900"),
            _llm_call(run, case_id=case.id, purpose="decide", cost="0.004100"),
        ]
    )
    return case


async def _add_theft_with_the_same_receiver(db: AsyncSession, run: Run) -> Case:
    case = Case(
        run_id=run.id,
        city_case_id="K-2",
        kind="THEFT",
        status="OPEN",
        confidence="HIGH",
        summary="12,000 Tk went from OH-3307 to NB-7204 for a parcel that doesn't exist.",
        stolen_amount=12_000,
        opened_at=minute(11),
    )
    db.add(case)
    await db.flush()
    db.add_all(
        [
            Message(
                run_id=run.id,
                message_id="MSG-102",
                case_id=case.id,
                bank_id="OHB",
                customer_id="C-9002",
                customer_name="Rezaul Karim",
                customer_accounts=["OH-3307"],
                body="I paid a delivery fee and it was a fake page. Please help.",
                city_at=minute(10),
                intent="THEFT",
                language="en",
            ),
            CaseBank(case_id=case.id, bank_id="OHB", role="VICTIM"),
            CaseBank(case_id=case.id, bank_id="NEON", role="HOLDER"),
            CaseTransfer(
                case_id=case.id,
                ref="TX-5550010",
                from_account="OH-3307",
                from_bank="OHB",
                to_account="NB-7204",
                to_bank="NEON",
                amount=12_000,
                stolen=12_000,
                city_at=minute(8),
            ),
            Action(
                case_id=case.id,
                type="REQUEST_FREEZE",
                bank_id="NEON",
                idempotency_key="sample-freeze-2",
                request={"account_id": "NB-7204", "amount": 12_000},
                status="UNKNOWN",
                reason="BANK_TIMEOUT",
                attempts=1,
            ),
        ]
    )
    await add_step(
        db,
        case.id,
        "DECISION",
        "Freeze the stolen money, starting at NB-7204",
        city_at=minute(13),
        reason="The caller was tricked, and the account is less than 90 days old.",
        features={"decision": "FREEZE", **LIKELY_MULE, "how": "PRIZE_OR_JOB"},
    )
    await add_step(
        db,
        case.id,
        "ERROR",
        "Neon Bank didn't answer the freeze request",
        city_at=minute(14),
        status="FAILED",
        reason="It may or may not have worked. We ask the bank for its list of requests.",
    )
    return case


async def _add_wrong_freeze(db: AsyncSession, run: Run) -> Case:
    case = Case(
        run_id=run.id,
        city_case_id="K-3",
        kind="FREEZE_COMPLAINT",
        status="CLOSED",
        outcome="RELEASED",
        confidence="HIGH",
        summary="The money on SK-6620 was a salary. The freeze was lifted.",
        message_to_caller="Your 18,000 Tk are free again. We are sorry for the trouble.",
        report_to_bank="FZ-9 was released, because the money came from an employer.",
        opened_at=minute(5),
        closed_at=minute(20),
    )
    db.add(case)
    await db.flush()
    db.add_all(
        [
            Message(
                run_id=run.id,
                message_id="MSG-103",
                case_id=case.id,
                bank_id="SKY",
                customer_id="C-9003",
                customer_name="Nasrin Sultana",
                customer_accounts=["SK-6620"],
                body="আমার বেতনের টাকা আটকে আছে কেন? ফোন ০১৮১১-৫৫৬৬৭৭",
                city_at=minute(4),
                intent="FREEZE_COMPLAINT",
                language="bn",
            ),
            File(
                run_id=run.id,
                file_id="F-2",
                name="salary.pdf",
                message_id="MSG-103",
                pdf=SMALLEST_PDF,
                body="Salary slip",
                extraction_method="OCR",
            ),
            CaseBank(case_id=case.id, bank_id="SKY", role="VICTIM"),
            Freeze(
                run_id=run.id,
                freeze_id="FZ-9",
                case_id=case.id,
                account_id="SK-6620",
                bank_id="SKY",
                amount=18_000,
                kind="PERMANENT",
                status="RELEASED",
            ),
        ]
    )
    await add_step(
        db,
        case.id,
        "LOOKUP",
        "FZ-9 holds 18,000 Tk on SK-6620",
        city_at=minute(6),
        detail={"freeze_id": "FZ-9"},
    )
    await add_step(
        db,
        case.id,
        "DECISION",
        "Lift the freeze on SK-6620",
        city_at=minute(12),
        reason="The same employer has paid the same amount for six months.",
    )
    return case


def _add_question(db: AsyncSession, run: Run) -> None:
    db.add(
        Message(
            run_id=run.id,
            message_id="MSG-104",
            bank_id="NEON",
            customer_id="C-9004",
            customer_name="Tanvir Hasan",
            customer_accounts=["NB-1188"],
            body="What do you need to freeze an account?",
            city_at=minute(6),
            intent="QUESTION",
            language="en",
            reply="A traced transfer and your statement.",
            reply_sources=["SAMPLE-NEON-FREEZE"],
            replied_at=minute(6),
        )
    )


def _llm_call(run: Run, *, purpose: str, cost: str, **target) -> LLMCall:
    return LLMCall(
        run_id=run.id,
        purpose=purpose,
        model="sample",
        cost_usd=Decimal(cost),
        latency_ms=2500,
        status="OK",
        **target,
    )


async def main() -> None:
    if get_settings().app_env == "production":
        sys.exit("This is the production system. Invented data doesn't belong here.")
    async with new_session.begin() as db:
        await fill(db)
    await engine.dispose()
    print("The sample run R-1 is ready.")


if __name__ == "__main__":
    asyncio.run(main())
