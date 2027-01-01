"""Works on a theft: asks, follows the money, decides, freezes, and makes freezes last."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from app.city.errors import CityError
from app.city.models import Account, Transfer
from app.db.models import (
    Action,
    Case,
    CaseBank,
    CaseLink,
    CaseStep,
    CaseTransfer,
    Correction,
    Evidence,
    Freeze,
    Message,
)
from app.db.session import new_session
from app.documents.freeze_check import (
    FreezePlan,
    Plan,
    plan_confirmation,
    plan_freeze,
    plan_release,
)
from app.documents.freeze_rules import rules_of
from app.engine.actions import FREEZING_TAKES, NOT_SENT, OPEN, actions_of, ask, start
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
    ENOUGH,
    TOO_LITTLE,
    Claim,
    Judgement,
    features,
    honest_signs,
    judge,
    sign_of_correction,
    signs_of_account,
    signs_of_claim,
    what_speaks_for_it,
    why_spared,
)
from app.engine.learning import find_correction, note_use
from app.engine.tracing import CASH, UNKNOWN, Place, Trail, trace
from app.engine.transfers import MOST_DIFFERENCE, REPORTED, find_transfer, taken_with_it
from app.engine.understanding import TRICKED
from app.engine.words import in_words, taka
from app.records.steps import add_step

FREEZE_ACTIONS = ("REQUEST_FREEZE", "CONFIRM_FREEZE", "RELEASE_FREEZE", "ESCALATE")
HOLDING = ("STARTING", "ACTIVE", "UNDER_REVIEW")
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
# The rest is for slow answers, such as a new rule that is still being read.
RENEW_BEFORE_THE_END = timedelta(minutes=23)
WATCH_MINUTES = 30
MOST_TRIES = 3  # for one account, when its bank refuses
# The bank will say the same again, whatever we send.
FINAL_REFUSALS = {"DUPLICATE_REQUEST"}
# The document doesn't allow what we read in it, so another one has to.
USELESS_BASIS = {"BASIS_INVALID", "OVER_LIMIT"}


@dataclass(frozen=True)
class Held:
    """Our freezes and open requests on one account, in this case."""

    amount: int
    refused: list[Action]
    is_waiting: bool

    @property
    def refusals(self) -> list[str]:
        """Without those that only mean that the money has moved on."""
        reasons = [action.reason or "" for action in self.refused]
        return [reason for reason in reasons if reason != "INSUFFICIENT_BALANCE"]


async def work_on_theft(run: RunContext, case: Case) -> bool:
    """True when nothing more can change, so that the case can be closed."""
    # Always: some banks need the statement, and a lie often shows here.
    await ask(run, case, "HOW_IT_HAPPENED", "We ask the caller how it happened")
    await read_answers(run, case.id)
    reported = await reported_transfer(run, case.id) or await _find_missing_transfer(run, case)
    if reported is None:
        await close_if_known(run, case)
        return False
    if await close_if_followed(run, case, reported.ref):
        return False
    await check_police_reports(case.id, reported)
    more = await _rest_of_the_theft(run, case, reported)
    now = run.clock.now()

    def spared(place: Place) -> str | None:
        """The reported account is judged itself, with everything the caller says."""
        is_reported = place.account.account_id == reported.to_account
        return None if is_reported else why_spared(place, now)

    try:
        trail = await trace(
            run, case, reported, lambda place: bool(spared(place) or honest_signs(place, now)), more
        )
    except CityError:
        # A temporary freeze at another bank must not end because this one is down.
        last = await _last_decision(case.id)
        if last and last.detail["decision"] == "FREEZE":
            await keep_freezes(run, case)
        raise
    await _save_trail(run, case, trail)
    for account_id in trail.unreachable:
        title = f"We can't look at {account_id} now"
        await _note(run, case, title, "Its bank doesn't answer. We try again in a moment.")
        run.look_again(case.id, run.clock.seconds_per_minute)
    taken = reported.amount + sum(transfer.amount for transfer in more)
    judgement = await _decide(run, case, reported, trail, taken)
    if judgement and judgement.decision != "NO_FREEZE":
        await _watch(run, case, trail)
    if judgement and judgement.decision == "FREEZE":
        for place in trail.places:
            if reason := spared(place):
                title = f"We leave the money on {place.account.account_id} alone"
                await _note(run, case, title, reason)
            else:
                why = ""
                if place.account.account_id != reported.to_account:
                    why = f" The caller didn't name this account. {what_speaks_for_it(place, now)}"
                await _freeze(run, case, place, why)
    if judgement is None or judgement.decision != "NO_FREEZE":
        await keep_freezes(run, case)  # otherwise a temporary freeze ends by itself
    elif judgement.points <= TOO_LITTLE:
        await _release_ours(run, case, judgement)
    return not trail.unreachable and await _is_settled(case, judgement, trail)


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
    cash = sum(part for transfer, part in trail.transfers.values() if transfer.to_account == CASH)
    stolen = case.stolen_amount or 0
    if lasting >= stolen:
        return True
    # Before money is given up: the answer may change what we know, and another victim of the
    # same account may have written at the same moment. Then part of the cash was theirs.
    is_asking = bool(await actions_of(case.id, "ASK_CALLER", statuses=OPEN))
    return lasting + cash >= stolen and not is_asking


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
        case.stolen_amount = found.transfer.amount
        case.summary = (
            f"A customer of {message.bank_id} reports a theft of {taka(found.transfer.amount)}."
        )
        await db.execute(
            update(Case)
            .where(Case.id == case.id)
            .values(stolen_amount=case.stolen_amount, summary=case.summary)
        )
    return found.transfer


async def _rest_of_the_theft(run: RunContext, case: Case, reported: Transfer) -> list[Transfer]:
    """Other payments that belong to it. Then all of them together are what was stolen."""
    try:
        said = (await everything_said(case.id)).amount_taka
        more = await taken_with_it(run, reported, said)
    except CityError:
        return []  # the reported payment alone is enough to go on
    followed = await _reported_before(run, case)
    more = [transfer for transfer in more if transfer.ref not in followed]
    total = reported.amount + sum(transfer.amount for transfer in more)
    if more and case.stolen_amount != total:
        case.stolen_amount = total
        case.summary = (
            f"A customer of {reported.from_bank} reports a theft of {taka(total)}, "
            f"taken in {len(more) + 1} payments."
        )
        async with new_session.begin() as db:
            await db.execute(
                update(Case)
                .where(Case.id == case.id)
                .values(stolen_amount=total, summary=case.summary)
            )
        names = ", ".join(transfer.ref for transfer in more)
        reason = (
            f"They left {reported.from_account} within minutes of {reported.ref}, to people it "
            f"never paid before. Together they make {taka(total)}."
        )
        await _note(run, case, f"The theft was more than one payment: also {names}", reason)
    return more


async def _reported_before(run: RunContext, case: Case) -> set[str]:
    """The payments of earlier cases. They freeze that money, so we don't do it again."""
    async with new_session() as db:
        refs = await db.scalars(
            select(Evidence.evidence_id)
            .join(Case, Case.id == Evidence.case_id)
            .where(
                Case.run_id == run.run_id,
                Case.opened_at < case.opened_at,
                Evidence.info == REPORTED,
            )
        )
        return set(refs)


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
                if ref in trail.also_taken:
                    to = "also went"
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
                reason=f"Money that was reported in both cases reached {account_id}.",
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
    run: RunContext, case: Case, reported: Transfer, trail: Trail, taken: int
) -> Judgement | None:
    first = next((p for p in trail.places if p.account.account_id == reported.to_account), None)
    if first is None:
        title = "There is no account to freeze"
        await _note(run, case, title, "The money was taken out as cash at once.")
        return None
    now = run.clock.now()
    claim = await _claim(case.id, reported, taken)
    signs = [
        *signs_of_claim(claim, await _earlier_payments(run, reported)),
        *signs_of_account(first, now),
    ]
    has_statement = claim.has_statement or await _no_answer(case)
    judgement = judge(signs, has_statement)
    alike = features(judgement, claim.story, first.account, now)
    correction = await find_correction(case.id, alike)
    if correction:
        signs.append(sign_of_correction(correction.bank_id, correction.right_answer))
        judgement = judge(signs, has_statement)
    if judgement.points == ENOUGH - 1 and not claim.agrees_with_record:
        await ask(run, case, "AMOUNT_AND_TIME", "We ask the caller how much it was, and when")
    left = sum(place.remaining for place in trail.places)
    await _save_decision(run, case, judgement, claim, first, left, correction)
    return judgement


