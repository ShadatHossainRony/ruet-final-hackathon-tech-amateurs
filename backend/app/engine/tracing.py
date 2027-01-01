"""Follows stolen money from account to account, in the banks' records."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select

from app.city.errors import CityError
from app.city.models import Account, AccountTransfer, Transfer
from app.db.models import Case, CaseStep, CaseTransfer, Freeze, Message
from app.db.session import new_session
from app.engine.context import RunContext

LOOK_BACK = timedelta(days=60)
LEAST_WORTH_FOLLOWING = 500
MOST_LOOKUPS = 15
CASH = "CASH"  # the city's name for money that left the banks
UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Arrival:
    """Stolen money that reached an account."""

    ref: str
    at: datetime
    stolen: int


@dataclass(frozen=True)
class Flow:
    left: dict[str, int]  # of each arrival, still in the account
    moved: list[tuple[AccountTransfer, dict[str, int]]]  # and from which arrivals


@dataclass
class Place:
    """An account that stolen money of this case reached."""

    account: Account
    transfers: list[AccountTransfer]  # the oldest first
    arrivals: dict[str, Arrival] = field(default_factory=dict)
    others: dict[str, Arrival] = field(default_factory=dict)  # from other victims
    frozen: int = 0  # by us, for any victim
    flow: Flow | None = None

    @property
    def remaining(self) -> int:
        return sum(self.flow.left.get(ref, 0) for ref in self.arrivals) if self.flow else 0

    @property
    def first_arrival(self) -> datetime:
        return min(arrival.at for arrival in self.arrivals.values())


@dataclass(frozen=True)
class Trail:
    places: list[Place]  # in the order in which the money reached them
    transfers: dict[str, tuple[Transfer, int]]  # and the stolen part
    unreachable: list[str] = field(default_factory=list)  # accounts whose bank is down
    also_taken: list[str] = field(default_factory=list)  # other payments of the caller


def follow(
    transfers: list[AccountTransfer],
    balance: int | None,
    arrivals: list[Arrival],
    frozen: int = 0,
) -> Flow:
    """Money that leaves is stolen money first, in the order in which it arrived.

    Except for payments to people this account paid before: those use its own money first.
    Stolen money that we have frozen can't leave.
    """
    arrivals = sorted(arrivals, key=lambda arrival: arrival.at)
    left = {arrival.ref: arrival.stolen for arrival in arrivals}
    start = arrivals[0].at
    later = [transfer for transfer in transfers if transfer.at >= start]
    known = {t.other for t in transfers if t.at < start and t.dir == "OUT"} - {None, CASH}
    own = 0
    if balance is not None:
        change = sum(t.amount if t.dir == "IN" else -t.amount for t in later)
        own = max(balance - change, 0)
    stolen_part = {arrival.ref: arrival.stolen for arrival in arrivals}
    moved = []
    for transfer in later:
        if transfer.dir == "IN":
            own += transfer.amount - stolen_part.get(transfer.ref, 0)
            continue
        rest = transfer.amount
        if transfer.other in known or transfer.dealt_before:
            from_own = min(own, rest)
            own, rest = own - from_own, rest - from_own
        parts = {}
        for arrival in arrivals:
            free = max(sum(left.values()) - frozen, 0)
            part = min(left[arrival.ref], rest, free) if arrival.at <= transfer.at else 0
            if part:
                parts[arrival.ref] = part
                left[arrival.ref] -= part
                rest -= part
        own = max(own - rest, 0)
        if parts:
            moved.append((transfer, parts))
    return Flow(left, moved)


async def trace(
    run: RunContext, case: Case, reported: Transfer, stops_at, more: Sequence[Transfer] = ()
) -> Trail:
    """`stops_at` says whether the money stops at a place, such as an honest shop.

    `more` are other payments of the same theft."""
    found = {transfer.ref: (transfer, transfer.amount) for transfer in (reported, *more)}
    places: dict[str, Place] = {}
    unreachable: list[str] = []
    waiting = [transfer.to_account for transfer in (reported, *more)]
    first_at = min(transfer.at for transfer in (reported, *more))
    lookups = 0
    while waiting and lookups < MOST_LOOKUPS:
        account_id = waiting.pop(0)
        if account_id in (CASH, UNKNOWN, reported.from_account, *unreachable):
            continue
        place = places.get(account_id)
        if place is None:
            lookups += 1
            try:
                place = await _visit(run, case, account_id, first_at)
            except CityError:
                if account_id == reported.to_account:
                    raise  # without it we know nothing
                unreachable.append(account_id)  # the money may also be elsewhere
                continue
            places[account_id] = place
        place.arrivals = {
            ref: Arrival(ref, transfer.at, stolen)
            for ref, (transfer, stolen) in found.items()
            if transfer.to_account == account_id and stolen
        }
        place.flow = follow(
            place.transfers,
            place.account.balance,
            [*place.arrivals.values(), *place.others.values()],
            place.frozen,
        )
        if stops_at(place):
            continue
        for moved, parts in place.flow.moved:
            stolen = sum(part for ref, part in parts.items() if ref in place.arrivals)
            known = found.get(moved.ref)
            if stolen < LEAST_WORTH_FOLLOWING or (known and known[1] == stolen):
                continue
            transfer = known[0] if known else await _whole_transfer(run, place.account, moved)
            found[moved.ref] = (transfer, stolen)
            waiting.append(transfer.to_account)
    return Trail(
        [place for place in places.values() if place.arrivals],
        found,
        unreachable,
        [transfer.ref for transfer in more],
    )


# Another report counts only if we believed it, and if somebody else wrote it.
_LAST_DECISION = (
    select(CaseStep.detail["decision"].astext)
    .where(CaseStep.case_id == Case.id, CaseStep.kind == "DECISION")
    .order_by(CaseStep.id.desc())
    .limit(1)
    .correlate(Case)
    .scalar_subquery()
)


def _callers_of(case_id):
    return (
        select(Message.customer_id)
        .where(Message.case_id == case_id)
        .order_by(Message.city_at)
        .limit(1)
        .correlate(Case)
        .scalar_subquery()
    )


async def _visit(run: RunContext, case: Case, account_id: str, at: datetime) -> Place:
    account = await run.city.account(account_id)
    transfers = await run.city.transfers(account_id, since=at - LOOK_BACK)
    async with new_session() as db:
        rows = await db.scalars(
            select(CaseTransfer)
            .join(Case, Case.id == CaseTransfer.case_id)
            .where(
                Case.run_id == run.run_id,
                Case.kind == "THEFT",
                Case.id != case.id,
                CaseTransfer.to_account == account_id,
                CaseTransfer.stolen > 0,
                CaseTransfer.ref.not_in(
                    select(CaseTransfer.ref).where(CaseTransfer.case_id == case.id)
                ),
                _LAST_DECISION == "FREEZE",
                _callers_of(Case.id).not_in(_callers_of(case.id)),
            )
        )
        frozen = await db.scalar(
            select(func.coalesce(func.sum(Freeze.amount), 0)).where(
                Freeze.run_id == run.run_id,
                Freeze.case_id.is_not(None),
                Freeze.account_id == account_id,
                Freeze.status.in_(("STARTING", "ACTIVE", "UNDER_REVIEW")),
            )
        )
        others = {row.ref: Arrival(row.ref, row.city_at, row.stolen) for row in rows}
    oldest_first = sorted(transfers, key=lambda transfer: transfer.at)
    return Place(account, oldest_first, others=others, frozen=int(frozen))


async def _whole_transfer(run: RunContext, account: Account, moved: AccountTransfer) -> Transfer:
    """A bank that isn't connected doesn't say where the money went. The other side may."""
    to_account = moved.other or (CASH if moved.other_bank == CASH else None)
    if to_account is None:
        try:
            return await run.city.transfer(moved.ref)
        except CityError:
            to_account = UNKNOWN
    return Transfer(
        ref=moved.ref,
        at=moved.at,
        amount=moved.amount,
        memo="",
        from_account=account.account_id,
        from_bank=account.bank,
        to_account=to_account,
        to_bank=moved.other_bank,
    )
