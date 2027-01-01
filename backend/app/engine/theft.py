"""Works on a theft: asks, follows the money, decides, freezes, and makes freezes last."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from app.city.errors import CityError
from app.city.models import Account, Transfer
from app.db.models import (
    Case,
    CaseBank,
    CaseLink,
    CaseStep,
    CaseTransfer,
    Correction,
    Evidence,
    Freeze,
)
from app.db.session import new_session
from app.documents.freeze_check import FreezePlan, Plan, plan_confirmation, plan_freeze
from app.documents.freeze_rules import rules_of
from app.engine.actions import FREEZING_TAKES, OPEN, actions_of, ask, start
from app.engine.answers import (
    check_police_reports,
    everything_said,
    first_message,
    read_answers,
)
from app.engine.closing import close_if_followed, close_if_known
from app.engine.complaints import find_released
from app.engine.context import RunContext
from app.engine.intake import add_lookup_step, save_reported_transfer
from app.engine.judgement import (
    Claim,
    Judgement,
    features,
    honest_signs,
    judge,
    sign_of_correction,
    signs_of_account,
    signs_of_claim,
)
from app.engine.tracing import CASH, UNKNOWN, Place, Trail, trace
from app.engine.transfers import MOST_DIFFERENCE, PART, REPORTED, find_parts, find_transfer
from app.engine.words import taka
from app.records.corrections import find_corrections, save_correction_use
from app.records.steps import add_step

FREEZE_ACTIONS = ("REQUEST_FREEZE", "CONFIRM_FREEZE", "ESCALATE")
LEAST_WORTH_FREEZING = 100
# When we don't know the transfer: one round after the other, each only if the last didn't help.
NEXT_QUESTIONS = (
    [("TRANSACTION_ID", "We ask the caller for the id of the transfer")],
    [
        ("AMOUNT_AND_TIME", "We ask the caller how much it was, and when"),
        ("RECIPIENT", "We ask the caller who got the money"),
    ],
    [("PAYMENT_PROOF", "We ask the caller for a receipt")],
)
# Asking takes six minutes, and a freeze has ended ten minutes earlier than its document says.
# The rest is for slow answers of a model or a bank.
RENEW_BEFORE_THE_END = timedelta(minutes=23)
WATCH_MINUTES = 30
MOST_TRIES = 3  # for one account, when its bank refuses
# The bank will say the same again, whatever we send.
FINAL_REFUSALS = {"DUPLICATE_REQUEST"}


@dataclass(frozen=True)
class Held:
    """Our freezes and open requests on one account, in this case."""

    amount: int
    refusals: list[str]
    is_waiting: bool


async def work_on_theft(run: RunContext, case: Case) -> bool:
    """True when nothing more can change, so that the case can be closed."""
    await keep_freezes(run, case)  # first, because reading and asking can take long
    # Always: some banks need the statement, and a lie often shows here.
    await ask(run, case, "HOW_IT_HAPPENED", "We ask the caller how it happened")
    await read_answers(run, case.id)
    reported = await reported_transfer(run, case.id) or await _find_missing_transfer(run, case)
    if reported is None:
        await close_if_known(run, case)
        return False
    if await close_if_followed(run, case, reported.ref):
        return False
    taken = [reported, *await _other_parts(run, case, reported)]
    await check_police_reports(case.id, taken)
    now = run.clock.now()
    trail = await trace(run, case, taken, lambda place: bool(honest_signs(place, now)))
    await _save_trail(run, case, trail)
    judgement = await _decide(run, case, taken, trail)
    if judgement and judgement.decision != "NO_FREEZE":
        await _watch(run, case, trail)
    if judgement and judgement.decision == "FREEZE":
        for place in trail.places:
            if not honest_signs(place, now):
                await _freeze(run, case, place)
    await keep_freezes(run, case)
    return await _is_settled(case, judgement, trail)


async def _is_settled(case: Case, judgement: Judgement | None, trail: Trail) -> bool:
    """All of it is frozen for good or left as cash."""
    if await actions_of(case.id, *FREEZE_ACTIONS, statuses=OPEN):
        return False
    if judgement and judgement.decision != "FREEZE":
        return False
    async with new_session() as db:
        freezes = list(
            await db.scalars(
                select(Freeze).where(
                    Freeze.case_id == case.id, Freeze.status.in_(("STARTING", "ACTIVE"))
                )
            )
        )
    lasting = sum(f.amount for f in freezes if f.kind == "PERMANENT" and f.status == "ACTIVE")
    cash = sum(
        stolen for transfer, stolen in trail.transfers.values() if transfer.to_account == CASH
    )
    return lasting + cash >= (case.stolen_amount or 0)


async def reported_transfer(run: RunContext, case_id: uuid.UUID) -> Transfer | None:
    async with new_session() as db:
        ref = await db.scalar(
            select(Evidence.evidence_id).where(
                Evidence.case_id == case_id, Evidence.info == REPORTED
            )
        )
    return await run.city.transfer(ref) if ref else None


async def _find_missing_transfer(run: RunContext, case: Case) -> Transfer | None:
    """With what the caller has added since. Otherwise asks for the next thing."""
    async with new_session() as db:
        message = await first_message(db, case.id)
    found = await find_transfer(run, message.customer_accounts, await everything_said(case.id))
    if found.transfer is None:
        if await actions_of(case.id, "ASK_CALLER", statuses=OPEN):
            return None
        for questions in NEXT_QUESTIONS:
            asked = [await ask(run, case, info, title) for info, title in questions]
            if any(asked):
                return None
        return None
    async with new_session.begin() as db:
        await save_reported_transfer(db, run, case.id, found.transfer)
        await add_lookup_step(db, run, case.id, found)
        await _set_amount(db, case, message.bank_id, found.transfer.amount)
    return found.transfer


async def _set_amount(db, case: Case, bank_id: str, amount: int) -> None:
    case.stolen_amount = amount
    case.summary = f"A customer of {bank_id} reports a theft of {taka(amount)}."
    await db.execute(
        update(Case)
        .where(Case.id == case.id)
        .values(stolen_amount=case.stolen_amount, summary=case.summary)
    )


async def _other_parts(run: RunContext, case: Case, reported: Transfer) -> list[Transfer]:
    """When the caller lost more than the reported transfer, we look for the rest."""
    known = await _saved_parts(run, case.id)
    said = await everything_said(case.id)
    if known or (said.amount_taka or 0) <= reported.amount * (1 + MOST_DIFFERENCE):
        return known
    parts = await find_parts(run, reported, said.amount_taka)
    async with run.grouping, new_session.begin() as db:
        followed = set(
            await db.scalars(
                select(Evidence.evidence_id).where(
                    Evidence.run_id == run.run_id,
                    Evidence.case_id != case.id,
                    Evidence.info.in_((REPORTED, PART)),
                )
            )
        )
        parts = [part for part in parts if part.ref not in followed]
        if not parts:
            return []
        for part in parts:
            await save_reported_transfer(db, run, case.id, part, PART)
            await add_step(
                db,
                case.id,
                "LOOKUP",
                f"{part.ref}: {taka(part.amount)} went from {part.from_account} "
                f"to {part.to_account}",
                city_at=run.clock.now(),
                reason=f"It was made shortly before or after {reported.ref}, to a new receiver. "
                f"Together the transfers are the {taka(said.amount_taka)} the caller speaks of.",
                uncertainty="The caller didn't name this transfer.",
                evidence_ids=[part.ref],
            )
        message = await first_message(db, case.id)
        total = reported.amount + sum(part.amount for part in parts)
        await _set_amount(db, case, message.bank_id, total)
    return parts


async def _saved_parts(run: RunContext, case_id: uuid.UUID) -> list[Transfer]:
    async with new_session() as db:
        refs = list(
            await db.scalars(
                select(Evidence.evidence_id)
                .where(Evidence.case_id == case_id, Evidence.info == PART)
                .order_by(Evidence.city_at, Evidence.evidence_id)
            )
        )
    return [await run.city.transfer(ref) for ref in refs]


# The money


async def _save_trail(run: RunContext, case: Case, trail: Trail) -> None:
    async with new_session.begin() as db:
        known = set(
            await db.scalars(select(CaseTransfer.ref).where(CaseTransfer.case_id == case.id))
        )
        for ref, (transfer, stolen) in trail.transfers.items():
            await db.execute(
                insert(CaseTransfer)
                .values(
                    case_id=case.id,
                    ref=ref,
                    from_account=transfer.from_account,
                    from_bank=transfer.from_bank,
                    to_account=transfer.to_account,
                    to_bank=transfer.to_bank,
                    amount=transfer.amount,
                    stolen=stolen,
                    city_at=transfer.at,
                )
                .on_conflict_do_update(index_elements=["case_id", "ref"], set_={"stolen": stolen})
            )
            if transfer.to_bank not in (CASH, UNKNOWN):
                await db.execute(
                    insert(CaseBank)
                    .values(case_id=case.id, bank_id=transfer.to_bank, role="HOLDER")
                    .on_conflict_do_nothing()
                )
            if ref not in known:
                to = "was taken out as cash" if transfer.to_account == CASH else "went on"
                where = "" if transfer.to_account == CASH else f" to {transfer.to_account}"
                mixed = stolen < transfer.amount
                await add_step(
                    db,
                    case.id,
                    "LOOKUP",
                    f"{ref}: {taka(stolen)} {to} from {transfer.from_account}{where}",
                    city_at=run.clock.now(),
                    uncertainty="Other money was in the account too, so this part is an estimate."
                    if mixed
                    else None,
                    evidence_ids=[ref],
                )
        for place in trail.places:  # an account counts as checked once we looked it up
            await db.execute(
                insert(Evidence)
                .values(
                    run_id=run.run_id,
                    case_id=case.id,
                    evidence_id=place.account.account_id,
                    kind="ACCOUNT",
                    bank_id=place.account.bank,
                    city_at=run.clock.now(),
                )
                .on_conflict_do_nothing()
            )
        await _link_cases(db, case, [place.account.account_id for place in trail.places])


async def _link_cases(db, case: Case, accounts: list[str]) -> None:
    other = aliased(Case)
    rows = await db.execute(
        select(other.id, CaseTransfer.to_account)
        .join(CaseTransfer, CaseTransfer.case_id == other.id)
        .where(
            other.run_id == case.run_id,
            other.kind == "THEFT",
            other.id != case.id,
            CaseTransfer.to_account.in_(accounts),
            CaseTransfer.stolen > 0,
        )
        .distinct()
    )
    for other_id, account_id in rows.all():
        first, second = sorted((case.id, other_id))
        await db.execute(
            insert(CaseLink)
            .values(
                case_a=first,
                case_b=second,
                account_id=account_id,
                reason=f"Stolen money of both cases reached {account_id}.",
            )
            .on_conflict_do_nothing()
        )


async def _watch(run: RunContext, case: Case, trail: Trail) -> None:
    now = run.clock.now()
    watches = await actions_of(case.id, "WATCH_ACCOUNT")
    for place in trail.places:
        account_id = place.account.account_id
        covered = any(
            watch.request["account_id"] == account_id
            and (
                watch.status in OPEN
                or (watch.ready_at and watch.ready_at + timedelta(minutes=WATCH_MINUTES) > now)
            )
            for watch in watches
        )
        if place.remaining >= LEAST_WORTH_FREEZING and not covered:
            await start(
                run,
                case,
                "WATCH_ACCOUNT",
                {"account_id": account_id, "minutes": WATCH_MINUTES},
                f"We watch {account_id}, to see where the money goes",
                bank_id=place.account.bank,
            )


# The decision


async def _decide(
    run: RunContext, case: Case, taken: list[Transfer], trail: Trail
) -> Judgement | None:
    places = {place.account.account_id: place for place in trail.places}
    reported = next((transfer for transfer in taken if transfer.to_account in places), taken[0])
    first = places.get(reported.to_account)
    if first is None:
        return None  # taken out as cash at once
    now = run.clock.now()
    claim = await _claim(case.id, sum(transfer.amount for transfer in taken))
    signs = [
        *signs_of_claim(claim, await _earlier_payments(run, reported)),
        *signs_of_account(first, now),
    ]
    has_statement = claim.has_statement or await _no_answer(case)
    judgement = judge(signs, has_statement)
    alike = features(judgement, claim.story, first.account, now)
    correction = await _find_correction(case.id, alike)
    if correction:
        signs.append(sign_of_correction(correction.bank_id, correction.right_answer))
        judgement = judge(signs, has_statement)
    left = sum(place.remaining for place in trail.places)
    await _save_decision(run, case, judgement, claim, first, left, correction)
    return judgement


async def _find_correction(case_id: uuid.UUID, alike: dict[str, Any]) -> Correction | None:
    """What an officer of a bank in this case said about a similar decision."""
    async with new_session() as db:
        banks = list(await db.scalars(select(CaseBank.bank_id).where(CaseBank.case_id == case_id)))
        return next(iter(await find_corrections(db, banks, alike)), None)


async def _claim(case_id: uuid.UUID, stolen: int) -> Claim:
    async with new_session() as db:
        steps = await db.execute(
            select(CaseStep.kind, CaseStep.detail)
            .where(CaseStep.case_id == case_id, CaseStep.kind.in_(("MESSAGE", "ANSWER")))
            .order_by(CaseStep.id)
        )
        said = list(steps)
    first = next(detail["understood"] for kind, detail in said if kind == "MESSAGE")
    later = [
        detail["understood"]
        for kind, detail in said
        if kind == "ANSWER" and detail.get("info") == "HOW_IT_HAPPENED" and detail["understood"]
    ]
    amount = (await everything_said(case_id)).amount_taka
    return Claim(
        story=later[-1]["story"] if later else first["story"],
        has_statement=bool(later),
        contradicts_itself=bool(later) and later[-1]["contradicts_itself"],
        agrees_with_record=bool(amount) and abs(amount - stolen) <= stolen * MOST_DIFFERENCE,
    )


async def _no_answer(case: Case) -> bool:
    """The caller had their chance. Waiting longer would bring nothing."""
    asked = await actions_of(case.id, "ASK_CALLER", statuses=("DONE", "FAILED"))
    return any(
        action.request["info"] == "HOW_IT_HAPPENED"
        and (action.status == "FAILED" or action.result["status"] == "NONE")
        for action in asked
    )


async def _earlier_payments(run: RunContext, reported: Transfer) -> int | None:
    """From the caller to the receiver. None if the records don't say."""
    try:
        found = await run.city.transfers(reported.from_account, until=reported.at)
    except CityError:
        return None
    this = next((transfer for transfer in found if transfer.ref == reported.ref), None)
    if this is None or this.other is None:
        # A bank that isn't connected says only whether they dealt before, not how often.
        # Once is no sign for a theft, and none against it.
        return {True: 1, False: 0}.get(this.dealt_before) if this else None
    return sum(
        transfer.dir == "OUT"
        and transfer.other == reported.to_account
        and transfer.ref != reported.ref
        for transfer in found
    )


