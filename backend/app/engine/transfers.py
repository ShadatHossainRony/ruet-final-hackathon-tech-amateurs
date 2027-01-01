"""Finds the transfer that a caller means, in the bank's records."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import combinations

from app.city.errors import CityError
from app.city.models import AccountTransfer, Transfer
from app.documents.rules import CITY_TIME
from app.engine.context import RunContext
from app.engine.understanding import Understanding

# Marks the transfer that the caller reported, among all transfers of a case.
REPORTED = "REPORTED"
# And the others that took money in the same theft.
PART = "PART"

LOOK_BACK = timedelta(hours=24)
# People round: "20 hajar" for 20,400.
MOST_DIFFERENCE = 0.05
MINUTES_OFF = 20
# A thief often takes the money in several transfers, one right after the other.
TOGETHER = timedelta(minutes=30)
LEAST_OF_A_PART = 500
MOST_PARTS = 10
NOT_THEIRS = "The money left an account that isn't the caller's, so we tell them nothing about it."


@dataclass(frozen=True)
class Found:
    transfer: Transfer | None
    how: str
    doubt: str | None = None
    is_theirs: bool = True  # the money left an account of the caller


async def find_transfer(
    run: RunContext, accounts: list[str], claims: Understanding, ref: str | None = None
) -> Found:
    """`accounts` are the caller's own. Only there do we search for what they describe."""
    for named in dict.fromkeys(name for name in (ref, *claims.transfer_ids) if name):
        transfer = await look_up(run, named)
        if transfer:
            is_theirs = transfer.from_account in accounts
            doubt = _doubt(transfer, claims) if is_theirs else NOT_THEIRS
            return Found(transfer, "The caller named this transfer.", doubt, is_theirs)
    receivers = set(claims.account_ids) - set(accounts)
    if claims.amount_taka or receivers:
        return await _search(run, accounts, claims, receivers)
    return Found(None, "The caller named neither a transfer, an amount nor a receiver.")


async def look_up(run: RunContext, ref: str) -> Transfer | None:
    try:
        return await run.city.transfer(ref)
    except CityError as error:
        if error.code == "TRANSFER_NOT_FOUND":
            return None
        raise


async def _search(
    run: RunContext, accounts: list[str], claims: Understanding, receivers: set[str]
) -> Found:
    since = run.clock.now() - LOOK_BACK
    fitting = [
        transfer
        for account_id in accounts
        for transfer in await run.city.transfers(account_id, since=since)
        if transfer.dir == "OUT" and _fits(transfer, claims.amount_taka, receivers)
    ]
    if len(fitting) > 1 and claims.time:
        fitting = [transfer for transfer in fitting if _is_near(transfer.at, claims.time)]
    if len(fitting) == 1:
        transfer = await look_up(run, fitting[0].ref)
        return Found(
            transfer,
            "The caller named no transfer. Only this one of the last 24 hours fits what they said.",
            "We chose the transfer by what the caller said about it.",
        )
    if not fitting and claims.amount_taka and not receivers:
        largest = await _search_parts(run, accounts, claims.amount_taka, since)
        if largest:
            return Found(
                await look_up(run, largest.ref),
                "The caller named no transfer. This is the largest of several that were made "
                "shortly after each other, and together they are what the caller speaks of.",
                "We chose the transfers by what the caller said about them.",
            )
    return Found(None, f"{len(fitting)} transfers of the last 24 hours fit what the caller said.")


async def _search_parts(
    run: RunContext, accounts: list[str], amount: int, since: datetime
) -> AccountTransfer | None:
    """The largest transfer of the only group that makes up this amount."""
    groups = {}
    for account_id in accounts:
        history = await run.city.transfers(account_id)
        for transfer in history:
            if transfer.at < since or not _can_be_a_part(transfer, history):
                continue
            if others := parts_of(transfer, history, amount):
                group = [transfer, *others]
                groups[frozenset(t.ref for t in group)] = max(group, key=lambda t: t.amount)
    return next(iter(groups.values())) if len(groups) == 1 else None


async def find_parts(run: RunContext, reported: Transfer, amount: int) -> list[Transfer]:
    """The transfers that make up this amount, together with the reported one."""
    history = await run.city.transfers(reported.from_account)
    parts = parts_of(reported, history, amount)
    return [found for part in parts if (found := await look_up(run, part.ref))]


def parts_of(
    first: Transfer | AccountTransfer, history: list[AccountTransfer], amount: int
) -> list[AccountTransfer]:
    """Only payments to new receivers, and only if the sum is what the caller says."""
    near = [
        transfer
        for transfer in history
        if transfer.ref != first.ref
        and abs(transfer.at - first.at) <= TOGETHER
        and _can_be_a_part(transfer, history)
    ]
    near = sorted(near, key=lambda transfer: abs(transfer.at - first.at))[:MOST_PARTS]

    def missing(parts: tuple[AccountTransfer, ...]) -> int:
        return abs(amount - first.amount - sum(part.amount for part in parts))

    groups = [group for n in range(1, len(near) + 1) for group in combinations(near, n)]
    best = min(groups, key=missing, default=())
    return list(best) if best and missing(best) <= amount * MOST_DIFFERENCE else []


def _can_be_a_part(transfer: AccountTransfer, history: list[AccountTransfer]) -> bool:
    if transfer.dir != "OUT" or transfer.amount < LEAST_OF_A_PART or transfer.dealt_before:
        return False
    if "CASH" in (transfer.other, transfer.other_bank):
        return False
    return transfer.other is None or not any(
        earlier.dir == "OUT"
        and earlier.other == transfer.other
        and earlier.at < transfer.at - TOGETHER
        for earlier in history
    )


def _fits(transfer: AccountTransfer, amount: int | None, receivers: set[str]) -> bool:
    if receivers and transfer.other not in receivers:
        return False
    return amount is None or abs(transfer.amount - amount) <= amount * MOST_DIFFERENCE


def _is_near(at: datetime, time: str) -> bool:
    hours, minutes = map(int, time.split(":"))
    local = at.astimezone(CITY_TIME)
    apart = abs(local.hour * 60 + local.minute - hours * 60 - minutes)
    return min(apart, 24 * 60 - apart) <= MINUTES_OFF


def _doubt(transfer: Transfer, claims: Understanding) -> str | None:
    claimed = claims.amount_taka
    if claimed and abs(transfer.amount - claimed) > transfer.amount * MOST_DIFFERENCE:
        return (
            f"The caller speaks of {claimed:,} Tk, but the bank's record says "
            f"{transfer.amount:,} Tk. We use the record."
        )
    return None