async def _claim(case_id: uuid.UUID, reported: Transfer, taken: int) -> Claim:
    async with new_session() as db:
        steps = await db.execute(
            select(CaseStep.kind, CaseStep.detail)
            .where(CaseStep.case_id == case_id, CaseStep.kind.in_(("MESSAGE", "ANSWER")))
            .order_by(CaseStep.id)
        )
        said = list(steps)
        accounts = await db.scalars(
            select(Message.customer_accounts).where(Message.case_id == case_id)
        )
        is_about_own_money = any(reported.from_account in own for own in accounts)
    messages = [detail["understood"] for kind, detail in said if kind == "MESSAGE"]
    # Several people may write about one theft. The one who was there knows more.
    first = next((claims for claims in messages if claims["story"] in TRICKED), messages[0])
    later = [
        detail["understood"]
        for kind, detail in said
        if kind == "ANSWER" and detail.get("info") == "HOW_IT_HAPPENED" and detail["understood"]
    ]
    is_clear = bool(later) and later[-1]["story"] != "UNCLEAR"
    amount = (await everything_said(case_id)).amount_taka
    return Claim(
        story=later[-1]["story"] if is_clear else first["story"],
        has_statement=bool(later),
        statement_is_clear=is_clear,
        contradicts_itself=bool(later) and later[-1]["contradicts_itself"],
        agrees_with_record=bool(amount) and abs(amount - taken) <= taken * MOST_DIFFERENCE,
        is_about_own_money=is_about_own_money,
    )