async def _save_decision(
    run: RunContext,
    case: Case,
    judgement: Judgement,
    claim: Claim,
    first: Place,
    left: int,
    correction: Correction | None,
) -> None:
    account_id = first.account.account_id
    title = {
        "FREEZE": f"Freeze the stolen money, starting at {account_id}",
        "WAIT": f"Wait for the caller's statement before freezing {account_id}",
        "NO_FREEZE": f"Do not freeze {account_id}",
    }[judgement.decision]
    if judgement.decision == "FREEZE" and left < LEAST_WORTH_FREEZING:
        title = "This looks like a theft, but nothing is left to freeze"
    async with new_session.begin() as db:
        last = await db.scalar(
            select(CaseStep)
            .where(CaseStep.case_id == case.id, CaseStep.kind == "DECISION")
            .order_by(CaseStep.id.desc())
            .limit(1)
        )
        if last and (last.title, last.reason) == (title, judgement.reason):
            return
        doubts = []
        if judgement.confidence == "LOW" and judgement.decision != "WAIT":
            doubts.append("The signs point both ways.")
        if first.account.view == "LIMITED":
            doubts.append("This bank doesn't show the owner, the phone or the balance.")
        step_id = await add_step(
            db,
            case.id,
            "DECISION",
            title,
            city_at=run.clock.now(),
            reason=judgement.reason,
            uncertainty=" ".join(doubts) or None,
            features=features(judgement, claim.story, first.account, run.clock.now()),
            detail={"decision": judgement.decision, "points": judgement.points},
            evidence_ids=[*first.arrivals, account_id],
        )
        if correction:
            points = sign_of_correction(correction.bank_id, correction.right_answer).points
            effect = f"It changed the total by {points:+} points. We decided: {title}."
            await save_correction_use(db, correction.id, step_id, effect)
        await db.execute(
            update(Case).where(Case.id == case.id).values(confidence=judgement.confidence)
        )


