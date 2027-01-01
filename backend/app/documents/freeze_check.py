"""Checks a freeze before we ask for it: the document to name, and the evidence to send.

Some banks refuse a second request, so the first one has to be complete.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from app.db.models import Action, Bank, CaseTransfer, DocumentWithdrawal, Evidence
from app.db.session import new_session
from app.documents.freeze_rules import BankRules, EvidenceKind, FreezeRule, Need, rules_of
from app.documents.rules import CITY_TIME

# A caller answers in minutes, but has to go to the police for a report.
_HARD_TO_GET = {"POLICE_REPORT": 10}

Have = Mapping[EvidenceKind, Sequence[str]]  # the ids that we could send


@dataclass(frozen=True, kw_only=True)
class Plan:
    """One way to do it. Send the request only if nothing is missing."""

    basis: str  # the document
    evidence: list[str]
    missing: list[EvidenceKind]

    @property
    def is_ready(self) -> bool:
        return not self.missing


@dataclass(frozen=True, kw_only=True)
class FreezePlan(Plan):
    kind: str  # PERMANENT or TEMPORARY
    amounts: list[int]  # one request for each
    not_covered: int  # what the bank doesn't freeze in this way
    channel: str | None
    lasts_minutes: int | None


async def plan_freeze(
    run_id: uuid.UUID, case_id: uuid.UUID, account_id: str, amount: int, at: datetime
) -> list[FreezePlan]:
    """The best way comes first. Empty: this bank gives no way, or its rules can't be read."""
    rules = await rules_of(run_id, await _bank_of(account_id), at)
    if rules is None:
        return []
    have = await _evidence(case_id, account_id, only_stolen=True)
    asked_before = await _was_asked(case_id, account_id)
    return ways_to_freeze(rules, amount, have, at, asked_before)


async def plan_confirmation(
    run_id: uuid.UUID, case_id: uuid.UUID, account_id: str, amount: int, basis: str, at: datetime
) -> list[Plan]:
    """How to make a freeze permanent. `basis` is the document that it was made under.

    If that one is gone, the ways under the document that replaced it come first.
    """
    rules = await rules_of(run_id, await _bank_of(account_id), at)
    if rules is None:
        return []
    have = await _evidence(case_id, account_id, only_stolen=True)
    return ways_to_confirm(rules, amount, basis, have, await _successor(run_id, basis))


async def plan_release(
    run_id: uuid.UUID, case_id: uuid.UUID, account_id: str, amount: int, at: datetime
) -> Plan | None:
    """Only what the bank wants to see. Whether the owner tells the truth is another question."""
    rules = await rules_of(run_id, await _bank_of(account_id), at)
    if rules is None or rules.release is None:
        return None
    have = await _evidence(case_id, account_id, only_stolen=False)
    return Plan(basis=rules.release.document, **_compare(rules.release.needs, amount, have))


def ways_to_freeze(
    rules: BankRules, amount: int, have: Have, at: datetime, asked_before: bool
) -> list[FreezePlan]:
    plans = []
    for rule in rules.freezes:
        if asked_before and rule.asking_again == "REFUSED":
            continue
        amounts = _split(rule, amount)
        plans.append(
            FreezePlan(
                basis=rule.basis,
                kind=rule.kind,
                amounts=amounts,
                not_covered=amount - sum(amounts),
                channel=_channel(rules, at),
                lasts_minutes=rule.lasts_minutes,
                # The whole amount counts, so that splitting never saves a police report.
                **_compare(rule.needs, amount, have),
            )
        )
    return sorted(plans, key=lambda plan: (_effort(plan), plan.not_covered, plan.kind))


def ways_to_confirm(
    rules: BankRules, amount: int, basis: str, have: Have, successor: str | None = None
) -> list[Plan]:
    same = [rule for rule in rules.freezes if rule.basis == basis]
    # If the document is gone, the freeze must meet one of the rules that count now.
    plans = [
        Plan(
            basis=rule.basis,
            **_compare(
                rule.confirm_needs if rule.kind == "TEMPORARY" else rule.needs, amount, have
            ),
        )
        for rule in same or rules.freezes
    ]
    # Another rule may be about something else, so what replaced the old one comes first.
    return sorted(plans, key=lambda plan: (plan.basis != successor, _effort(plan)))