async def _no_answer(case: Case) -> bool:
    """The caller had their chance. Waiting longer would bring nothing."""
    asked = await actions_of(case.id, "ASK_CALLER", statuses=("DONE", "FAILED"))
    return any(
        action.request["info"] == "HOW_IT_HAPPENED"
        and (action.status == "FAILED" or action.result["status"] == "NONE")
        for action in asked
    )


async def _answers_later(case: Case) -> bool:
    asked = await actions_of(case.id, "ASK_CALLER", statuses=("DONE",))
    return any(
        action.request["info"] == "HOW_IT_HAPPENED" and action.result["status"] == "LATER"
        for action in asked
    )


async def _earlier_payments(run: RunContext, reported: Transfer) -> int | None:
    """From the caller to the receiver. None if the records don't say."""
    try:
        found = await run.city.transfers(reported.from_account, until=reported.at)
    except CityError:
        return None
    this = next((transfer for transfer in found if transfer.ref == reported.ref), None)
    if this and this.dealt_before is not None:  # all that a bank outside tells us
        return 1 if this.dealt_before else 0
    earlier = [t for t in found if t.dir == "OUT" and t.ref != reported.ref]
    if earlier and all(transfer.other is None for transfer in earlier):
        return None
    return sum(transfer.other == reported.to_account for transfer in earlier)