# Freezes


async def _freeze(run: RunContext, case: Case, place: Place) -> None:
    account, now = place.account, run.clock.now()
    held = await held_on(case.id, account.account_id)
    if held.is_waiting or now + FREEZING_TAKES > run.clock.ends_at or _gives_up(held):
        return
    if await find_released(run, account.account_id):
        return
    amount = place.remaining - held.amount
    if account.balance is not None:
        frozen = sum(f.amount for f in account.freezes if f.status in ("STARTING", "ACTIVE"))
        amount = min(amount, account.balance - frozen)
    if amount < LEAST_WORTH_FREEZING:
        return
    plans = await plan_freeze(run.run_id, case.id, account.account_id, amount, now)
    plan = next((plan for plan in plans if plan.is_ready), None)
    if plan is None and any(plan.missing == ["APPROVAL"] for plan in plans):
        plan = await _get_approval(run, case, account, amount, plans)
    await _ask_for_evidence(run, case, plans if plan is None or plan.kind == "TEMPORARY" else [])
    if plan is None:
        return  # something is missing, or this bank offers no way
    await _request_freeze(
        run,
        case,
        plan,
        account_id=account.account_id,
        bank_id=account.bank,
        amount=plan.amounts[0],  # the next one follows when this one is accepted
        title=f"We ask {account.bank} to freeze {taka(plan.amounts[0])} on {account.account_id}",
        reason=f"{taka(place.remaining)} of the stolen money is still there.",
    )


