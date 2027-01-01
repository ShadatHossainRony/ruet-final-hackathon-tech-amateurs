"""Works on a theft: asks, follows the money, decides, freezes, and makes freezes last."""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from app.city.errors import CityError
from app.city.models import Transfer
from app.db.models import (
    Case,
    CaseBank,
    CaseLink,
    CaseStep,
    CaseTransfer,
    Evidence,
    Freeze,
)
from app.db.session import new_session
from app.engine.actions import OPEN, actions_of, start
from app.engine.answers import read_statements
from app.engine.context import RunContext
from app.engine.judgement import (
    Claim,
    Judgement,
    features,
    honest_signs,
    judge,
    signs_of_account,
    signs_of_claim,
)
from app.engine.rulebook import FreezeRule, Rulebook, rulebook
from app.engine.tracing import CASH, UNKNOWN, Place, Trail, trace
from app.engine.transfers import MOST_DIFFERENCE, REPORTED
from app.engine.words import taka
from app.records.steps import add_step

FREEZE_ACTIONS = ("REQUEST_FREEZE", "CONFIRM_FREEZE", "ESCALATE")
LEAST_WORTH_FREEZING = 100
RENEW_BEFORE_THE_END = timedelta(minutes=10)
WATCH_MINUTES = 30
MOST_TRIES = 3  # for one account, when its bank refuses
FREEZING_TAKES = timedelta(minutes=6)
# The bank will say the same again, whatever we send.
FINAL_REFUSALS = {"DUPLICATE_REQUEST"}


@dataclass(frozen=True)
class Held:
    """Our freezes and open requests on one account, in this case."""

    amount: int
    requests: int
    refusals: list[str]
    is_waiting: bool


async def work_on_theft(run: RunContext, case: Case) -> bool:
    """True when nothing more can change, so that the case can be closed."""
    await _ask_how_it_happened(run, case)
    await read_statements(run, case.id)
    reported = await reported_transfer(run, case.id)
    if reported is None:
        return False
    now = run.clock.now()
    trail = await trace(run, case, reported, lambda place: bool(honest_signs(place, now)))
    await _save_trail(run, case, trail)
    judgement = await _decide(run, case, reported, trail)
    if judgement and judgement.decision != "NO_FREEZE":
        await _watch(run, case, trail)
    if judgement and judgement.decision == "FREEZE":
        for place in trail.places:
            if not honest_signs(place, now):
                await _freeze(run, case, place)
    await keep_freezes(run, case)
    return await _is_settled(case, judgement, trail)


async def _is_settled(case: Case, judgement: Judgement | None, trail: Trail) -> bool:
    """All of it is frozen for good, or all of it left as cash."""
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
    if freezes:
        lasting = sum(f.amount for f in freezes if f.kind == "PERMANENT" and f.status == "ACTIVE")
        return lasting >= (case.stolen_amount or 0)
    cash = sum(
        stolen for transfer, stolen in trail.transfers.values() if transfer.to_account == CASH
    )
    return cash >= (case.stolen_amount or 0)


async def reported_transfer(run: RunContext, case_id: uuid.UUID) -> Transfer | None:
    async with new_session() as db:
        ref = await db.scalar(
            select(Evidence.evidence_id).where(
                Evidence.case_id == case_id, Evidence.info == REPORTED
            )
        )
    return await run.city.transfer(ref) if ref else None


async def _ask_how_it_happened(run: RunContext, case: Case) -> None:
    """Always: some banks need the statement, and a lie often shows here."""
    asked = await actions_of(case.id, "ASK_CALLER")
    if not any(action.request["info"] == "HOW_IT_HAPPENED" for action in asked):
        await start(
            run,
            case,
            "ASK_CALLER",
            {"info": "HOW_IT_HAPPENED"},
            "We ask the caller how it happened",
            kind="QUESTION",
        )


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
    run: RunContext, case: Case, reported: Transfer, trail: Trail
) -> Judgement | None:
    first = next((p for p in trail.places if p.account.account_id == reported.to_account), None)
    if first is None:
        return None  # taken out as cash at once
    now = run.clock.now()
    claim = await _claim(case.id, reported)
    signs = [
        *signs_of_claim(claim, await _earlier_payments(run, reported)),
        *signs_of_account(first, now),
    ]
    judgement = judge(signs, has_statement=claim.told_later is not None or await _no_answer(case))
    left = sum(place.remaining for place in trail.places)
    await _save_decision(run, case, judgement, claim, first, left)
    return judgement