async def _last_decision(case_id: uuid.UUID) -> CaseStep | None:
    async with new_session() as db:
        return await db.scalar(
            select(CaseStep)
            .where(CaseStep.case_id == case_id, CaseStep.kind == "DECISION")
            .order_by(CaseStep.id.desc())
            .limit(1)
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
        last = await _last_decision(case.id)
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
            await note_use(db, correction, step_id, title)
        await db.execute(
            update(Case).where(Case.id == case.id).values(confidence=judgement.confidence)
        )


# Freezes


async def _freeze(run: RunContext, case: Case, place: Place, why: str) -> None:
    account, now = place.account, run.clock.now()
    held = await held_on(case.id, account.account_id)
    if held.is_waiting or now + FREEZING_TAKES > run.clock.ends_at:
        return
    if _gives_up(held):
        title = f"We stop asking {account.bank} to freeze {account.account_id}"
        reason = f"It refused {len(held.refusals)} times. The last reason: "
        await _note(run, case, title, f"{reason}{in_words(held.refusals[-1])}.")
        return
    if await find_released(run, account.account_id, max(a.at for a in place.arrivals.values())):
        title = f"We don't freeze {account.account_id} again"
        await _note(run, case, title, "This money was released with good reason.")
        return
    amount = place.remaining - held.amount
    if account.balance is not None:
        frozen = sum(f.amount for f in account.freezes if f.status in HOLDING)
        amount = min(amount, account.balance - frozen)
    if amount < LEAST_WORTH_FREEZING:
        return
    plans = await plan_freeze(run.run_id, case.id, account.account_id, amount, now)
    plans = _not_refused_before(plans, held)
    if "POLICE_REPORT_REQUIRED" in held.refusals:
        await ask(run, case, "POLICE_REPORT", "We ask the caller for the police report")
    plan = next((plan for plan in plans if plan.is_ready), None)
    if plan is None and any(plan.missing == ["APPROVAL"] for plan in plans):
        plan = await _get_approval(run, case, account, amount, plans)
    await _ask_for_evidence(run, case, plans if plan is None or plan.kind == "TEMPORARY" else [])
    if plan is None:
        await _note_what_is_missing(run, case, account, plans)
        return
    for part in plan.amounts:  # several only where the bank takes separate requests
        await _request_freeze(
            run,
            case,
            plan,
            account_id=account.account_id,
            bank_id=account.bank,
            amount=part,
            title=f"We ask {account.bank} to freeze {taka(part)} on {account.account_id}",
            reason=f"{taka(place.remaining)} of the stolen money is still there.{why}",
        )


def _not_refused_before(plans: list[FreezePlan], held: Held) -> list[FreezePlan]:
    """The same request again would get the same answer."""
    useless = {a.request["basis"] for a in held.refused if a.reason in USELESS_BASIS}
    refused = [_essence(action.request) for action in held.refused]
    if held.refused and held.refused[-1].reason == "WRONG_CHANNEL":
        other = None if held.refused[-1].request.get("channel") else "NIGHT"
        plans = [replace(plan, channel=other) for plan in plans]
    return [
        plan
        for plan in plans
        if plan.basis not in useless
        and (
            not plan.is_ready
            or _essence(
                {
                    "basis": plan.basis,
                    "amount": plan.amounts[0],
                    "evidence": plan.evidence,
                    "channel": plan.channel,
                }
            )
            not in refused
        )
    ]


def _essence(request: Mapping[str, Any]) -> tuple:
    evidence = tuple(sorted(request["evidence"]))
    return request["basis"], request["amount"], evidence, request.get("channel")


async def _note_what_is_missing(
    run: RunContext, case: Case, account: Account, plans: Sequence[FreezePlan]
) -> None:
    reason, documents = f"No document of {account.bank} that we can read allows it.", []
    if plans:
        missing = ", ".join(map(in_words, plans[0].missing)) or "something we don't know"
        reason, documents = f"{plans[0].basis} also asks for: {missing}.", [plans[0].basis]
    title = f"We can't freeze the money on {account.account_id} yet"
    await _note(run, case, title, reason, documents)


async def _note(
    run: RunContext, case: Case, title: str, reason: str, document_ids: Sequence[str] = ()
) -> None:
    """Why we did nothing. Once, although we look again every few minutes."""
    async with new_session.begin() as db:
        known = await db.scalar(
            select(CaseStep.id)
            .where(CaseStep.case_id == case.id, CaseStep.title == title, CaseStep.reason == reason)
            .limit(1)
        )
        if known is None:
            await add_step(
                db,
                case.id,
                "LOOKUP",
                title,
                city_at=run.clock.now(),
                reason=reason,
                document_ids=document_ids,
            )


async def _release_ours(run: RunContext, case: Case, judgement: Judgement) -> None:
    """We were wrong. Every minute of a wrong freeze harms somebody."""
    async with new_session() as db:
        freezes = list(
            await db.scalars(
                select(Freeze).where(
                    Freeze.case_id == case.id, Freeze.status.in_(("ACTIVE", "UNDER_REVIEW"))
                )
            )
        )
    asked = {action.request["freeze_id"] for action in await actions_of(case.id, "RELEASE_FREEZE")}
    for freeze in freezes:
        if freeze.freeze_id in asked:
            continue
        plan = await plan_release(
            run.run_id, case.id, freeze.account_id, freeze.amount, run.clock.now()
        )
        if plan is None or not plan.is_ready:
            missing = ", ".join(map(in_words, plan.missing)) if plan else "a rule for releases"
            title = f"We can't release the freeze {freeze.freeze_id} yet"
            await _note(run, case, title, f"{freeze.bank_id} also asks for: {missing}.")
            continue
        await start(
            run,
            case,
            "RELEASE_FREEZE",
            {
                "freeze_id": freeze.freeze_id,
                "reason": judgement.reason[:500],
                "evidence": plan.evidence,
            },
            f"We ask {freeze.bank_id} to release the freeze {freeze.freeze_id}",
            bank_id=freeze.bank_id,
            reason="With what we know now, this is no theft. The freeze was a mistake.",
            document_ids=[plan.basis],
            evidence_ids=plan.evidence,
        )


async def _ask_for_evidence(run: RunContext, case: Case, plans: Sequence[Plan]) -> None:
    missing = {kind for plan in plans for kind in plan.missing}
    if "POLICE_REPORT" in missing:
        await ask(run, case, "POLICE_REPORT", "We ask the caller for the police report")
    if "STATEMENT" in missing and (await _no_answer(case) or await _answers_later(case)):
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
        amount=sum(freeze.amount for freeze in freezes if freeze.status in HOLDING),
        refused=[
            action for action in requests if action.status == "FAILED" and action.reason != NOT_SENT
        ],
        is_waiting=any(action.status in OPEN for action in requests),
    )