async def _ask_for_evidence(run: RunContext, case: Case, plans: Sequence[Plan]) -> None:
    missing = {kind for plan in plans for kind in plan.missing}
    if "POLICE_REPORT" in missing:
        await ask(run, case, "POLICE_REPORT", "We ask the caller for the police report")
    if "STATEMENT" in missing and await _no_answer(case):
        # Every answer is a statement, also to another question.
        await ask(run, case, "AMOUNT_AND_TIME", "We ask the caller how much it was, and when")


async def _request_freeze(
    run: RunContext,
    case: Case,
    plan: FreezePlan,
    *,
    account_id: str,
    bank_id: str,
    amount: int,
    title: str,
    reason: str,
) -> None:
    fields = {
        "account_id": account_id,
        "amount": amount,
        "basis": plan.basis,
        "evidence": plan.evidence,
    }
    if plan.channel:
        fields["channel"] = plan.channel
    await start(
        run,
        case,
        "REQUEST_FREEZE",
        fields,
        title,
        bank_id=bank_id,
        reason=reason,
        document_ids=[plan.basis],
        evidence_ids=plan.evidence,
        detail={"lasts_minutes": plan.lasts_minutes},
    )


def _gives_up(held: Held) -> bool:
    return len(held.refusals) >= MOST_TRIES or bool(FINAL_REFUSALS & set(held.refusals))