def _compare(needs: list[Need], amount: int, have: Have) -> dict[str, list]:
    needed = list(dict.fromkeys(need.evidence for need in needs if amount > need.above))
    return {
        "evidence": [id_ for kind in needed for id_ in have.get(kind, ())],
        "missing": [kind for kind in needed if not have.get(kind)],
    }


def _effort(plan: Plan) -> int:
    return sum(_HARD_TO_GET.get(kind, 1) for kind in plan.missing)


def _split(rule: FreezeRule, amount: int) -> list[int]:
    most = rule.most_per_request
    if most is None or amount <= most:
        return [amount]
    if rule.asking_again != "ALLOWED":
        return [most]
    parts = [most] * (amount // most)
    return [*parts, amount % most] if amount % most else parts


def _channel(rules: BankRules, at: datetime) -> str | None:
    now = at.astimezone(CITY_TIME).strftime("%H:%M")
    for rule in rules.channels:
        over_midnight = rule.start > rule.end
        after_start, before_end = now >= rule.start, now < rule.end
        if (after_start or before_end) if over_midnight else (after_start and before_end):
            return rule.channel
    return None


async def _bank_of(account_id: str) -> str:
    async with new_session() as db:
        return (
            await db.scalars(
                select(Bank.id).where(func.starts_with(account_id, Bank.account_prefix))
            )
        ).one()


async def _successor(run_id: uuid.UUID, document_id: str) -> str | None:
    """What replaced this document tonight. That one may have been replaced again."""
    async with new_session() as db:
        rows = await db.execute(
            select(DocumentWithdrawal.document_id, DocumentWithdrawal.replaced_by).where(
                DocumentWithdrawal.run_id == run_id
            )
        )
        replaced_by = {old: new for old, new in rows}
    newest = None
    while document_id in replaced_by:
        newest = document_id = replaced_by.pop(document_id)
    return newest


async def _was_asked(case_id: uuid.UUID, account_id: str) -> bool:
    """Also if we got no answer, because then the bank may have the request."""
    async with new_session() as db:
        asked = await db.scalar(
            select(func.count()).where(
                Action.case_id == case_id,
                Action.type == "REQUEST_FREEZE",
                Action.request["account_id"].astext == account_id,
                Action.status.in_(("UNKNOWN", "STARTED", "DONE")),
            )
        )
    return bool(asked)


async def _evidence(case_id: uuid.UUID, account_id: str, *, only_stolen: bool) -> Have:
    """What this case has for a request about this account."""
    async with new_session() as db:
        traces = select(CaseTransfer.ref).where(
            CaseTransfer.case_id == case_id, CaseTransfer.to_account == account_id
        )
        if only_stolen:
            traces = traces.where(CaseTransfer.stolen > 0)
        have: dict[EvidenceKind, list[str]] = {
            "TRACE": list(await db.scalars(traces.order_by(CaseTransfer.city_at)))
        }
        rows = await db.scalars(
            select(Evidence).where(Evidence.case_id == case_id).order_by(Evidence.city_at)
        )
        for row in rows:
            if kind := _kind_of(row, account_id):
                have.setdefault(kind, []).append(row.evidence_id)
    return have


def _kind_of(row: Evidence, account_id: str) -> EvidenceKind | None:
    if row.kind == "STATEMENT":
        return "STATEMENT"
    if row.kind == "ACCOUNT" and row.evidence_id == account_id:
        return "ACCOUNT_CHECK"
    if row.kind == "APPROVAL" and row.info == account_id:
        return "APPROVAL"
    if row.kind == "FILE" and row.info == "POLICE_REPORT":
        return "POLICE_REPORT"
    return None