async def keep_freezes(run: RunContext, case: Case) -> None:
    """Confirms freezes that would end, or renews them while something is missing."""
    async with new_session() as db:
        freezes = await db.scalars(
            select(Freeze)
            .where(
                Freeze.case_id == case.id,
                Freeze.status.in_(("STARTING", "ACTIVE", "UNDER_REVIEW")),
                or_(Freeze.kind == "TEMPORARY", Freeze.status == "UNDER_REVIEW"),
            )
            # The first one to end comes first, because a new rule may still have to be read.
            .order_by(Freeze.expires_at.nulls_last())
        )
        would_end = list(freezes)
    for freeze in would_end:
        await _make_it_last(run, case, freeze)


async def confirm_again(run: RunContext, case: Case) -> None:
    """For a closed case. The bank accepts actions while one of its freezes is under review."""
    await read_answers(run, case.id)
    reported = await reported_transfer(run, case.id)
    if reported:
        await check_police_reports(case.id, reported)
    await keep_freezes(run, case)


async def _make_it_last(run: RunContext, case: Case, freeze: Freeze) -> None:
    now = run.clock.now()
    tries = [
        action.request
        for action in await actions_of(case.id, "CONFIRM_FREEZE")
        if action.request["freeze_id"] == freeze.freeze_id and action.reason != NOT_SENT
    ]
    if await actions_of(case.id, "CONFIRM_FREEZE", statuses=OPEN):
        return
    plans = await plan_confirmation(
        run.run_id, case.id, freeze.account_id, freeze.amount, freeze.basis or "", now
    )
    # The same again would be refused again.
    sent = [(request["basis"], request["evidence"]) for request in tries]
    ready = [plan for plan in plans if plan.is_ready]
    plan = next(iter(ready), None)
    new = next((plan for plan in ready if (plan.basis, plan.evidence) not in sent), None)
    if new:
        plan = new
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
    # When the rule has changed, its old document is gone.
    has_new_rule = freeze.status == "UNDER_REVIEW"
    plan = next(
        (
            plan
            for plan in plans
            if plan.is_ready
            and (plan.basis == freeze.basis or (has_new_rule and plan.kind == "TEMPORARY"))
        ),
        None,
    )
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