async def _ask_for_approval(
    run: RunContext, case: Case, account_id: str, bank_id: str, amount: int, plan: Plan
) -> str | None:
    """Asks once. Returns what became of an earlier question, or None if this was the first."""
    asked = [
        action
        for action in await actions_of(case.id, "ESCALATE")
        if action.request["account_id"] == account_id
    ]
    if asked:
        return asked[-1].status
    await start(
        run,
        case,
        "ESCALATE",
        {"account_id": account_id, "amount": amount, "evidence": plan.evidence},
        f"We ask for approval to freeze {taka(amount)} on {account_id}",
        bank_id=bank_id,
        reason=f"{plan.basis} wants an approval for this amount.",
        document_ids=[plan.basis],
    )
    return None


async def _get_approval(
    run: RunContext, case: Case, account: Account, amount: int, plans: list[FreezePlan]
) -> FreezePlan | None:
    """Asks for it once. After a refusal, we freeze what the bank allows without it."""
    plan = next(plan for plan in plans if plan.missing == ["APPROVAL"])
    status = await _ask_for_approval(run, case, account.account_id, account.bank, amount, plan)
    if status != "FAILED":
        return None
    now = run.clock.now()
    rules = await rules_of(run.run_id, account.bank, now)
    limits = [
        need.above
        for rule in (rules.freezes if rules else [])
        if rule.basis == plan.basis
        for need in rule.needs
        if need.evidence == "APPROVAL" and 0 < need.above < amount
    ]
    if not limits:
        return None
    smaller = await plan_freeze(run.run_id, case.id, account.account_id, min(limits), now)
    return next((plan for plan in smaller if plan.is_ready), None)