async def _claim(case_id: uuid.UUID, reported: Transfer) -> Claim:
    async with new_session() as db:
        steps = await db.execute(
            select(CaseStep.kind, CaseStep.detail)
            .where(CaseStep.case_id == case_id, CaseStep.kind.in_(("MESSAGE", "ANSWER")))
            .order_by(CaseStep.id)
        )
        understood = [(kind, detail.get("understood")) for kind, detail in steps]
    first = next(claims for kind, claims in understood if kind == "MESSAGE")
    later = [claims for kind, claims in understood if kind == "ANSWER" and claims]
    amount = first["amount_taka"]
    return Claim(
        story=first["story"],
        told_later=later[-1]["story"] if later else None,
        agrees_with_record=bool(amount)
        and abs(amount - reported.amount) <= reported.amount * MOST_DIFFERENCE,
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
    return sum(
        transfer.dir == "OUT"
        and transfer.other == reported.to_account
        and transfer.ref != reported.ref
        for transfer in found
    )


async def _save_decision(
    run: RunContext, case: Case, judgement: Judgement, claim: Claim, first: Place, left: int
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
        await add_step(
            db,
            case.id,
            "DECISION",
            title,
            city_at=run.clock.now(),
            reason=judgement.reason,
            uncertainty=" ".join(doubts) or None,
            features=features(
                judgement, claim.told_later or claim.story, first.account, run.clock.now()
            ),
            detail={"decision": judgement.decision, "points": judgement.points},
            evidence_ids=[*first.arrivals, account_id],
        )
        await db.execute(
            update(Case).where(Case.id == case.id).values(confidence=judgement.confidence)
        )


# Freezes


async def _freeze(run: RunContext, case: Case, place: Place) -> None:
    account, now = place.account, run.clock.now()
    held = await held_on(case.id, account.account_id)
    if held.is_waiting or now + FREEZING_TAKES > run.clock.ends_at:
        return
    amount = place.remaining - held.amount
    if account.balance is not None:
        frozen = sum(f.amount for f in account.freezes if f.status in ("STARTING", "ACTIVE"))
        amount = min(amount, account.balance - frozen)
    if amount < LEAST_WORTH_FREEZING or _gives_up(held):
        return
    async with new_session() as db:
        rules = await rulebook(db, case.run_id, account.bank, now)
    if rules is None:
        run.look_again(case.id, 3)  # its documents are being read
        return
    evidence = await collect(run, case.id, place.account.account_id, list(place.arrivals))
    rule, amount = await _choose(run, case, place, rules, amount, evidence)
    if rule is None or (rule.one_request_per_account and held.requests):
        return
    used = use(evidence, rule.needs(amount), account.account_id, amount)
    fields = {
        "account_id": account.account_id,
        "amount": amount,
        "basis": rule.document_id,
        "evidence": used,
    }
    channel = rules.channel(now)
    if channel:
        fields["channel"] = channel
    await start(
        run,
        case,
        "REQUEST_FREEZE",
        fields,
        f"We ask {account.bank} to freeze {taka(amount)} on {account.account_id}",
        bank_id=account.bank,
        reason=f"{taka(place.remaining)} of the stolen money is still there.",
        document_ids=[rule.document_id],
        evidence_ids=used,
    )


def _gives_up(held: Held) -> bool:
    return len(held.refusals) >= MOST_TRIES or bool(FINAL_REFUSALS & set(held.refusals))


async def _choose(
    run: RunContext,
    case: Case,
    place: Place,
    rules: Rulebook,
    amount: int,
    evidence: dict[str, list[tuple[str, str | None]]],
) -> tuple[FreezeRule | None, int]:
    """The rule whose evidence we have, and the amount that it allows."""
    account_id = place.account.account_id
    have = {kind for kind, found in evidence.items() if found and kind != "APPROVAL"}
    if any(_covers(info, account_id, amount) for _, info in evidence["APPROVAL"]):
        have.add("APPROVAL")
    rule = rules.choose(amount, have)
    if rule is None:
        almost = next((r for r in rules.freezes if r.needs(amount) - have == {"APPROVAL"}), None)
        if almost is None:
            return None, amount  # the statement or a report is still missing
        asked = [
            action
            for action in await actions_of(case.id, "ESCALATE")
            if action.request["account_id"] == account_id and action.request["amount"] >= amount
        ]
        if not asked:
            await start(
                run,
                case,
                "ESCALATE",
                {
                    "account_id": account_id,
                    "amount": amount,
                    "evidence": use(evidence, set(almost.evidence), account_id, amount),
                },
                f"We ask for approval to freeze {taka(amount)} on {account_id}",
                bank_id=place.account.bank,
                reason=f"{almost.document_id} wants it above {taka(almost.approval_above)}.",
                document_ids=[almost.document_id],
            )
        if not asked or asked[-1].status != "FAILED":
            return None, amount
        rule, amount = almost, almost.approval_above  # refused, so what we may do ourselves
    if rule.most_per_request:
        amount = min(amount, rule.most_per_request)
    return rule, amount


def _covers(info: str | None, account_id: str, amount: int) -> bool:
    approved_account, _, approved = (info or "").partition(" ")
    return approved_account == account_id and approved.isdigit() and int(approved) >= amount


async def collect(
    run: RunContext, case_id: uuid.UUID, account_id: str, traces: list[str]
) -> dict[str, list[tuple[str, str | None]]]:
    """All evidence of a case by kind, as (id, what it is about). The newest comes first."""
    async with new_session() as db:
        rows = list(
            await db.scalars(
                select(Evidence)
                .where(Evidence.case_id == case_id)
                .order_by(Evidence.city_at.desc(), Evidence.evidence_id.desc())
            )
        )
    by_kind = {
        "TRACE": [(ref, None) for ref in traces],
        "ACCOUNT_CHECK": [(account_id, None)],  # we have just looked it up
        "STATEMENT": [(row.evidence_id, row.info) for row in rows if row.kind == "STATEMENT"],
        "POLICE_REPORT": [
            (row.evidence_id, row.info)
            for row in rows
            if row.kind == "FILE" and row.info == "POLICE_REPORT"
        ],
        "APPROVAL": [(row.evidence_id, row.info) for row in rows if row.kind == "APPROVAL"],
    }
    by_kind["STATEMENT"].sort(key=lambda row: row[1] != "HOW_IT_HAPPENED")
    return by_kind


def use(
    evidence: dict[str, list[tuple[str, str | None]]],
    needed: set[str],
    account_id: str,
    amount: int,
) -> list[str]:
    ids: list[str] = []
    for kind in sorted(needed):
        found = evidence[kind]
        if kind == "TRACE":
            ids += [id_ for id_, _ in found]
        elif kind == "APPROVAL":
            ids += [id_ for id_, info in found if _covers(info, account_id, amount)][:1]
        else:
            ids += [id_ for id_, _ in found[:1]]
    return ids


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
        requests=sum(action.status != "FAILED" for action in requests),
        refusals=[action.reason or "" for action in requests if action.status == "FAILED"],
        is_waiting=any(action.status in OPEN for action in requests),
    )


async def keep_freezes(run: RunContext, case: Case) -> None:
    """Confirms freezes that would end, or renews them while something is missing."""
    async with new_session() as db:
        freezes = list(await db.scalars(select(Freeze).where(Freeze.case_id == case.id)))
        arrived = (
            await db.execute(
                select(CaseTransfer.to_account, CaseTransfer.ref).where(
                    CaseTransfer.case_id == case.id, CaseTransfer.stolen > 0
                )
            )
        ).all()
    for freeze in freezes:
        if freeze.status not in ("STARTING", "ACTIVE", "UNDER_REVIEW"):
            continue
        if freeze.kind == "PERMANENT" and freeze.status != "UNDER_REVIEW":
            continue
        traces = [ref for account_id, ref in arrived if account_id == freeze.account_id]
        await _make_it_last(run, case, freeze, traces)


async def _make_it_last(run: RunContext, case: Case, freeze: Freeze, traces: list[str]) -> None:
    now = run.clock.now()
    tries = [
        action
        for action in await actions_of(case.id, "CONFIRM_FREEZE")
        if action.request["freeze_id"] == freeze.freeze_id
    ]
    if any(action.status in OPEN for action in tries):
        return
    async with new_session() as db:
        rules = await rulebook(db, case.run_id, freeze.bank_id, now)
    if rules is None:
        run.look_again(case.id, 3)
        return
    evidence = await collect(run, case.id, freeze.account_id, traces)
    have = {kind for kind, found in evidence.items() if found}
    same = rules.rule(freeze.basis)
    candidates = [same] if same else rules.freezes
    rule = next((r for r in candidates if r.needs_to_confirm(freeze.amount) <= have), None)
    if rule:
        used = use(evidence, rule.needs_to_confirm(freeze.amount), freeze.account_id, freeze.amount)
        sent = [(action.request["basis"], action.request["evidence"]) for action in tries]
        if (rule.document_id, used) not in sent:  # the same again would be refused again
            await start(
                run,
                case,
                "CONFIRM_FREEZE",
                {"freeze_id": freeze.freeze_id, "basis": rule.document_id, "evidence": used},
                f"We ask {freeze.bank_id} to make the freeze {freeze.freeze_id} last",
                bank_id=freeze.bank_id,
                document_ids=[rule.document_id],
                evidence_ids=used,
            )
            return
    ends_soon = freeze.expires_at and freeze.expires_at - now <= RENEW_BEFORE_THE_END
    if freeze.kind == "TEMPORARY" and same and ends_soon:
        await _renew(run, case, freeze, same, rules, evidence)


async def _renew(
    run: RunContext,
    case: Case,
    freeze: Freeze,
    rule: FreezeRule,
    rules: Rulebook,
    evidence: dict[str, list[tuple[str, str | None]]],
) -> None:
    held = await held_on(case.id, freeze.account_id)
    if held.is_waiting or run.clock.now() + FREEZING_TAKES > run.clock.ends_at:
        return
    used = use(evidence, rule.needs(freeze.amount), freeze.account_id, freeze.amount)
    fields = {
        "account_id": freeze.account_id,
        "amount": freeze.amount,
        "basis": rule.document_id,
        "evidence": used,
    }
    channel = rules.channel(run.clock.now())
    if channel:
        fields["channel"] = channel
    await start(
        run,
        case,
        "REQUEST_FREEZE",
        fields,
        f"We ask {freeze.bank_id} to renew the freeze {freeze.freeze_id}",
        bank_id=freeze.bank_id,
        reason="It ends soon, and what we need to make it last is still missing.",
        document_ids=[rule.document_id],
        evidence_ids=used,
    )


async def has_open_freeze_work(case_id: uuid.UUID) -> bool:
    return bool(await actions_of(case_id, *FREEZE_ACTIONS, statuses=OPEN))