async def held_on(case_id: uuid.UUID, account_id: str) -> Held:
    requests = [
        action
        for action in await actions_of(case_id, "REQUEST_FREEZE")
        if action.request["account_id"] == account_id
    ]
    async with new_session() as db:
        freezes = list(
            await db.scalars(
                select(Freeze).where(Freeze.case_id == case_id, Freeze.account_id == account_id)
            )
        )
    return Held(
        amount=sum(
            freeze.amount
            for freeze in freezes
            if freeze.status in ("STARTING", "ACTIVE", "UNDER_REVIEW")
        ),
        refusals=[action.reason or "" for action in requests if action.status == "FAILED"],
        is_waiting=any(action.status in OPEN for action in requests),
    )


async def keep_freezes(run: RunContext, case: Case) -> None:
    """Confirms freezes that would end, or renews them while something is missing."""
    async with new_session() as db:
        freezes = await db.scalars(
            select(Freeze).where(
                Freeze.case_id == case.id,
                Freeze.status.in_(("STARTING", "ACTIVE", "UNDER_REVIEW")),
                or_(Freeze.kind == "TEMPORARY", Freeze.status == "UNDER_REVIEW"),
            )
        )
        would_end = list(freezes)
    for freeze in would_end:
        await _make_it_last(run, case, freeze)


async def confirm_again(run: RunContext, case: Case) -> None:
    """For a closed case. The bank accepts actions while one of its freezes is under review."""
    await read_answers(run, case.id)
    reported = await reported_transfer(run, case.id)
    if reported:
        await check_police_reports(case.id, [reported, *await _saved_parts(run, case.id)])
    await keep_freezes(run, case)


async def _make_it_last(run: RunContext, case: Case, freeze: Freeze) -> None:
    now = run.clock.now()
    tries = [
        action.request
        for action in await actions_of(case.id, "CONFIRM_FREEZE")
        if action.request["freeze_id"] == freeze.freeze_id
    ]
    if await actions_of(case.id, "CONFIRM_FREEZE", statuses=OPEN):
        return
    plans = await plan_confirmation(
        run.run_id, case.id, freeze.account_id, freeze.amount, freeze.basis or "", now
    )
    plan = next((plan for plan in plans if plan.is_ready), None)
    # The same again would be refused again.
    sent = [(request["basis"], request["evidence"]) for request in tries]
    if plan and (plan.basis, plan.evidence) not in sent:
        await start(
            run,
            case,
            "CONFIRM_FREEZE",
            {"freeze_id": freeze.freeze_id, "basis": plan.basis, "evidence": plan.evidence},
            f"We ask {freeze.bank_id} to make the freeze {freeze.freeze_id} last",
            bank_id=freeze.bank_id,
            document_ids=[plan.basis],
            evidence_ids=plan.evidence,
        )
        return
    await _ask_for_evidence(run, case, plans if plan is None else [])
    needs_approval = next((plan for plan in plans if plan.missing == ["APPROVAL"]), None)
    if plan is None and needs_approval:
        await _ask_for_approval(
            run, case, freeze.account_id, freeze.bank_id, freeze.amount, needs_approval
        )
    if freeze.expires_at and freeze.expires_at - now <= RENEW_BEFORE_THE_END:
        await _renew(run, case, freeze)


async def _renew(run: RunContext, case: Case, freeze: Freeze) -> None:
    now = run.clock.now()
    held = await held_on(case.id, freeze.account_id)
    if held.is_waiting or now + FREEZING_TAKES > run.clock.ends_at:
        return
    plans = await plan_freeze(run.run_id, case.id, freeze.account_id, freeze.amount, now)
    plan = next((p for p in plans if p.is_ready and p.basis == freeze.basis), None)
    if plan is None:
        return
    await _request_freeze(
        run,
        case,
        plan,
        account_id=freeze.account_id,
        bank_id=freeze.bank_id,
        amount=freeze.amount,
        title=f"We ask {freeze.bank_id} to renew the freeze {freeze.freeze_id}",
        reason="It ends soon, and what we need to make it last is still missing.",
    )


async def has_open_freeze_work(case_id: uuid.UUID) -> bool:
    return bool(await actions_of(case_id, *FREEZE_ACTIONS, statuses=OPEN))
